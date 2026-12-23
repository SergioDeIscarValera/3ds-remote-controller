import { Screens } from "./pixels.js";
import { Chart } from "./chart.js";
import { VariableList } from "./variables.js";

const RETRY_MS = 1000;
const NOTE_MS = 7000;
const LOOPED_FRAMES = 120;
const FILMED_FRAMES = 300;
const MOST_LOG = 60000;
const CIRCLE_RADIUS = 156;

const KEYS = {
  KeyA: 1 << 0, KeyS: 1 << 1, KeyN: 1 << 2, KeyM: 1 << 3, KeyH: 1 << 4, KeyF: 1 << 5,
  KeyT: 1 << 6, KeyG: 1 << 7, KeyW: 1 << 8, KeyQ: 1 << 9, KeyZ: 1 << 10, KeyX: 1 << 11,
  Digit1: 1 << 14, Digit2: 1 << 15,
};
const ARROWS = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] };

const $ = (id) => document.getElementById(id);
const headers = { "X-Rc3ds-Key": location.hash.slice(1) };
const screens = new Screens();
const chart = new Chart($("bars"), $("tip"), $("usual"));
const variables = new VariableList($("values"), ask, (button, name) =>
  whileBusy(button, "Looking…", async () => {
    const { frame, text } = await order("blame", { name });
    report(`Who changed ${name}`, text, frame);
  }),
);
let status = { connected: false };
let pictures = 0;
let crashed = false;

// Talking to the desk

async function order(what, details = {}) {
  const answer = await fetch("/order", {
    method: "POST",
    headers,
    body: JSON.stringify({ do: what, ...details }),
  });
  if (!answer.ok) throw new Error(`the studio refused: ${answer.status} ${answer.statusText}`);
  if (answer.headers.get("Content-Type") !== "application/json") return answer.blob();
  const { done, error } = await answer.json();
  if (error) throw new Error(error);
  return done;
}

function ask(what, details) {
  return order(what, details).catch((error) => note(error.message, "error"));
}

async function listen() {
  const answer = await fetch("/live", { headers });
  if (answer.status === 403) throw new Error("Open the whole link that rc3ds studio printed.");
  const reader = answer.body.getReader();
  let held = new Uint8Array(0);
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    const joined = new Uint8Array(held.length + value.length);
    joined.set(held);
    joined.set(value, held.length);
    held = joined.subarray(takeParts(joined));
  }
}

function takeParts(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
  let at = 0;
  while (bytes.length - at >= 8) {
    const told = view.getUint32(at, true);
    const block = view.getUint32(at + 4, true);
    const end = at + 8 + told + block;
    if (end > bytes.length) break;
    const text = new TextDecoder().decode(bytes.subarray(at + 8, at + 8 + told));
    take(JSON.parse(text), bytes.subarray(at + 8 + told, end));
    at = end;
  }
  return at;
}

const TAKES = {
  picture: showPicture,
  status: showStatus,
  metrics: ({ frames }) => chart.add(frames),
  log: ({ text }) => showLog(text),
  values: ({ values }) => variables.show(values),
  crash: ({ text }) => {
    crashed = text !== null;
    $("crash").hidden = !crashed;
    $("crash").textContent = text ?? "";
    showStatus(status);
  },
  note: ({ text, tone }) => note(text, tone),
  names: ({ game, names }) => {
    $("names").replaceChildren(...names.map((name) => new Option(name)));
    variables.start(game, names);
  },
};

const take = (told, block) => TAKES[told.kind]?.(told, block);

async function stayInTouch() {
  for (;;) {
    let why = "The studio has stopped. Run rc3ds studio again.";
    try {
      await listen();
    } catch (error) {
      if (error.message.startsWith("Open")) why = error.message;
    }
    showStatus({ connected: false, why });
    await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
  }
}

// What is seen

function showPicture(picture, block) {
  const changed = screens.update(picture, block);
  for (const name of ["top", "bottom"]) {
    if (!changed[name]) continue;
    const { width, height, rgba } = screens[name];
    if ($(name).width !== width) $(name).width = width;
    $(name).getContext("2d").putImageData(new ImageData(rgba, width, height), 0, 0);
  }
  pictures++;
}

setInterval(() => {
  $("rate").textContent = pictures ? `${pictures} pictures/s` : "";
  pictures = 0;
}, 1000);

function showStatus(now) {
  status = now;
  const { connected, game, name, held, frame, recording } = now;
  const playing = connected && game;
  $("state").textContent = !connected
    ? (now.why ?? "Looking for the console…")
    : !game
      ? "No game with the probe runs: only its screens show"
      : `${name} · ${doing(now)} at frame ${frame.toLocaleString("en")}`;
  $("play").textContent = !held ? "Pause" : recording?.replays ? "Play from here" : "Play";
  $("record").setAttribute("aria-pressed", Boolean(recording));
  $("record").lastChild.textContent = recording ? "Recording" : "Record";
  for (const id of ["play", "ahead", "record", "this"]) allow($(id), playing);
  for (const id of ["back", "loop", "film", "slowest"]) allow($(id), playing && recording);
  allow($("replay"), playing && recording?.replays && held);
  $("frame").disabled = !recording;
  if (recording) {
    $("first").textContent = recording.first.toLocaleString("en");
    $("last").textContent = recording.last.toLocaleString("en");
    $("frame").min = recording.first;
    $("frame").max = recording.last;
    if (wanted === null) $("frame").value = Math.min(frame, recording.last);
    $("now").textContent = Number($("frame").value).toLocaleString("en");
  } else {
    for (const id of ["first", "last", "now"]) $(id).textContent = "";
  }
}

function allow(button, may) {
  button.disabled = !may || "busy" in button.dataset;
}

function doing({ held, recording }) {
  if (crashed) return "crashed";
  if (recording?.loops) return "looping";
  if (held) return "held";
  return recording?.replays ? "replaying" : "running";
}

function showLog(text) {
  const log = $("log");
  const atTheEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 30;
  log.textContent = text === null ? "" : (log.textContent + plain(text)).slice(-MOST_LOG);
  if (atTheEnd) log.scrollTop = log.scrollHeight;
}

// Without the codes that move the cursor of the console or colour it.
const plain = (text) => text.replace(/\x1b\[[\d;]*H/g, "\n").replace(/\x1b\[[\d;]*[A-Za-z]/g, "");

function note(text, tone = "good") {
  const told = document.createElement("p");
  told.textContent = text;
  told.className = tone;
  $("notes").append(told);
  setTimeout(() => told.remove(), NOTE_MS);
}

function report(about, text, frame = null) {
  $("about").textContent = about;
  $("text").textContent = text;
  $("visit").hidden = frame === null;
  $("visit").textContent = `Take the game to frame ${frame}`;
  $("visit").onclick = () => goTo(frame);
  $("report").hidden = false;
  $("report").scrollIntoView({ block: "nearest", behavior: "smooth" });
}

// Playback. The console goes where the slider is, and skips the places it passed meanwhile.

let wanted = null;

async function goTo(frame) {
  const busy = wanted !== null;
  wanted = frame;
  if (busy) return;
  try {
    for (let gone = null; gone !== wanted; ) {
      gone = wanted;
      await order("go", { frame: gone });
    }
  } catch (error) {
    note(error.message, "error");
  }
  wanted = null;
}

const stepBack = () => goTo((wanted ?? status.frame) - 1);
const stepAhead = () => ask("step", { frames: 1 });
const playOrPause = () => ask(status.held ? "resume" : "pause");
const record = () => ask("record", { on: !status.recording });

$("frame").oninput = ({ target }) => {
  $("now").textContent = Number(target.value).toLocaleString("en");
  goTo(Number(target.value));
};
$("play").onclick = playOrPause;
$("back").onclick = stepBack;
$("ahead").onclick = stepAhead;
$("record").onclick = record;
$("replay").onclick = () => ask("replay");
$("loop").onclick = () => ask("loop", { frames: LOOPED_FRAMES });
$("close").onclick = () => ($("report").hidden = true);

const SHORTCUTS = { Space: playOrPause, ArrowLeft: stepBack, ArrowRight: stepAhead, KeyR: record };

async function whileBusy(button, waiting, work) {
  const label = button.textContent;
  button.textContent = waiting;
  button.dataset.busy = "";
  button.disabled = true;
  try {
    await work();
  } catch (error) {
    note(error.message, "error");
  }
  delete button.dataset.busy;
  button.disabled = false;
  button.textContent = label;
}

$("film").onclick = ({ target }) =>
  whileBusy(target, "Filming…", async () => {
    const video = await order("film", { frames: FILMED_FRAMES });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(video);
    link.download = `rc3ds-${status.frame}.${video.type.split("/")[1]}`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  });

const profile = (details) => async () =>
  report("Where the frame goes", await order("profile", details));
$("slowest").onclick = ({ target }) => whileBusy(target, "Profiling…", profile({ slowest: true }));
$("this").onclick = ({ target }) => whileBusy(target, "Profiling…", profile({}));

// Playing

const down = new Set();
let touch = null;
let number = 0;
const page = crypto.getRandomValues(new Uint32Array(2)).join("-");

function sendInput() {
  let keys = 0;
  let across = 0;
  let up = 0;
  for (const code of down) {
    keys |= KEYS[code] ?? 0;
    across += ARROWS[code]?.[0] ?? 0;
    up += ARROWS[code]?.[1] ?? 0;
  }
  const reach = across && up ? Math.SQRT1_2 : 1;
  const circle = [across, up].map((way) => Math.round(way * reach * CIRCLE_RADIUS));
  number += 1;
  ask("input", { page, number, keys, touch, circle });
}

$("screens").onkeydown = (event) => {
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (!(event.code in KEYS) && !(event.code in ARROWS)) return;
  event.preventDefault();
  if (event.repeat) return;
  down.add(event.code);
  sendInput();
};
$("screens").onkeyup = ({ code }) => down.delete(code) && sendInput();
$("screens").onblur = () => {
  if (!down.size && !touch) return;
  down.clear();
  touch = null;
  sendInput();
};

function touchAt({ offsetX, offsetY, target }) {
  const part = (at, size) => Math.max(0, Math.min(0.9999, at / size));
  const spot = [
    Math.floor(part(offsetX, target.clientWidth) * 320),
    Math.floor(part(offsetY, target.clientHeight) * 240),
  ];
  if (touch && touch[0] === spot[0] && touch[1] === spot[1]) return;
  touch = spot;
  sendInput();
}

$("bottom").onpointerdown = (event) => {
  event.target.setPointerCapture(event.pointerId);
  touchAt(event);
};
$("bottom").onpointermove = (event) => touch && touchAt(event);
$("bottom").onpointerup = $("bottom").onpointercancel = () => {
  if (!touch) return;
  touch = null;
  sendInput();
};

document.addEventListener("keydown", (event) => {
  const { target, code } = event;
  if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
  if ($("screens").contains(target) || target.matches("input, button, canvas")) return;
  if (!status.game || !(code in SHORTCUTS)) return;
  event.preventDefault();
  SHORTCUTS[code]();
});

// Variables

$("add").onsubmit = (event) => {
  event.preventDefault();
  const name = $("name").value.trim();
  if (name) variables.add(name);
  $("name").value = "";
};

showStatus(status);
stayInTouch();

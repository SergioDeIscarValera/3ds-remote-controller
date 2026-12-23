// The CPU and GPU time of the last frames, against the time that a frame has.

const STEP = 3;
const TOP = 12;
const BOTTOM = 10;
const LABELS = 62;
const REFRESH_MS = 16.715;
const [FRAME, CPU, GPU, HELD, LATE, DUE] = [0, 1, 2, 3, 4, 5];
const SERIES = [
  { name: "CPU", of: CPU, colour: "#c98500" },
  { name: "GPU", of: GPU, colour: "#3987e5" },
];
const QUIET = "#a39c8b";
const TEXT = "#f4efe3";
const GRID = "#2e2b24";
const LATE_COLOUR = "#ff6b5e";
const MOST_FRAMES = 1200;

const inMs = (us) => (us / 1000).toFixed(1);

// How long a frame has, by the refreshes of the screen that the game waits for in it.
const budgetOf = (frame) => Math.max(1, frame?.[DUE] ?? 1) * REFRESH_MS * 1000;

export class Chart {
  constructor(canvas, tip, usual) {
    Object.assign(this, { canvas, tip, usual });
    this.frames = [];
    this.wasHeld = false;
    this.picked = null;
    canvas.onpointermove = ({ offsetX }) => this.pick(this.frameAt(offsetX));
    canvas.onpointerleave = canvas.onblur = () => this.pick(null);
    canvas.onkeydown = (event) => {
      const by = { ArrowLeft: 1, ArrowRight: -1 }[event.key];
      if (!by) return;
      event.preventDefault();
      this.pick(Math.max(0, Math.min(this.shown().length - 1, (this.picked ?? -1) + by)));
    };
    new ResizeObserver(() => this.draw()).observe(canvas);
  }

  // The frame after a held one only lasts until the next refresh, so it measures nothing either.
  add(frames) {
    for (const frame of frames) {
      const cut = this.wasHeld && frame[FRAME] < budgetOf(frame);
      if (!frame[HELD] && !cut) this.frames.push(frame);
      this.wasHeld = frame[HELD];
    }
    this.frames.splice(0, this.frames.length - MOST_FRAMES);
    this.draw();
  }

  // How many frames before the last one.
  frameAt(x) {
    const ago = Math.round((this.plotWidth() - x) / STEP);
    return ago >= 0 && ago < this.shown().length ? ago : null;
  }

  pick(ago) {
    this.picked = ago;
    this.draw();
  }

  plotWidth() {
    return this.canvas.clientWidth - LABELS;
  }

  shown() {
    return this.frames.slice(-Math.max(1, Math.floor(this.plotWidth() / STEP)));
  }

  draw() {
    const { canvas } = this;
    const sharp = devicePixelRatio || 1;
    const [width, height] = [canvas.clientWidth, canvas.clientHeight];
    canvas.width = width * sharp;
    canvas.height = height * sharp;
    const pen = canvas.getContext("2d");
    pen.scale(sharp, sharp);
    pen.font = "11px system-ui, sans-serif";
    const frames = this.shown();
    const budget = budgetOf(frames.at(-1));
    const most = Math.max(budget * 1.2, ...frames.map((f) => Math.max(f[CPU], f[GPU])));
    const right = this.plotWidth();
    const y = (us) => height - BOTTOM - (us / most) * (height - TOP - BOTTOM);
    const x = (index) => right - (frames.length - 1 - index) * STEP;

    pen.fillStyle = GRID;
    pen.fillRect(0, Math.round(y(0)), right, 1);
    pen.fillRect(0, Math.round(y(budget)), right, 1);
    pen.fillStyle = QUIET;
    pen.textBaseline = "middle";
    pen.fillText(`${inMs(budget)} ms`, right + 8, y(budget));
    this.drawLines(pen, frames, x, y);
    pen.fillStyle = LATE_COLOUR;
    frames.forEach((frame, i) => frame[LATE] && pen.fillRect(x(i) - 1, height - 6, 2, 6));
    this.nameLines(pen, frames, right + 8, y);
    this.tell(pen, frames, x, height);
    this.sumUp(frames);
  }

  drawLines(pen, frames, x, y) {
    pen.lineWidth = 2;
    pen.lineJoin = "round";
    for (const { of, colour } of SERIES) {
      pen.strokeStyle = colour;
      pen.beginPath();
      frames.forEach((frame, index) => pen.lineTo(x(index), y(frame[of])));
      pen.stroke();
    }
  }

  // Beside the end of each line, kept from covering one another.
  nameLines(pen, frames, left, y) {
    if (!frames.length) return;
    const last = frames.at(-1);
    const labels = SERIES.map((series) => ({ ...series, y: y(last[series.of]) }));
    labels.sort((one, other) => other.y - one.y);
    let below = y(0) + 4;
    const line = y(budgetOf(last));
    for (const { name, of, colour, y: at } of labels) {
      let place = Math.min(at, below);
      if (Math.abs(place - line) < 12) place = line + 13 <= below ? line + 13 : line - 13;
      below = place - 13;
      pen.fillStyle = colour;
      pen.fillRect(left, place - 1, 8, 2);
      pen.fillStyle = TEXT;
      pen.fillText(`${name} ${inMs(last[of])}`, left + 11, place);
    }
  }

  tell(pen, frames, x, height) {
    const index = frames.length - 1 - this.picked;
    const frame = this.picked === null ? undefined : frames[index];
    this.tip.hidden = !frame;
    if (!frame) return;
    pen.fillStyle = QUIET;
    pen.fillRect(x(index), 0, 1, height);
    const rows = [
      [`${inMs(frame[FRAME])} ms`, frame[LATE] ? "whole frame, late" : "whole frame"],
      ...SERIES.map(({ name, of }) => [`${inMs(frame[of])} ms`, name]),
      [`${this.picked}`, "frames ago"],
    ];
    this.tip.replaceChildren(
      ...rows.map(([value, label]) => {
        const row = document.createElement("div");
        const strong = document.createElement("b");
        const quiet = document.createElement("span");
        strong.textContent = value;
        quiet.textContent = label;
        row.append(strong, quiet);
        return row;
      }),
    );
    const left = x(index) + 12;
    const fits = left + this.tip.offsetWidth < this.canvas.clientWidth;
    this.tip.style.left = `${fits ? left : left - 24 - this.tip.offsetWidth}px`;
  }

  sumUp(frames) {
    if (!frames.length) return;
    const total = frames.reduce((sum, frame) => sum + frame[FRAME], 0);
    const late = frames.filter((frame) => frame[LATE]).length;
    this.usual.textContent = `${((frames.length * 1e6) / total).toFixed(1)} fps, ${late} late`;
  }
}

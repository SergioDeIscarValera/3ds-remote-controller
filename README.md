<div align="center">

<img src="docs/readme/hero.svg" width="100%" alt="rc3ds, the 3DS remote controller. A gold handheld console with a wolf's eyes on its top screen and a red bow tie at the hinge. The command rc3ds install game.cia --launch types itself out. Deploy, observe and test 3DS homebrew on a real console.">

[![Release](https://img.shields.io/github/v/release/SergioDeIscarValera/3ds-remote-controller?label=release&color=f2c230&labelColor=111111)](https://github.com/SergioDeIscarValera/3ds-remote-controller/releases/latest)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-f2c230?labelColor=111111)](LICENSE)
![Console: Nintendo 3DS](https://img.shields.io/badge/console-Nintendo%203DS-c8102e?labelColor=111111)
![MCP server](https://img.shields.io/badge/MCP-server-c8102e?labelColor=111111)
![Tested on an Old 3DS XL](https://img.shields.io/badge/tested%20on-Old%203DS%20XL-f2c230?labelColor=111111)
![Code: C17 and Python](https://img.shields.io/badge/code-C17%20%C2%B7%20Python-f2c230?labelColor=111111)

**[Start it](#start-it)** · **[Drive a game](#drive-a-game)** · **[From an agent](#from-an-agent)** · **[How it works](#how-it-works)** · **[Architecture](docs/architecture.md)**

</div>

---

Let's look at the situation.

You write a game for the 3DS on a computer. To see it run, you carry it to the console, find it in a menu and press its buttons with your thumbs. To learn why a frame stutters, you guess. An AI agent cannot help with any of it: it has no thumbs, and it cannot see the screens.

rc3ds does the console's part. A small app on the 3DS takes orders over Wi-Fi: install this build, launch it, move these files. A library linked into your game answers while it runs: what it prints, what both screens show, how long each frame took on the CPU and the GPU, the values it watches, and where it crashed, down to the source line. It plays buttons and touches for you, and holds the game still to step it one frame at a time.

You get all of it as a command line, `rc3ds`, and as an MCP server, `rc3ds-mcp`. Claude Code, or any other agent, builds, deploys and tests a 3DS game the way you would, on the real hardware.

https://github.com/user-attachments/assets/146fe377-c569-4f3b-8c30-e451bb05430f

<p align="center"><sub>Music: <a href="https://commons.wikimedia.org/w/index.php?curid=153668876">"Outlaws (Vintage Surf Rock, Tarantino Style)"</a> by MokkaMusic, under <a href="https://creativecommons.org/licenses/by/3.0/">CC BY 3.0</a>.</sub></p>

## What you get

- **Deploys with nobody at the console.** An install overwrites the old build in place: 4.5 to 7.2 s for a small game. FBI and a QR code are needed once, for the agent itself; after that the agent updates itself, and its new build answers 2.9 s after the install.
- **Changes a game while it runs.** `rc3ds reload` puts what changed in a new build into the running game in 0.07 s, where stopping, installing and launching it takes 12 s. The game keeps its state: same level, same score, new code. A game that crashed goes on from the frame that crashed, with the fix in.
- **A studio in the browser.** `rc3ds studio game.elf` opens a page with both screens live, the time of every frame, the variables and the log. Drag a slider and the console goes to that frame; click a variable and learn which line changed it; play with the keyboard. An agent can work on the same console meanwhile, and you see what it does. The game hardly notices: with 3 ms of each frame to spare, 1 in 2,900 came late.
- **Goes back in time.** `rc3ds record` keeps the game's last seconds, `rc3ds rewind` takes it back to any of those frames, 60 of them in 0.1 s, out of a crash too, and stepping from there plays them again bit for bit. `--to-change player.health` stops at the last frame that changed that variable.
- **A film with every frame.** `rc3ds film jump.mp4` makes a video of the last seconds of a recorded game at its full rate, without a capture card: the game goes back and runs the frames again, each held until its picture has arrived. Five seconds take 12.5.
- **Both screens on demand.** The top and bottom screens as one PNG, back on the host in 79 to 309 ms for most scenes. With `--expect`, compared pixel by pixel with a golden image: on the console, one new line of text was flagged as exactly its 140 pixels, in 0.34 s.
- **A console that says what it is doing.** With no game running, the agent shows its state on the top screen, from a pairing code to an install's progress, and its last lines on the bottom one. `rc3ds screenshot` brings them back to the host in 0.13 to 0.16 s. Idle, the screens cost the agent 5.2 µs a frame, 0.03% of it; a change is redrawn in 2.5 ms.
- **Input, played for you.** Buttons, touches and circle pad moves, timed in frames. A press of A is back on the host, read by the game, in 46 ms.
- **Frame stepping.** Launch a game paused, queue input, step it 70 frames: the same state and the same screenshot, byte for byte, on every run.
- **Performance budgets.** Frame, CPU and GPU times and memory, with percentiles and the longest frames. `--assert 'frame.p95<=16.8ms'` turns them into an exit status for CI.
- **A profiler for the frame that already happened.** `rc3ds profile` shows which functions of the running game take its time, without another build. With `--slowest`, a recorded game goes back to its worst frame, runs it again under the profiler, and returns to where it was.
- **A debugger that walks backwards.** `rc3ds gdb` lets the `gdb` of devkitARM, unchanged, debug the game on the console and go back in it. From a null pointer on an Old 3DS XL, `watch` and `reverse-continue` stopped at the instruction that had cleared it, 2.5 s after `gdb` started.
- **Git blame for a variable.** `rc3ds blame player.health` names the line of the source that changed it last, with the value before and after and who called it. It works on the optimized build that runs, without a breakpoint set beforehand, and after a crash.
- **Crashes with source lines.** Data aborts, failed asserts, `abort()` and a GPU that hangs come back with the registers, symbolicated against your ELF. The console returns to the agent on its own 30 s later.
- **Any variable, by its name.** `rc3ds peek 'enemies[2].health'` reads it and `rc3ds poke lives 99` sets it, with nothing added to the game.
- **The game's own values.** `rc3ds_watch_i32("score", &score)` in the game, `rc3ds state score` on the host. Built without the probe, the calls compile to nothing.
- **Scenario tests.** A TOML file of steps: launch, play input, step, then check values, screens and frame times. `rc3ds test` runs a directory of them and writes JUnit XML for CI; agents run them with the `run_test` tool.
- **Files on the SD card.** `push`, `pull`, `ls`, `rm` and `mkdir`: 1 MiB goes up in 2.5 s and comes back in 2.6 s. They work while a game runs, without a late frame.
- **No address to type.** The agent announces itself on the network every 2 s.
- **Paired and sealed.** A host pairs once, with a six-digit code shown on the console and on the host; the console serves no other host, and every frame after that is sealed with ChaCha20-Poly1305. A sealed install of the agent takes 4.9 to 5.4 s.
- **Checked like it matters.** A C17 core tested under ASan and UBSan with gcc and clang, fuzzers on the wire parsers, a simulator that speaks the real protocol, over 1,400 host tests, and `pytest -m hardware`, which runs the whole loop on an Old 3DS XL: 21 tests in 204 s. An hour of install, launch, input, screenshot, crash and return passed 286 cycles out of 286.

<div align="center">
<img src="docs/readme/loop.svg" width="100%" alt="The loop, measured on an Old 3DS XL. Deploy: rc3ds install game.cia --launch, 226 KiB over the old build in 4.5 to 7.2 s. See: rc3ds screenshot, both screens back on the host in 79 to 309 ms. Drive: rc3ds input, the input lands on the same frames every run. Hold: a paused launch and rc3ds step 70, two runs give two screenshots with the same bytes. Measure: rc3ds metrics with a p95 budget of 16.8 ms fails at 22.73 ms with 768 sprites, exit status 1. Crash: rc3ds crash maps a data abort to its source line in 0.4 s.">
</div>

## Start it

You need:

- A 3DS with [Luma3DS](https://github.com/LumaTeam/Luma3DS) and [FBI](https://github.com/Steveice10/FBI), on the same network as your computer. Tested on an Old 3DS XL.
- [uv](https://docs.astral.sh/uv/) on the computer, and [devkitPro](https://devkitpro.org/wiki/Getting_Started)'s devkitARM to build the agent and your games.

The first install goes through FBI. In FBI, open Remote Install, Scan QR Code, and scan this code: it installs `rc3ds-agent.cia` from the [latest release](https://github.com/SergioDeIscarValera/3ds-remote-controller/releases/latest), with no computer in between.

<img src="docs/readme/agent-qr.svg" width="196" alt="QR code of https://github.com/SergioDeIscarValera/3ds-remote-controller/releases/latest/download/rc3ds-agent.cia, the agent of the latest release.">

To install your own build instead, build it with `make -C device/agent/ctr cia`, serve it, and scan the QR code that `rc3ds bootstrap` writes:

```sh
cd host
uv run rc3ds bootstrap path/to/rc3ds-agent.cia --qr agent-qr.png
```

The commands here run from the `host` directory of a checkout. Without one, `uvx` runs the released command line: `uvx --from "git+https://github.com/SergioDeIscarValera/3ds-remote-controller@v0.6.0#subdirectory=host" rc3ds discover`.

After that, the agent app must be open on the console, on the same network as the host. Commands find the console by themselves; `--host` or `RC3DS_HOST` choose one by address.

Pair the host once. The console and the host show a six-digit code: when they match, press A on the console and answer `y` on the host. The console then serves only paired hosts; holding L, R and START for 2 s on the agent's screen forgets them all.

```sh
cd host
uv run rc3ds discover
uv run rc3ds pair
uv run rc3ds info
uv run rc3ds screenshot agent.png
uv run rc3ds install game.cia --launch
uv run rc3ds push assets.bin /3ds/game/
uv run rc3ds ls /3ds/game
uv run rc3ds pull /3ds/game/log.txt
```

When several projects, or several agents, work with one console, `rc3ds reserve 30 --for "measuring frames"` keeps it for the project of the current directory: for 30 minutes, or until `rc3ds release`, the others can look at the console but not change what it runs. `rc3ds discover` tells who uses it.

The agent's top screen shows what it is doing: waiting for a host, connected, a pairing code, an install with its progress, a launch, or an update of itself. Its bottom screen shows the keys it answers to, then its last lines with the time of day: gold for what went well, red for what failed. With no game running, `rc3ds screenshot` shows these two screens.

<div align="center">
<img src="docs/readme/agent.svg" width="100%" alt="The agent's screens. Connected, captured on an Old 3DS XL with rc3ds screenshot. Pairing with origin-master, with the code 042 917 to accept with A. Installing title 000400000F3D5B00 at 60 percent. On each bottom screen, the agent's keys and its last lines. Pairing and installing were drawn on the host by the agent's own drawing code, which redraws the console's capture pixel for pixel. Idle, the screens cost 5.2 µs a frame; a change is redrawn in 2.5 ms; a screenshot takes 0.13 to 0.16 s.">
</div>

## Drive a game

To observe and drive a game, build it with the probe: add one line at the end of its devkitPro Makefile. Its source does not change.

```make
include path/to/3ds-remote-controller/device/probe/probe.mk
```

While the game runs, it answers in the agent's place:

```sh
uv run rc3ds launch 000400000F3D5B00 --wait
uv run rc3ds launch 000400000F3D5B00 --paused --wait
uv run rc3ds logs --follow
uv run rc3ds screenshot shot.png
uv run rc3ds screenshot --screen top --expect goldens/title.png --ignore 0,80,400,8
uv run rc3ds input a:3 wait touch=160,120 --screenshot after.png
uv run rc3ds crash --elf game.elf
uv run rc3ds metrics --seconds 5 --assert 'frame.p95<=16.8ms' --assert 'late==0'
uv run rc3ds state score scene
uv run rc3ds pause
uv run rc3ds step 10
uv run rc3ds resume
uv run rc3ds stop
```

`rc3ds screenshot --expect` exits with status 1 unless every pixel matches the golden PNG; `--tolerance`, `--max-different` and `--ignore` loosen the check. A mismatch leaves `title.actual.png` and `title.diff.png`, the differences in red, beside the golden, and `--update` records the screenshot as the golden instead. `rc3ds metrics` shows frame, CPU and GPU times and memory, and exits with status 1 when a budget given with `--assert` does not hold. A game that crashes waits 30 s for `rc3ds crash`, then returns to the agent on its own. With `--elf GAME.elf` it shows the lines of the source. [`examples/probe-demo`](examples/probe-demo) is a game built this way.

### Change it while it runs

An install costs seconds and the game's state. While the game runs, build the ELF and put it in:

```sh
uv run rc3ds run game.elf --record
uv run rc3ds reload game.elf
uv run rc3ds reload game.elf --watch
uv run rc3ds peek player.position.x 'enemies[2]'
uv run rc3ds poke lives 99
```

`rc3ds run` starts a build from its beginning, in the process that runs, and installs it only when it has to. `rc3ds reload` replaces the functions, constants and texts that changed and leaves the variables as they are; `--watch` stays and does it after every build. What cannot change in place, such as the size of a structure, is refused with the reason, and nothing is touched. `RC3DS_RELOAD := no` before the include builds a game as it would be without this, to measure it at its fastest. [`examples/hot-reload`](examples/hot-reload) is a game to try it on.

### Watch it live

```sh
uv run rc3ds studio game.elf
```

It prints a link that opens the studio in a browser of the same computer. The page shows what the console shows, and works on the game:

- Hold it, run it frame by frame, record it, and drag the slider to any recorded frame: the console follows. Play the last two seconds again and again, or save the last five as a video.
- The CPU and GPU time of each frame, with the late ones marked, and which functions the slowest took its time in.
- The variables by their names in the source. Open a structure, change a value, ask who changed it.
- Keep it open and build: every new `game.elf` goes into the running game. When the game crashes, the page shows where; build the fix and it goes on from that frame.
- Click the screens and play with the keyboard; the mouse is the stylus.

The console serves one program at a time, and the studio shares its place: `rc3ds` commands and agents on the same computer go through it while it is open. The link holds a key, without which the page can do nothing. `--address 0.0.0.0` lets other computers open it, on a network that you trust; `ssh -L 33302:localhost:33302 HOST` does so on any other.

### Go back in it

```sh
uv run rc3ds rewind 120
uv run rc3ds rewind --to-change player.health
uv run rc3ds step
uv run rc3ds replay
uv run rc3ds replay --loop 60
uv run rc3ds resume
```

A game recorded with `rc3ds record`, or `rc3ds run --record`, goes back to any frame it still keeps, and is held there. `step` and `replay` run the same frames again with the time and the input they had; `resume` goes on playing from there. After a crash, go back a second, look at the variables, fix the code and reload it: `replay --loop` shows the fix in the frames that broke. Video memory, files and the network do not go back; [the architecture](docs/architecture.md#limits) lists the limits.

### Film it

```sh
uv run rc3ds film jump.mp4
uv run rc3ds film --frames 60 --from 1520 --screen top bug.png
```

A film of a recorded game misses no frame, however slow the network is. The game goes back to where the film starts and runs the same frames again, each held until its picture is on the host; then it returns to where it was. The video plays at the speed the game had. A `.png` is an animated PNG without loss and needs nothing else; ffmpeg writes the other kinds, such as `.mp4`, `.webm` or `.gif`.

### See a flicker

```sh
uv run rc3ds burst
uv run rc3ds burst --frames 32 --quiet 5 flicker.png
```

Something that goes missing in some frames is easy to miss in a screenshot, which shows one, and what the host asks takes time from the game, which can change how often it happens. `rc3ds burst` asks once and falls silent. The game waits until the console was left alone for three seconds, keeps its next 16 frames in memory, or as many as its heap leaves room for, and sends them afterwards, side by side in one image. It needs no recording. Close the studio first, which never leaves the console alone.

### Find what is slow

```sh
uv run rc3ds profile
uv run rc3ds profile --slowest
uv run rc3ds profile --at 1520 --out frame.json
```

`rc3ds profile` hooks the game's functions while it runs, times 30 frames and takes the hooks out: a table of the functions with their own time, their total time and their calls, the calls of the busiest frame as a tree, and the waits apart from the work. A game that is being recorded can be asked about its past: `--slowest` goes back to the recorded frame that kept the CPU busy for longest, `--at` to any other, and the game then returns to where it was. `--out` saves every call for [ui.perfetto.dev](https://ui.perfetto.dev) to draw on a time line.

### Find who changed it

```sh
uv run rc3ds blame player.health
```

```
frame 354 changes the_world.bounces from 27 to 28
  in paddle_step, world.c:59
      u32 held = hidKeysHeld();
    with the value from bounce, world.c:42
      the_world.bounces++;
    called by world_step, world.c:71 < main loop
the game is back at frame 364
```

`rc3ds blame` goes back in a recorded game to the last frame that changed a variable, or a member of one, runs that frame again while it watches the variable, and returns the game to where it was. It tells every write of that frame in its order. The compiler moves the writes of an optimized build away from their lines, as it did here: the line that worked out the value is then shown too.

### Step through it, backwards too

```sh
uv run rc3ds gdb
arm-none-eabi-gdb game.elf -ex "target remote :3333"
```

```
Program received signal SIGSEGV, Segmentation fault.
land (each=0x13d944 <the_world+648>) at world.c:22
22          each->dy *= *lowest;
(gdb) watch lowest
Hardware watchpoint 1: lowest
(gdb) reverse-continue
Old value = (float *) 0x0
New value = (float *) 0x13b00c <ground>
land (each=0x13d79c <the_world+224>) at world.c:24
24              lowest = NULL;
```

`rc3ds gdb` stops the running game, or takes one that crashed back to the instruction that did it, and waits for a debugger. Breakpoints, steps, `finish`, `watch`, the registers and the variables work as with any program, and so do the commands that go back: `reverse-continue`, `reverse-next`, `reverse-step` and `reverse-finish`. Only the part of the game that is recorded can be gone back to, so record it before what you look for happens. When the debugger leaves, the game runs on. It is the game's optimized build that runs; [the architecture](docs/architecture.md#debugging) tells how it works, and [what it cannot do](docs/architecture.md#limits).

### Test it

A game may also name values for tests to read. `probe.mk` puts [`rc3ds_game.h`](device/probe/game/rc3ds_game.h) on the include path; copy it into the game's tree so the game still builds without the probe, where its calls compile to nothing:

```c
#include <rc3ds_game.h>

rc3ds_watch_i32("score", &score);
rc3ds_watch_text("scene", scene, sizeof scene);
```

`rc3ds state` shows each value as it was at the start of the last frame. `rc3ds pause` holds the game at the start of its next frame, and `rc3ds step` runs it a number of frames and holds it again. Input is read once a frame, so input played while the game holds lands on the frames that follow, the same way on every run. `--paused` holds a launched game at the start of its first frame, so a run can start from frame 0.

A scenario is a test written as a TOML file of steps: launch, input, step, wait for a value or a log line, then check values, screens and frame times. `rc3ds test` runs scenario files or directories, reports the step that failed with the game's crash report, a screenshot and its last output, and can write JUnit XML. See [Scenarios](docs/scenarios.md).

```sh
uv run rc3ds test ../examples/probe-demo/scenarios --junit results/rc3ds.xml
uv run rc3ds test ../examples/probe-demo/scenarios --in-place
```

`--in-place` has the running game start over for each scenario instead of launching it again.

The tests marked `hardware` run the whole loop on a console with the probe demo, its scenarios included, then change, record and take back the hot reload example. They need the agent app open on the console named by `RC3DS_HOST`; the other tests do not run them.

```sh
make -C examples/probe-demo cia
cd host
RC3DS_HOST=192.168.1.64 uv run pytest -m hardware
```

## From an agent

To give Claude Code the same operations as MCP tools, run this in the folder of your game:

```sh
claude mcp add --scope local rc3ds -- uvx --from "rc3ds[mcp] @ git+https://github.com/SergioDeIscarValera/3ds-remote-controller@v0.6.0#subdirectory=host" rc3ds-mcp
```

With `--scope user` it is there in all your projects. From a clone of this repository, `uv run --directory "$PWD/host" --extra mcp rc3ds-mcp` runs the server as it is in the clone.

Or install the plugin, which registers the same server and adds skills that tell the agent how to build and deploy a game, test it with scenarios, debug a crash and measure performance:

```sh
claude plugin marketplace add SergioDeIscarValera/3ds-remote-controller
claude plugin install rc3ds@3ds-remote-controller
```

Claude Code starts the server with every session, called or not, and it takes some 100 MB. Programs that run Claude Code can hold back the servers added with `claude mcp add` until a tool is called, as [Mr. Wolf](https://github.com/SergioDeIscarValera/mr-wolf) does, but not those of a plugin.

Then ask for the job in plain words: *"Install build/game.cia, press A three times, take a screenshot, and tell me whether the p95 frame time stays under 16.8 ms."* The agent finds the console, installs, plays the input, looks at both screens and reads the numbers. Before the game runs, `take_screenshot` shows it the agent's screens, so it sees what the console is doing. When the game crashes, it reads the crash report and goes to the line. It then takes the game back a few frames, puts the fix in and plays them again.

## How it works

<div align="center">
<img src="docs/readme/architecture.svg" width="100%" alt="How it works. On the host, the rc3ds command line and the rc3ds-mcp server share one Python core, which talks to the console over Wi-Fi on TCP port 33300, paired once and sealed. On the console, the resident agent app installs, launches and moves files while no game runs. While a game built with the probe runs, the probe answers in its place. When the game ends or crashes, the agent is back.">
</div>

A 3DS runs one application at a time, and Luma cannot start a background service. So the agent owns the console between games, and the probe, a static library inside the game, takes over while the game runs. Both are built on the same portable C core, which also runs on Linux as the simulator the tests use. The reasons behind each choice, and what was measured on the console to settle them, are in [the architecture](docs/architecture.md) and [the research notes](docs/research.md).

## Status

Tested on an Old 3DS XL; see the [changelog](CHANGELOG.md) for each release. Hosts pair with the console, every frame is sealed, and the agent updates itself. The agent shows its state on both screens, and screenshots show them when no game runs. The console agent, the in-game probe, the `rc3ds` command line and the `rc3ds-mcp` server work on a real console. They install, launch and delete titles, report the device state and move files on the SD card. In a game built with the probe, they also read its output, take screenshots, play input, report crashes with source lines, time its frames on the CPU and the GPU, change its code and its variables while it runs, record it and take it back, check performance budgets, read the values it watches, pause it and step it frame by frame, compare its screens with golden images, run scenario tests, and return to the agent.

## Documentation

- [Architecture](docs/architecture.md): components, decisions, validation strategy and roadmap.
- [Research](docs/research.md): the verified facts the design rests on, with sources.
- [Scenarios](docs/scenarios.md): the scenario file format and `rc3ds test`.
- [Changelog](CHANGELOG.md): what each release brings.
- [Contributing](CONTRIBUTING.md): branches, commits, pull requests and releases.
- [Security](SECURITY.md): what the design protects, and how to report a vulnerability privately.

## License

[MIT](LICENSE). Not affiliated with or endorsed by Nintendo. Nintendo 3DS is a trademark of Nintendo.

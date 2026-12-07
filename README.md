# 3ds-remote-controller

Build, deploy, run, observe and test Nintendo 3DS homebrew on a real console over Wi-Fi, from an AI agent or a terminal.

## Status

Early development. The console agent, the in-game probe, the `rc3ds` command line and the `rc3ds-mcp` server work on a real console. They install, launch and delete titles, report the device state and move files on the SD card. In a game built with the probe, they also read its output, take screenshots, play input, report crashes with source lines, time its frames on the CPU and the GPU, read its memory, check performance budgets, read the values it watches, pause it and step it frame by frame, compare its screens with golden images, run scenario tests, and return to the agent.

## Usage

The first install goes through FBI. Build the agent, serve it, and scan the QR code with FBI's Remote Install, Scan QR Code:

```sh
make -C device/agent/ctr cia
cd host
uv run rc3ds bootstrap ../device/agent/ctr/rc3ds-agent.cia --qr agent-qr.png
```

After that, the agent app must be open on the console, on the same network as the host. Commands find the console by themselves; `--host` or `RC3DS_HOST` choose one by address.

```sh
cd host
uv run rc3ds discover
uv run rc3ds info
uv run rc3ds install game.cia --launch
uv run rc3ds push assets.bin /3ds/game/
uv run rc3ds ls /3ds/game
uv run rc3ds pull /3ds/game/log.txt
```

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

`rc3ds screenshot --expect` exits with status 1 unless every pixel matches the golden PNG; `--tolerance`, `--max-different` and `--ignore` loosen the check. A mismatch leaves `title.actual.png` and `title.diff.png`, the differences in red, beside the golden, and `--update` records the screenshot as the golden instead. `rc3ds metrics` shows frame, CPU and GPU times and memory, and exits with status 1 when a budget given with `--assert` does not hold. A game that crashes waits 30 s for `rc3ds crash`, then returns to the agent on its own. `--elf` needs `arm-none-eabi-addr2line` from devkitARM. [`examples/probe-demo`](examples/probe-demo) is a game built this way.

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
```

The tests marked `hardware` run the whole loop on a console with the probe demo, its scenarios included. They need the agent app open on the console named by `RC3DS_HOST`; the other tests do not run them.

```sh
make -C examples/probe-demo cia
cd host
RC3DS_HOST=192.168.1.64 uv run pytest -m hardware
```

To give Claude Code the same operations as MCP tools:

```sh
claude mcp add rc3ds -- uv run --directory "$PWD/host" --extra mcp rc3ds-mcp
```

## Documentation

- [Architecture](docs/architecture.md): components, decisions, validation strategy and roadmap.
- [Research](docs/research.md): the verified facts the design rests on, with sources.
- [Scenarios](docs/scenarios.md): the scenario file format and `rc3ds test`.

## License

[MIT](LICENSE)

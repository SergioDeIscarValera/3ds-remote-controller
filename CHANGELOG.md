# Changelog

## 0.6.1, 2026-12-28

The MCP server can wait until it is called, which spares its memory in the sessions that never do. The agent and the probe have no change.

### Host

- `rc3ds-mcp` no longer offers subscriptions to lists that never change. Claude Code took them up, so the server had to run for the whole session. A program that starts servers at their first call, as Mr. Wolf does since its version 0.26.0, can do so with this one now: 16 MB in place of 107 in a session that calls none of its tools.
- The README tells how to add the server to one game or to all your projects with `claude mcp add`, without a clone. A server that comes with the plugin still starts with every session.

## 0.6.0, 2026-12-25

Frames in a row, as the player sees them, and variables that are read without stopping the game. Install the new agent and build a game again with this version's probe.

### Probe and host

- `rc3ds burst` and the tool `burst_frames` show frames in a row as the player sees them, for a flicker that a screenshot shows only by chance. The host asks once and falls silent, so it takes no time from the game. The game keeps its next frames whole, as many as its heap leaves room for, and sends them afterwards. It has to be built again with this version's probe, but needs no recording.

### Fixed

- Reading or changing a variable no longer stops the game while it does. To tell which build runs, each `rc3ds peek` and `poke`, and each tool for variables, had the console read all of the game's constants at once, ahead of the game: 0.67 s with 13.8 MB of models and textures in them. A game built with this version's probe carries a stamp of its build, of 20 bytes, that is read instead. In one built before, the constants are read 32 KB at a time: the game goes on, but each `peek` takes 3 s instead of 0.7 s, until the game is built again.
- A pause asked for while a loop of the recording goes back to its start holds the game. The game could go on running instead, and `rewind` and `pause` told that it was set to run freely.
- `peek`, `poke` and the tools for variables no longer take the first of several variables with one name, which changed another than the one meant. They tell how to write each, as in `main.c:world`, and the list of all of them does too.
- The agent refuses to launch a title that is not installed. The system ended the agent, showed that the SD card had been removed and waited for someone to restart the console. This needs the new agent.

## 0.5.2, 2026-12-25

A GPU that hangs is told as a crash and brought back, without a restart of the console. Build a game again with this version's probe. The agent has no change.

### Probe

- Tells of a GPU that hangs. The console's GPU never finishes some of what emulators draw, and libctru waited for it without end: the screen stood still, `rc3ds stop` could not end the game and nothing said why. After 2 s it is a crash as any other now, which `crash`, `test` and the studio show with the command that the GPU did not finish.
- Brings back a GPU that hangs, which took a restart of the console. The game goes on with `reload`, `run` or `rewind` as after any crash, and the next game draws. How it is done is in [research](docs/research.md#a-gpu-that-hangs).

### Host

- `rc3ds state`, `rc3ds metrics` and their tools say when the game has crashed. A game that crashed in its first frame is told of at once, not after 10 s of waiting for its main loop.

## 0.5.1, 2026-12-24

Two repairs to the probe and one to `rc3ds stop`. Build a game again with this version's probe: with an earlier one, closing the game by hand can restart the console, and a game in C++ runs slower than it should. The agent has no change.

### Probe

- Completes the close of a game that does not return to the agent: one opened from the HOME Menu, or closed from it. The probe ended the process halfway through, and a console restarted when its player closed such a game. All earlier versions did this. A game launched by the agent that ended with `rc3ds stop` was not affected.
- No longer slows down a game written in C++. `probe.mk` had kept the short methods that its headers define as calls, so that `rc3ds reload` could replace them: a loop over 300 objects took 5.02 ms on an Old 3DS XL, and takes 1.77 ms now, the same as without the probe's flags. A reload replaces the functions that such a method is part of. Games in C were not affected.

### Host

- `rc3ds stop` and `stop_game` succeed when no game runs and the agent answers, so a script can start with one. They used to fail.

## 0.5.0, 2026-12-23

What the first game developed with rc3ds in earnest asked for: a console that several projects share, files of the SD card while the game runs, and late frames told at any pace. And what the host asks for no longer costs the game a frame. On an Old 3DS XL, a game that works for 14.7 of its 16.7 ms had 8 to 13% of its frames late while the host read its frame times or its memory over and over, and now has none. The figures are in [research](docs/research.md#large-replies). A game has to be built again with this version's probe; the agent has to be updated only for the path that stopped the console.

### Probe

- Tells which frames were late by the refreshes of the screen that the game waited for and those that went by. A frame used to be late when it took over 17.55 ms, so every frame of a game at 30 fps was, and so were some of a game at 60 whose work varies.
- Holds up no frame of a game that works for 14 of its 16.7 ms while it answers. What a large reply takes to encrypt is done in the time that the game leaves over: reading the frame times or 64 KB of memory from a game that works for 12 of its 16.7 ms made one frame late each time.
- Serves the SD card while the game runs: `push`, `pull`, `ls`, `rm` and `mkdir`, and their tools, no longer need the agent. They take no memory from the game's heap and make no frame late in one that works for 14 of its 16.7 ms.
- Takes 5 KB less of the game's memory, with all of this in it.

### Host

- `rc3ds metrics`, `game_metrics` and the studio tell the frames per second beside the late frames, and the studio's chart draws the time that a frame has at the game's own pace.
- Tells what an error of the SD card means beside its number: nothing with that name, something there already, a directory, a path too long, a full card.
- `rc3ds reserve MINUTES --for PURPOSE` keeps the console for the project of the directory it runs in. The other projects of the same user on the same host can go on looking at it, but not change what it runs, until `rc3ds release` or the end of the time.
- `rc3ds discover`, `rc3ds info` and the error of a console that is busy tell which projects use it, since when and with what.
- `rc3ds input`, `play_input` and scenarios wait for a game that takes up to 10 s over one frame, as one that loads a level does; `rc3ds input --stall SECONDS` changes it. They used to give up after 2 s without a frame. A game that draws frames but reads no input is still told of after 2 s, and a crash or a pause at once.

### Plugin

- New tools: `reserve_console` and `release_console`. `discover_consoles` tells who else uses each console.

### Console agent

- Refuses a path of over 242 characters for a file that it is to write, and of over 253 for the rest. A path of 255 stopped the console with a kernel panic.
- Reaches the SD card without the C library: 12 KB smaller.

## 0.4.0, 2026-12-23

A change no longer costs an install. A new build goes into the game while it runs, the game starts over in its own process, and it can be taken back in time, also out of a crash. Measured on an Old 3DS XL with `python -m rc3ds.bench`, medians: a change reaches the running game in 0.07 s, where stopping, installing and launching it takes 12.0 s; starting over takes 0.10 s; going 60 frames back, 0.10 s; a picture of both screens, 0.08 s. The figures are in [research](docs/research.md#changing-a-running-game).

### Probe

- Replaces a running game's functions and constants between two frames. The game keeps its state.
- Stops the game's main thread before an instruction, or after one that changes some of its memory, and lets it go on.
- Runs the game's `main` again in the same process.
- Goes on from the start of the frame that crashed, once the host has put a fix in.
- Records the game: its memory every 30 frames, by the pages that changed, and the time and input of every frame. Any recorded frame can be gone back to and played again, bit for bit, with its sound.
- Sends only what changed on the screens since the picture that the host has. It is as fast as the console can compare: eight columns at a time, by a digest.
- Gives the picture of the last frame that a `step` ran when both are asked for together, also on a console, whose display shows it only at its next refresh.
- Takes no time from a game that is only watched: the studio's pictures are made in the time that the game leaves over. A game that works for 13 of its 16.7 ms lost half of its frames to them at first, and now 1 in 2,900.
- Reads and writes the game's memory for the host.
- Notes when the game enters and leaves the functions that the host hooked, when it waits, and when a variable changes in between.
- `probe.mk` compiles the game so that its functions can be replaced one by one. `RC3DS_RELOAD := no` turns it off.
- Answers a host that connects after a crash inside `malloc`. It used to wait for good for the heap that the crash had left locked.

### Host

- `rc3ds reload GAME.elf` puts a build into the running game; `--watch` does so each time it is built.
- `rc3ds run GAME.elf` runs a build from its beginning, in the process that runs when it can and with an install when it cannot. `--record` records it from its first frame.
- `rc3ds peek` and `rc3ds poke` read and set any variable by its name in the source: `player.position.x`, `enemies[2]`.
- `rc3ds record`, `rc3ds rewind` and `rc3ds replay` go back a number of frames, to a frame, or to the last frame that changed a variable, and play from there, once or in a loop.
- `rc3ds studio [GAME.elf]` opens a page in the browser with the live screens, frame times, variables and log of the running game. It plays, holds, steps, records, rewinds, loops, films, profiles and edits it, puts every new build of the ELF into it, and shows where it crashed.
- Programs of one user share the console: while the studio is open, commands and agents go through its connection instead of waiting for it to end.
- A command that is ended by Ctrl-C, by `SIGTERM` or with its terminal leaves the game in order. What a debugger or a profiler that was killed left in the game's code, the next command takes out.
- `rc3ds film FILE` makes a video of a recorded game with every one of its frames, at the rate it ran, as an animated PNG or whatever ffmpeg writes.
- `rc3ds profile` shows which functions of the running game take its time, without another build. `--slowest` and `--at` profile a frame that the recorded game already ran.
- `rc3ds blame VARIABLE` tells which line of the source changed a variable of the recorded game last, in the optimized build that runs.
- `rc3ds gdb` serves GDB's remote protocol, so the `gdb` of devkitARM debugs the running game: breakpoints, steps, `watch`, and all of them backwards in a recorded game, also from a crash.
- Reads the lines of the source out of the ELF by itself: a crash no longer needs `arm-none-eabi-addr2line`, nor `$RC3DS_ADDR2LINE`.
- Shows the functions and variables of C++ by their names in the source: `game::Ball::step`, not `_ZN4game4Ball4stepEv`.
- `rc3ds test --in-place` starts scenarios in the game that runs instead of launching it again.
- `python -m rc3ds.bench --edited GAME.elf` measures all of it.

### Plugin

- New tools: `run_game`, `reload_game`, `read_variables`, `set_variable`, `record_game`, `rewind_game`, `replay_game`, `profile_game`, `blame_variable`, `debug_game`, `film_game` and `show_frames`, which gives an agent several frames of the game in one image, as a single picture shows no motion. The skills work with them first and install last.

### Console agent

- Sends only what changed on its screens, as the probe does.
- The agent and the probe no longer hold back the end of a reply that takes more than one TCP segment until the host acknowledges its start.

### Examples

- `examples/hot-reload`: a game to change while it runs.

## 0.3.0, 2026-12-11

The agent's own look on the console, at no measurable cost. Measured on an Old 3DS XL with the agent's own timer, around its drawing: an idle frame spends 5.2 µs on the screens, 0.03% of a frame; a redraw takes 2.5 ms and comes only when the state changes. The network bench was not repeated: the console was reached over a VPN whose latency hides differences of this size. The figures are in [research](docs/research.md#agent-screens).

### Console agent

- Wears the project's look in the HOME Menu: its own icon, banner and banner sound. The probe demo gets its own icon and banner.
- Draws its top screen: the logo, the state with its pairing code or install progress, and its address and build. The bottom screen shows its log in the brand's colours with the time of day. Both are redrawn only when they change.
- Takes screenshots of its own screens: `rc3ds screenshot` and `take_screenshot` show the agent when no game runs.
- Lets the host read its last replies before it exits. Over a slow link the reply to the install that updated the agent was sometimes lost, and the host waited 120 s for it although the update had worked.

### Probe

- Lets the host read its last replies before the game returns to the agent.

### Host

- Closes its side of a connection as soon as the console ends the stream.

## 0.2.0, 2026-12-08

Faster and lighter. Measured on an Old 3DS XL against 0.1.1 with `python -m rc3ds.bench`, medians of 5 runs before and 10 after; the figures are in [`docs/bench`](docs/bench) and [research](docs/research.md#bench).

### Console agent

- Serves the network for the whole frame instead of once per frame: a request's round trip went from 16.6 to 5.3 ms, connecting from 102 to 41 ms and pushing 1 MiB from 3.68 to 2.53 s.
- Reads files unbuffered, one read of the card per chunk: pulling 1 MiB went from 2.91 to 2.55 s.

### Probe

- Gives the socket service 128 KiB instead of 512 KiB: the game keeps 384 KiB more of its heap, with screenshots and input as fast as before. The game's frame and CPU time are unchanged.

### Host

- `python -m rc3ds.bench` measures the loop on a console and compares two results.
- Waiting for input pauses for the frames left instead of every 20 ms: pressing A until the game has read it went from 78 to 46 ms, and a long input asks a few times instead of every 20 ms.
- Agent commands and tools reached while a game runs say which game runs and how to stop it, instead of `unknown_type: no handler for this type`. Probe commands reuse the session's hello, saving a round trip.

### Plugin

- The skills say how long install, launch and stop take, to stop a game before installing, to relaunch without reinstalling, to ask for the top screen alone, to take the screenshot within `play_input`, to read the log from its cursor, and to read a crash's log before `stop_game`.

### Unchanged

- Install, launch and return take as long as before, 6.5, 3.0 and 3.0 s: the console's title manager and its switch between applications take that time, as [research](docs/research.md#bench) shows.

## 0.1.1, 2026-12-08

Repository and documentation only. The agent, the probe, the protocol and the host's code are the same as in 0.1.0; the agent's build number differs only because it counts commits.

### Security

- `SECURITY.md`: what the design protects, what stays plain on the network, and how to report a vulnerability privately through GitHub.
- Dependabot opens weekly updates for the GitHub Actions and the host's Python dependencies.
- `CODEOWNERS` names the owner of every path; pull requests from anyone else need the owner's approval.

### Documentation

- The architecture diagram shows pairing and sealing on the wire, and the README's badges show the latest release.

## 0.1.0, 2026-12-08

The first release. Tested on an Old 3DS XL with Luma3DS 13.4.0 and system 11.17.0.

### Console agent

- Installs CIAs over older builds, launches and deletes titles, and reports the model, system and Luma versions, battery, Wi-Fi and free space.
- Copies files to and from the SD card, lists, deletes and creates directories.
- Announces itself on the network every 2 s, so the host finds it without an address.
- First install through FBI's QR code with `rc3ds bootstrap`; after that, installing a new `rc3ds-agent.cia` updates the agent, which answers again about 3 s later.

### Probe

- A static library added to a game with one line in its Makefile; the game's source does not change.
- The game's output, both screens as PNG, input played on exact frames, pause and frame stepping, and a paused launch at frame 0.
- Crash reports for data and prefetch aborts, undefined instructions, VFP exceptions, failed asserts and `abort`, symbolicated against the game's ELF. A crashed game returns to the agent on its own after 30 s.
- Frame, CPU and GPU times, memory, and budgets that fail a run.
- Values the game names through `rc3ds_game.h`, read by tests.

### Host

- `rc3ds`, a command line for all of the above, and `rc3ds-mcp`, an MCP server with the same operations for AI agents.
- Scenario tests in TOML with golden screenshots and JUnit XML: `rc3ds test` and the `run_test` tool.
- `python -m rc3ds.soak`, which repeats the whole loop for as long as asked.

### Security

- A host pairs once with a six-digit code shown on both screens and accepted with A. The console serves paired hosts only.
- Every frame after `hello` is sealed with ChaCha20-Poly1305, with keys from X25519 and BLAKE2b (Monocypher).

### Claude Code plugin

- Registers `rc3ds-mcp` and adds four skills: build and deploy, test with scenarios, debug a crash, measure performance.
- `claude plugin marketplace add SergioDeIscarValera/3ds-remote-controller`, then `claude plugin install rc3ds@3ds-remote-controller`.

### Known limits

- Nothing was measured on a New 3DS.
- Games must be built with the probe and installed as CIAs; `.3dsx` and titles without source are not supported yet.
- A game that crashes while holding a lock its exit needs, such as `malloc`'s, does not return to the agent; the console then needs a button press.

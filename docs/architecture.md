# Architecture

Status: scope and license confirmed on 2026-12-06. The five hardware risks were measured the same day on an Old 3DS XL. Phases 1 to 3 are complete and validated on the console. The facts behind each choice are in [research.md](research.md).

## Goal

An AI agent, or a person at a terminal, builds a 3DS homebrew game and then deploys, runs, observes, tests and debugs it on a real console over Wi-Fi. After the console is switched on and the agent app is opened, nobody touches it.

## Scope

In scope for v1:

- Games built from source with devkitARM and libctru, packaged as `.cia`.
- A console running Luma3DS, on the same LAN as the host.
- Old 3DS as the performance baseline: one application core at 268 MHz. New 3DS only gets faster.

Out of scope for v1:

- Titles that cannot be rebuilt (commercial games). They need code injected by a 3GX plugin or a replaced system module.
- Streaming every frame of a game that runs. The network and the console's processor allow a part of them; a film of a recorded game has them all, but is made afterwards.
- `.3dsx` deployment. The path exists (`hb:ldr`) but is unproven from a CIA app.

## Constraints that shape the design

1. Only one application runs at a time. A resident app cannot stay alive while the game runs.
2. Luma cannot start a new background module, so there is no always-on daemon without forking Luma or replacing a system module.
3. The Rosalina debugger and input redirection must be enabled by hand after every boot.
4. An unhandled crash leaves the console waiting for a button press.
5. FBI prompts on every install and is frozen.

Consequence: control is split between a resident app that owns the console while no game runs, and a library inside the game while it does.

## Components

```
 host                                        console
┌───────────────────────────────┐           ┌──────────────────────────────┐
│ MCP server ─┐                 │           │ agent (CIA, resident)        │
│ CLI ────────┼─► application   │   TCP     │   install, launch, files,    │
│             │   services      │◄─────────►│   device info, self-update   │
│             │      │          │           ├──────────────────────────────┤
│             │   device port   │           │ game + probe (static lib)    │
│             │   ├ console     │◄─────────►│   logs, screenshot, input,   │
│             │   ├ simulator   │           │   metrics, state, crashes    │
│             │   └ emulator    │           └──────────────────────────────┘
│ toolchain: make, makerom, gdb │              both built on the same core
└───────────────────────────────┘
```

| Component | Language | Role |
|---|---|---|
| `core` | C17 | Wire codec, framing, command dispatch. No libctru calls: everything reaches the platform through a small interface, so it also builds for the host. |
| `agent` | C17 | Resident CIA. Installs and deletes titles through `am:net`, launches them by chainload, moves files, reports device state, draws its state and log on its screens, updates itself. |
| `probe` | C17 | Static library linked into the game in development builds. Serves logs, screenshots, injected input, metrics, named state values and crash reports, changes the running game's code and variables, records it and takes it back, and returns to the agent on exit. |
| `simulator` | C17 | `core` plus a POSIX platform layer. A Linux process that speaks the real protocol, for tests without hardware. |
| host package | Python | One core used by a CLI and an MCP server. Build orchestration, transport client, image decoding, crash symbolication, test runner, first-install server with QR. |
| plugin | Markdown, JSON | Claude Code plugin: MCP registration, skills, marketplace manifest. |

Working name for the technical prefix: `rc3ds` (library `librc3ds.a`, CLI `rc3ds`, Python module `rc3ds`).

## Decisions

| # | Decision | Reason | Rejected alternative |
|---|---|---|---|
| 1 | Resident `agent` app plus in-game `probe` library | Works on stock Luma with normal application permissions | Background system module: Luma cannot start one; replacing a system title risks the boot path |
| 2 | Portable `core` behind a platform interface | The protocol and dispatch logic get unit tests, sanitizers and fuzzing on the host; the simulator gives end-to-end tests in CI | libctru calls spread through the code: only testable on the console |
| 3 | Own binary protocol over TCP | Framebuffers and CIA streams are binary; fixed headers need no allocation on a 268 MHz CPU | HTTP and JSON on the console: parser weight and copies for no gain. The host still presents JSON to agents |
| 4 | Host in Python with `mcp` 2.x pinned | In-process tests cover the current protocol; one package gives CLI and server; image and GDB tooling are mature | TypeScript: equal stability, weaker test transport for the 2026 protocol |
| 5 | Input injected by wrapping libctru HID at link time (`-Wl,--wrap`) | The game source does not change; no dependency on Rosalina | Rosalina InputRedirection: manual enable every boot |
| 6 | Crashes captured with `threadOnException` | The game reports its own registers and stack, then returns to the agent; the loop stays unattended | Luma dump files: written only after a button press |
| 7 | FBI and a QR code for the first install only | It is the installer every modded console already has | FBI for every deploy: one prompt per install |
| 8 | Rosalina GDB as an optional backend | Real breakpoints and watchpoints when a person is present to enable it | Reimplementing a debugger |
| 9 | MIT license | `probe` is linked statically into other people's games | Copyleft: would bind every game that links the probe |
| 10 | Titles are always installed with `AM_StartCiaInstallOverwrite` | Measured: it works whether or not the title exists and on the running title itself; a first install costs about 10 s more than an overwrite | Delete then install, as FBI does: pays the first-install cost every time |
| 11 | The agent announces itself by UDP broadcast every 2 s; hosts also query | Measured: the console missed 38 of 40 broadcast queries, but every announcement arrived. Wi-Fi power saving makes a 3DS a poor receiver of broadcasts and a good sender | Query-only discovery, as 3dslink does: needs retries and still fails often |
| 12 | Default port 33300, TCP and UDP | Unassigned by IANA | 17500: assigned to Dropbox LAN sync, which a PC on the test network was running |
| 13 | A new build goes into the running game as the functions that differ, linked on the host from the ELF's own relocations | An install, a launch and a return cost 12.5 s and lose the game's state. The console only copies bytes and flushes caches | The game's logic in a shared library: changes how the game is written, and the 3DS has no loader for one in an application |
| 14 | A recording keeps whole moments of the memory and, between them, the time and the input of each frame | Frames replay exactly when a game sees the same clock and the same buttons, so a moment every 30 frames reaches all of them | A copy of the memory each frame: no room, and no time to make it. The input alone: every step back would replay the game from its start |

## Protocol

- One TCP connection per client. Little-endian. Every frame starts with a 16-byte header:

  | Offset | Size | Field |
  |---|---|---|
  | 0 | 4 | Magic `RC3D` |
  | 4 | 1 | Protocol version, currently 1 |
  | 5 | 1 | Flags: bits 0-1 kind (0 request, 1 response, 2 event), bit 2 more frames follow, other bits zero |
  | 6 | 2 | Message type |
  | 8 | 4 | Request id |
  | 12 | 4 | Payload length, at most 65,536 |

  A receiver rejects a wrong magic, an unknown version, a reserved flag or an oversized payload before reading further, so its buffers stay bounded.
- First exchange is `hello`: protocol version, role (`agent` or `probe`), feature bits, title id. The host refuses a major version it does not know.
- Requests carry an id; responses echo it. Unsolicited events (log lines, crash, exit) use id 0.
- Large payloads (CIA, framebuffers, files) are streamed in chunks with a final status, so neither side buffers a whole file.
- A title that exits, the agent for a launch or the probe on its way back, ends the stream and waits up to 500 ms for the host to close its side before it resets the connection. Its last replies reach the host even over a slow link, and the title never waits longer on the socket service.
- Message layouts live in `protocol/messages.toml`. `protocol/generate.py` turns it into field tables for one small codec per language; the generated files are committed and CI fails when they are out of date. Both test suites check the same golden bytes.
- Discovery over UDP on the default port. A query is a bare `discover` request header; the agent answers with its card (role, build, title id, TCP port, user name) and also broadcasts the card as an event every 2 s. Datagrams that are not an exact query get no answer. Hosts take a fixed address instead when one is configured.
- While it is connected, the host sends an empty datagram every 150 ms to the discard port of the console, where nobody listens. Without traffic the console's radio goes to sleep after some 300 ms, and what is sent then waits 120 ms at the median and over 400 at times. The MCP server goes on for a minute after each call. A [burst](#probe) has all of the user's programs stop it for a while.
- Pairing and sealed sessions: the console serves only a host it was paired with, and every frame after `hello` is sealed. See [Sessions](#sessions).

## Launch and return

1. Host asks the agent to launch a title. The agent stores its own title id in the 0x300-byte deliver argument, sets the chainloader and exits.
2. The game starts. The probe reads the deliver argument and listens on the same port the agent used. The host reconnects to the console; the hello reply says whether it reached the agent or a probe.
3. On exit, on host request or after a crash report, the probe chainloads to the agent.

The deliver argument starts with a magic number. `APT_ReceiveDeliverArg` reports an argument as received on a cold boot too, so the flag alone does not identify a chainload.

## Agent screens

The agent draws both screens itself, in software, without the GPU or libctru's console:

- **Top screen.** It shows the logo, the address and build, and a panel with the state:
  - waiting;
  - connected;
  - a pairing code to accept with A or refuse with B;
  - an install with its progress;
  - a launch;
  - an update of itself, then the build it updated to;
  - an address it could not listen on.
- **Bottom screen.** It shows the keys the agent answers to, then its last lines with the time of day: gold for what went well, blood for what failed.

| Concern | How |
|---|---|
| Cost | Each screen is drawn whole once. After that, only the panel or the lines are redrawn, and only when they change, so an idle agent spends nothing on its screens. Both screens are single-buffered BGR8, written in the display's own column order. On an Old 3DS XL an idle frame spends 5.2 µs on them and a redraw 2.5 ms: [research](research.md#agent-screens) |
| Artwork | `tools/brand/screens.py` generates `home_assets.c`. The background is stored as palette runs in the display's pixel order. The fonts are Inter and JetBrains Mono as four-bit glyphs. The panel and footer sit on flat colours, so a redraw is a fill and some text |
| Checks | Host tests cover the state, the redraws and the clipping. `make -C device/agent preview` draws every state as PPM files. The simulated agent draws its screens with the same code, and an integration test checks their orientation and colours through a screenshot |

## Probe

A static library, `librc3ds-probe.a`, linked into the development build of a game. The game's Makefile includes `device/probe/probe.mk`, which adds the library and its `-Wl,--wrap` flags; the game's source does not change.

| Concern | How |
|---|---|
| Start | The first call to the wrapped `aptMainLoop` starts one network thread on the game's core, at a priority above the game's main thread. It serves the shared endpoint with role `probe`, so discovery finds the game too |
| Sockets | The probe owns `soc:`. `socInit` refuses a second user and `socExit` has no reference count, so the wrapped pair answers the game with success and leaves the service running |
| Return to the agent | A launch from the agent leaves the agent's title id in the deliver argument. The probe makes it the chainload target at start, so every normal exit of the game returns to the agent. A stop request makes the wrapped `aptMainLoop` return false: the game leaves its loop, runs its own cleanup, and `aptExit` jumps. A close ordered from the HOME Menu skips the jump. The wrapped `__libctru_exit` then ends the process with its heap still mapped, unless a homebrew loader started the game: threads the game left running, such as GSP's event thread after a crash, must never run on a freed stack, as [the soak found](research.md#exit-after-a-crash). Without a jump, it first calls what `aptExit` left in `__system_retAddr`, which [completes the close](research.md#closing-without-the-agent) with the system |
| Input | The wrapped `hidScanInput` and getters merge injected buttons, touch and circle pad with the real ones, then derive pressed and released keys from the merged state. Sequences are timed in scans, one per frame in a typical game |
| Logs | stdout and stderr also go to a ring buffer, and still reach the game's console. The host reads them from a cursor or receives them as events |
| Screenshots | The framebuffers that the game presented last, once the GPU is done, or those that `GSPGPU_ImportDisplayCaptureInfo` tells the display shows, copied by the game's thread between frames, or by the agent between its own. The probe takes each byte's difference from the pixel before and compresses both screens as one LZ4 block, the codec chosen by [measurement](research.md#screenshot-compression); the host reads it in chunks, decodes it in pure Python, rotates and writes PNG |
| Changes on the screens | `screen_changes` names a picture the host has, or none. The probe cuts both screens into stripes of eight columns, as the display's memory runs by columns, and takes a digest of 64 bits of each. It sends the stripes whose digest differs from that picture's, compressed as above, and a name for the new picture, which is a digest of all of them: equal screens have equal names. The first bytes come with the reply, so a small change takes one round trip. Asked for right after a `step`, it waits for the last of its frames, and shows what the game presented in it: the display takes that only at its next refresh |
| Watching a game | A picture `at_leisure` takes no time from the game. A thread that goes after all of the game's own compares the screens, packs what changed and sends it, and writes the caches back 16 KB at a time, as nothing else runs while the system does that. Other requests are answered in between. When it takes half a second, or somebody needs what it holds, it goes as fast as the thread that serves. The frame on such a picture may be half drawn |
| Bursts | What the host asks takes time from the game's frames, which can change what a fault does. `burst` asks for the next pictures of one screen, and the host then sends nothing, not even what keeps the radio awake, and has its user's other programs send none of that. The probe waits until nothing came from the network for as long as asked. A thread that goes after all of the game's own then copies each picture as the wrapped `gspPresentBuffer` presents it, and keeps it if the game has not presented another since: until then it does not draw over it. When it was too late for one, the pictures start over, to be in a row. After three of those, the copies go before the game. They stay in the part of the heap that the game has not reached, of which they take half at most, and so does the stack of that thread, which ends with the burst. The reply comes once the game has all that there is room for |
| Large replies | Sealing 64 KB takes 10 ms, and the thread that serves goes before the game's main one. It hands a frame of 4 KB or more to the thread that makes the pictures at leisure, which seals or opens it in the time that the game leaves over, and waits for it. After 100 ms, as in a game that loads and leaves none, that goes as fast as the thread that serves |
| SD card | The agent's file requests work with a running game too. The same code serves both, over the FS service alone: it takes nothing from the game's heap nor from its C library's files, and opens a file for each part that it reads, so the game can go on writing it |
| Crashes | A `threadOnException` handler set from the main thread, the default for threads without one, records the fault, registers and the first KiB of stack. Wrapped `__assert_func` and `abort` record the message and the call. A GPU that hangs is a crash too: citro3d waits without end for a command list that the GPU never finishes, so the wrapped `gxCmdQueueWait` gives up after 2 s without a command done, records which one it was and [brings the GPU back](research.md#a-gpu-that-hangs), so that the game can go on, start over or end, and the next one draws. The crashed thread then waits for a stop, or 30 s, and exits, so the game returns to the agent with nobody at the console. The host reads the report and symbolicates its addresses against the game's ELF |

Pull requests, each validated on the console with a sample game that links the probe:

1. The probe serves `hello` and `stop` from inside the sample game, and the game returns to the agent. Host: wait for a probe after a launch, `rc3ds stop`
2. Logs
3. Screenshots
4. Input
5. Crash reports and symbolication
6. MCP tools for the above, and documentation

## Metrics

The probe measures the game from inside, every frame, and keeps the last frames in memory for the host to read. Nothing is sent unless the host asks.

| Measure | How | Source |
|---|---|---|
| Frame time | Interval between calls to the wrapped `aptMainLoop`, with `svcGetSystemTick` at 268 MHz | `os.h` |
| CPU time of the main thread | The frame time minus the time spent in the wrapped waits: `gspWaitForEvent`, `gspWaitForAnyEvent`, `gxCmdQueueWait` and `aptMainLoop` itself. `gspWaitForVBlank` is `gspWaitForEvent`, and citro3d waits through all three. The kernel gives no CPU time per thread. A main thread that waits on another thread of the game, on a `LightEvent` for example, has that wait counted as CPU time | `gspgpu.h`, `svc.h`, symbols of `libcitro3d.a` |
| GPU time | Difference of `totalDurationUs` of the P3D entry of `GSPGPU_GetPerfLog` between frames, after `GSPGPU_SetPerfLogMode(true)` | `gspgpu.h` |
| Memory | Heap in use from `mallinfo` of `envGetHeapSize`, `linearSpaceFree` of `envGetLinearHeapSize`, and `vramSpaceFree`, read when asked. `vramSpaceFree` is also 0 when the game never allocated VRAM through libctru. `osGetMemRegionUsed(MEMREGION_APPLICATION)` is left out: libctru takes the whole region at start, so it always reads 64 MiB | `linear.h`, `vram.h`, [measured](research.md#metrics) |
| Probe cost | Time inside the probe's own wrappers per frame, measured the same way | |

The [spike](research.md#metrics) checked each source on the console. CPU time followed a known 5 ms load to within 14 µs. The GPU time read 5 to 11 % below citro3d's own figure. The probe then cost 50 to 89 µs a frame, most of it the perf log query, under the 1 % budget. The perf log is therefore read every frame, and the measures are always on.

Pull requests, each validated on the console:

1. Spike, on the `spike/metrics` branch: done, see [research.md](research.md#metrics)
2. Frame and CPU time: a ring of the last 1024 frames, `metrics_read`, and `rc3ds metrics` with percentiles, the longest frames and the late ones. The probe counts the refreshes of the screen that the game waits for in a frame, by `gspWaitForVBlank` or at the pace of `C3D_FrameRate`, and those that went by since it waited last: a frame is late when more went by, so a game at 30 fps has two for each
3. GPU time and memory
4. Budget assertions: `rc3ds metrics --assert` fails when a percentile or a memory figure is over its limit, for scripts and CI
5. The `metrics` MCP tool, and documentation

## Tests

A test drives the game from the host and checks what it shows, what it logs, the values it exposes and how fast it runs. The game stays the one the player gets, with the probe linked in.

| Concern | How |
|---|---|
| State values | The game names the values a test may read: `rc3ds_watch_i32("score", &score)`, and the same for `u32`, `float`, `bool` and text. The calls come from `rc3ds_game.h`, a single header the game may copy into its tree; without `RC3DS_PROBE`, which `probe.mk` defines, they compile to nothing. The wrapped `aptMainLoop` copies every watched value at the start of each frame, on the game's thread, so a reading never mixes two frames. `state_read` returns the frame number and the copies. Up to 64 values, names up to 31 bytes, text up to 64 bytes |
| Frame stepping | `frame_control` pauses the game, steps it a number of frames, or resumes it. The game stops at the start of the wrapped `aptMainLoop`, after the last frame was shown, and waits there for the next order. Input sequences are timed in scans, so a test that pauses, queues input and steps sees the same frames on every run. While paused the probe still serves screenshots, state, logs and stop. The HOME Menu still opens and returns, since the probe keeps running libctru's own loop while it holds. Paused time is a wait to the metrics and the frame that held it is marked, so it is left out of the summaries. The agent can launch a title paused before its first frame, through a flag in the launch argument |
| Golden images | The host compares a screenshot with a PNG: a pixel differs when any channel differs by more than a tolerance, and the check fails when more pixels differ than allowed. Rectangles can be left out, for a clock or an animation. A failure writes the screenshot and a picture of the differences next to the golden. An update mode writes the golden instead. The PNG reader is pure Python, for 8-bit RGB and RGBA without interlacing, the form the host writes and image editors keep |
| Scenarios | A TOML file lists the steps of one test: launch, input, wait a time or a number of frames, wait until a state value holds, pause and step, expect a state value, a screenshot, a log line or a metrics budget. The first step that fails ends the test, and the result carries its reason with the game's crash report, the last log lines and a screenshot. `rc3ds test` runs files or directories and can write JUnit XML for CI; `run_test` does the same for agents |
| Hardware suite | pytest tests marked `hardware` run the whole loop on a console named by `RC3DS_HOST`: install, launch, logs, screenshots, input, crash, return, metrics, state, stepping and the demo's scenarios, then reload, start over and take back the hot reload example. CI runs the rest and skips them. The demo game gains watched values and a scene that holds still under stepping, so its goldens stay valid |

Frame stepping holds the game's thread at a point the probe already owns. The risk is what the system does to a title that does not run its loop for minutes: the pull request that adds it checks a ten-minute pause on the console, with the HOME button pressed during the pause.

Pull requests, each validated on the console:

1. State values: `rc3ds_game.h`, `state_read`, the simulator, `Probe.read_state` and `rc3ds state`
2. Frame stepping: `frame_control`, paused frames in the metrics, screenshots while paused, and `rc3ds pause`, `step` and `resume`
3. Launch paused, before the first frame: a flag in the launch argument, `rc3ds launch --paused` and the `paused` argument of the MCP tools
4. Golden images: the PNG reader, the comparison and `rc3ds screenshot --expect`
5. Scenarios: the file format, the runner and `rc3ds test`
6. The `game_state`, `step_frames` and `run_test` MCP tools, and documentation
7. The hardware suite and the demo's scenarios

## Changing a running game

An install, a launch and the return to the agent cost [12.5 s](research.md#bench), and the game loses its state each time. The three parts below replace them while a game runs. They need nothing in the game's source: `probe.mk` compiles the game with flags that keep a function's code out of others, unless it is short and `static`, or short and in C++, and links it with its relocations. What that [costs a game](research.md#the-compilers-flags) is next to nothing.

### Reload

`rc3ds reload GAME.elf` compares a build with the one that runs and puts what changed into the game, between two frames.

| Concern | How |
|---|---|
| What changed | The host reads both ELFs and compares each function and constant without the addresses in it, which move from build to build. The linker stamps each build, and a digest of the stamp and the code of the running game tells which one it is. The console works it out 32 KB at a time, as it goes ahead of the game. A game built without a stamp has all of its constants compared too, which takes seconds with several MB of models in them |
| Link | Each changed function is linked at a new address, against the addresses of the build the game started from. That build keeps its place and its variables for as long as the process lives, and every reload starts again from it |
| Jump | The old function's first instruction becomes a branch to an island beside the game's code, which jumps to the new one. There is room for 2048. An ARM branch reaches 32 MiB, and the heap lies further away. The old address stays the function's address, so callbacks and tables that hold it reach the new code |
| Memory | New code goes to an arena in the game's heap, 64 KiB at a time, mapped with execute permission by `svcControlProcessMemory`. The game's own code is written through the uncached mapping of the physical memory that Luma3DS gives every process, so its pages keep their permission and a stray write of the game still faults |
| Moment | The wrapped `aptMainLoop` applies the patch at the start of a frame, on the game's thread, once every address in it was checked. Then the data cache is flushed and the instruction cache invalidated |
| Variables | They keep their values. One whose initial value changed gets the new one only if the game never set it, or if `--reset` names it |
| After a crash | The registers at the start of every frame are kept. A game that crashed goes on from the start of that frame, with the new code |
| Refused | What cannot change in place, such as the size of a structure or a variable, is refused before anything is written, with the reason. `rc3ds run` starts the new build instead |

`rc3ds peek` and `rc3ds poke` read and set any variable by its name in the source, through the ELF's debug information.

### Starting over

`rc3ds run GAME.elf` runs a build from its beginning. When it can, it does so in the process that runs: `aptMainLoop` returns false, `main` returns, the game's own variables get their first values, its C++ objects are constructed again and `main` is called once more. The variables of libctru's services stay, as they describe what the process has open; the host tells one kind from the other by the files in the debug information. When it cannot, `run` installs and launches the CIA beside the ELF. `rc3ds test --in-place` starts each scenario's game this way.

### Recording

`rc3ds record` keeps the game's past. `rc3ds rewind` takes the game back to a frame of it, `rc3ds replay` runs the same frames again, and `rc3ds rewind --to-change VARIABLE` finds the last frame that changed a variable.

| Concern | How |
|---|---|
| Moments | Every 30 frames the probe keeps the game's memory: its variables, the heap in use, the linear memory in use and the stack of the main thread. Only the pages of 4 KiB that differ from the moment before take room, 16 MiB by default. When it runs out, old moments go. A digest of 64 bits tells whether a page differs, so the page kept is not read again: keeping a moment reads the game's memory once, as fast as the console can |
| Journal | For every frame, the ticks that `svcGetSystemTick` gave the game and the state of its buttons, touch and circle pad |
| Going back | The moment before the frame is put back, then the frames up to it run again without waiting for the display. They get the ticks and the buttons of the journal, so each comes out the same, bit for bit. If the game asks for them in another way than it did, the replay has strayed, and the status says at which frame |
| Finding a change | The replay takes a CRC-32 of the variable at the start of each frame. The host walks back one moment at a time until a frame changed it |
| Cost | Keeping a moment takes time in one frame. The next one is put off until keeping them takes at most a fiftieth of the game's time, and that frame is left out of the metrics. When the game goes on after it went back, a moment is kept at once if the one before is far, so going back again there replays little |
| Reload and poke | What the host writes goes into every moment too, so a fix holds in the past. A loop over the frames before a crash shows each edit in the very situation that broke |
| Sound | ndsp's channels go back with the game. The probe queues again the buffers that were playing |
| Film | `rc3ds film` goes back to a frame and asks for a step and for what changed on the screens, frame after frame. The game waits for each picture, so none is lost, and it does not notice: it gets the time and the input of the journal |
| What stays | The variables of libctru's services and of the probe, and the stacks of other threads: they describe what the process has open now |

### Profiling

`rc3ds profile` tells which functions of the running game take its time, with no other build. Of a recorded game, `--at` and `--slowest` profile a frame that it already ran.

| Concern | How |
|---|---|
| Hook | The first instruction of each function becomes a branch to a stub that the host wrote for it: the stub calls the probe, runs the instruction that the branch took the place of, and goes on with the function. The probe puts its own address in place of the function's return address, so it hears when the function returns too |
| Which functions | Those of the game's own files, and the library functions that they branch to. One whose first instruction only works where it is, or that a loop of its own jumps back to, is left out and named |
| Trace | An event of 8 bytes, the tick and the function, as each is entered and left on the main thread. The host reads the list when the frames are over and rebuilds the calls |
| Waits | The probe notes the game's waits for the GPU, the display and the system, so the profile tells work from waiting |
| What the hooks cost | The probe hooks a function that does nothing and times it. The host takes that much out of every call |
| An earlier frame | The game goes back to it, runs it with the hooks in, and goes back to where it was. The probe keeps the frame it leaves, so the game finds everything as it was, also after a reload. The probe keeps the CPU time of its last 1024 frames by their numbers, and so knows the slowest |

### Blaming

`rc3ds blame VARIABLE` tells which line of the source changed a variable of the recorded game last. It is made of the parts above, and the game needs no other build and no breakpoint.

| Concern | How |
|---|---|
| The frame | The search of `rewind --to-change` finds the last frame that changed the variable |
| The function | That frame runs with its functions hooked, and at each event the probe compares the variable, of up to 256 bytes, with what it was. A change goes into the trace with the new content, so the code that ran since the event before made it |
| The instruction | The frame runs again, now with every store and every call of those functions marked: each becomes a branch to a stub that notes the mark and then does what the instruction did. The last mark before the change is the instruction that made it |
| The line | The ELF gives the line of that instruction and the functions that it was built into |
| Where the value is from | The compiler may put off a write until long after the line that it is of. The host follows the register that was stored back through the function, to the instructions that worked its content out, and tells their lines when they are others |
| After a reload | The frames before it run with the new code, as in any replay. The lines told are those of the new code |
| What cannot be marked | Nothing may come between `ldrex` and `strex`. A function that has them is told by its name and by the calls around the change |

### Debugging

`rc3ds gdb` speaks GDB's remote protocol on the host, to a `gdb` from devkitARM that knows nothing of the console. The processor's debug hardware is not used and the kernel is not asked to debug the process: the game stops because it calls the probe, and goes back because it is recorded.

| Concern | How |
|---|---|
| A place to stop | The instruction there becomes a branch to a stub that the host wrote. The stub asks the probe, which keeps the game's thread waiting, or lets it run the instruction that the branch took the place of. Such a place costs nothing until the game comes by it |
| A step forwards | The host reads the instruction, works out where it leads from the registers, and has the game stop there. A few requests go in one batch, and the probe answers once the game has stopped |
| A position | The frame, and how many times the game came by an address since the frame started. The frame runs the same way every time, so the game can be taken to any position again |
| A step back | The probe goes to the start of the frame and runs it again, with the places that may come right before noted: the last one passed is where the step back ends. Where only one instruction can come before, the host knows it without that |
| `reverse-continue` | The same with the breakpoints as places, in this frame, then in the frames from one kept moment to the next, further and further back |
| `watch` | The probe compares what is watched, up to 8 ranges and 256 bytes, wherever the game comes by a place and at the start of each frame. When a change is seen the first time, the parts of `rc3ds blame` find the instruction that made it. It becomes a place, as does what follows it, so from then on the game runs at full speed and stops exactly there |
| `watch`, backwards | The recording finds the last frame that changed the range, and a replay of that frame the last change in it |
| A crash | The frame that crashed runs again up to the instruction that crashes, and the game waits before it. Its registers and variables are those of the crash, and the game is still alive |
| When it leaves | The branches come out and the game runs on. If the host is gone without a word, the probe lets go of the game by itself |

### The studio

`rc3ds studio` serves a web page from the host. Its server, its page and what connects them are this project's own and add no dependency.

| Concern | How |
|---|---|
| Live screens | The host asks for what changed on the screens up to 30 times a second, [at leisure](#probe), and passes the console's own compressed stripes on. The page decompresses them, so the host spends next to nothing. A page that cannot keep up, or that opens later, gets a whole picture |
| Scrubbing | The slider asks for the frame under it. While the console is on its way there, the places the slider passes are skipped but the last |
| Orders | Each is one request, answered with what came of it or why it failed. What moves the game to another frame waits for whatever moves it already |
| Who may use it | It listens on this host only, unless told otherwise. The link carries a random key after its `#`, which browsers send to no server; the page sends it with every request, and without it the server serves only the page's own files. So another site that is open in the browser can do nothing. The page runs no script but its own. Unlike what goes to the console, HTTP is not sealed: with `--address 0.0.0.0`, whoever listens on the network can take the key |
| Sharing the console | The console serves one client at a time. The program that stays connected listens on a UNIX socket in a directory of the user, and `rc3ds` programs look there first. Their requests go to the console between its own, in their order. A picture is asked for and read whole before anyone asks for another, as the console keeps the rest of only one. If a program leaves an install, a file or breakpoints behind, the one that shares calls them off, as the console does when a client of its own leaves |
| Taking turns | Programs that share a console could spoil each other's work: one hooks a function that another replaces, or rewinds a game that another films. What changes the game's code or its variables, holds it, lets it run or takes it to another frame first takes a lock on a file beside the socket, for as long as it works: a reload for a tenth of a second, a debugger for its whole session. Whoever waits longer than 15 s is told so |
| Several projects | Nothing on the console tells the programs of one project from another's, so each would install its game over the one that another tests. Every program leaves word of the changes it makes, by the console's id, in the user's state directory: `rc3ds discover` tells who, what and when. `rc3ds reserve` keeps the console for a project for some minutes. A connection of another project is refused at its first request that changes what the console runs, and may still look. It is an agreement among the programs of one user on one host: the console knows nothing of it |

### Limits

- A reload does not follow C++ exceptions through the code it replaced, and objects on the heap keep the layout they had.
- To start over, a game must return from `main` when `aptMainLoop` returns false, as devkitPro's template does.
- Video memory, files, the network and what the game's own threads do are not recorded. A thread that starts or ends begins the recording anew.
- A game's own threads do not go back with it: their registers and what the kernel holds for them stay as they are. One that held a lock, or waited for one, at the moment the game goes back to finds the lock as it was then. The recording also misses threads made with `svcCreateThread` instead of libctru's `threadCreate`.
- An `aptHook` added after a moment is gone from the game that goes back to it.
- The end of a sound buffer comes from the DSP at its own time. A game that decides by it may stray in a replay.
- A game that crashed on another thread than its main one can only be stopped.
- A profile sees the main thread only. A function that the compiler built into its caller counts as part of it.
- A debugger stops the main thread only, and the game's other threads run on while it is stopped. So does the console: the HOME button waits until the game goes on.
- It cannot stop between `ldrex` and `strex`, in Thumb code, or in a game whose functions were reloaded: install and launch that build to debug it. A step over a call to a function that it cannot stop in runs all of it.
- `$pc` and `$sp` cannot be written.
- `watch` tells of a change by another thread or the system at the start of the next frame. Going back, a frame that changes a value and changes it back again is not seen.
- Blame sees the main thread only too. It says so when nothing there made the change: another thread did, or the system. A write by a library function that the game calls is told as the line of the call.

### Status

All of it runs in the simulator's tests, in Azahar, and [on a console](research.md#changing-a-running-game), where the `hardware` tests change, crash, record and take back the example game.

## Release

Version 0.1.0 is the first a person outside the project can install and trust on their network.

| Concern | How |
|---|---|
| Threat | Anyone on the local network can reach the agent's port and install, launch or delete titles and read the SD card. Pairing must stop a passive listener and an active attacker on the same network. Someone holding the console is out of scope |
| Pairing | On first contact the host and the agent exchange X25519 public keys. Both show a six-digit code taken from a hash of the exchange, and the person presses A on the console when the codes match, B otherwise. That stops a man in the middle, who would make the codes differ. A shared key derived from the exchange is kept on the SD card by the agent and in `~/.config/rc3ds/` by the host, under the console's id |
| Sessions | After `hello` the client and the console each prove the shared key: each sends a random nonce and answers the other's with an HMAC. Every later frame is sealed with ChaCha20-Poly1305 under keys derived for that session, with the frame's sequence number as nonce, so a frame cannot be read, altered, replayed or reordered. `hello`, `pair` and discovery stay plain |
| The probe | A game launched by the agent reads the shared keys from the SD card, so the probe accepts the same hosts. A game started from the HOME Menu does too |
| Refusal | An unpaired host gets `hello` and `pair` answered and every other request refused with `not_paired`. `rc3ds unpair` forgets a console on the host; holding L, R and START on the agent's screen forgets every host on the console |
| Crypto | Monocypher, one C file, vendored at a pinned release with its checksum checked in CI: X25519, BLAKE2b, ChaCha20-Poly1305. The same code runs on the console, in the simulator and in the C tests, which check it against the published test vectors. The host uses Python's `cryptography` and checks the same vectors. The console's randomness comes from `PS_GenerateRandomBytes` |
| Self-update | When the agent installs its own title, it launches itself again once the reply is sent, as the spike did 50 times, and the host waits for the new build |
| Soak | `python -m rc3ds.soak` repeats install, launch, input, screenshot, crash or stop, and return, and records failures and timings. [Its hour](research.md#soak) passed 286 of 286 cycles, once the probe's exit no longer raced the game's threads |
| Skills and plugin | A Claude Code plugin registers `rc3ds-mcp` and ships skills: build and deploy, test a game with scenarios, debug a crash, measure performance. A marketplace manifest lets others install it |
| Release | `release/0.1.0` from `develop`: version, changelog, the agent and demo CIAs as GitHub release assets, then a tag on `main` |

### Pairing exchange

1. The host makes an X25519 key pair for this pairing and sends `pair_begin`: its name and a commitment, the BLAKE2b hash of `rc3ds pair commitment` and its public key.
2. The agent makes its own key pair and answers with its public key. One pairing runs at a time; another `pair_begin` meanwhile is refused with `invalid_state`.
3. The host sends `pair_finish` with its public key. The agent refuses it with `invalid_argument` unless it hashes to the commitment.
4. Both compute the code: the BLAKE2b hash of `rc3ds pair code`, the host's public key and the console's, whose first 8 bytes are read as a little-endian number modulo 1,000,000 and shown as two groups of three digits.
5. The agent shows the host's name and the code, and waits up to 60 s. A accepts, B declines. The reply to `pair_finish` waits for the answer: on A it carries the console's id; on B or after 60 s the request fails with `pairing_declined`.
6. The host asks the person at the same time whether the console shows the same code, and keeps the pairing only when both sides accept.

The commitment is what makes six digits enough. The host's key is fixed before the console's is known, and the console's is sent before the host's is revealed, so a man in the middle cannot search for keys that give both sides the same code: he matches by chance, one time in a million. Asking on the host too stops him from telling the host the console accepted.

Both sides derive the pairing key as the BLAKE2b hash, keyed with the X25519 shared secret, of `rc3ds pair key` and both public keys, and the pairing id as the first 16 bytes of the BLAKE2b hash of `rc3ds pair id` and the key. Hashes are 32 bytes long unless said otherwise. A shared secret of all zeros, which a key of low order gives, ends the exchange with `invalid_argument`. The private keys are then wiped.

| Side | Keeps |
|---|---|
| Agent | `sdmc:/3ds/rc3ds/console.id`: 16 random bytes made on first start. `sdmc:/3ds/rc3ds/pairings`: up to 16 records of pairing id, key and host name; a seventeenth pairing replaces the oldest |
| Host | `$XDG_CONFIG_HOME/rc3ds/pairings.json`, mode 0600: per console id, the pairing id, key, console name and date |

`rc3ds pair` runs the exchange; `rc3ds unpair` drops the host's record. Holding L and R, then START, for 2 s on the agent's screen deletes `pairings`. The simulator answers as `RC3DS_SIMULATOR_PAIRING` says: `accept`, the default, `decline` or `wait`.

### Sessions

1. The client sends `hello` as before. The reply now carries the console's id, which the host uses to find its pairing.
2. The client sends `session_begin` with the pairing id and 16 random bytes, its nonce. The console looks the id up in `pairings`; an unknown id fails with `not_paired`. Otherwise it answers with its own 16-byte nonce and its proof.
3. The client checks the console's proof and sends `session_proof` with its own. A wrong proof fails with `not_paired` and closes the connection. Otherwise the console replies, still plain, and from the next frame on both sides seal.

Every value below is a BLAKE2b hash keyed with the pairing key, of a label, the pairing id, the client's nonce and the console's nonce, in that order:

| Value | Label |
|---|---|
| Console's proof | `rc3ds console proof` |
| Client's proof | `rc3ds client proof` |
| Key for frames from the client | `rc3ds client to console` |
| Key for frames from the console | `rc3ds console to client` |

A sealed frame keeps its 16-byte header in clear and authenticates it as associated data. Its payload is the message sealed with ChaCha20-Poly1305 followed by the 16-byte tag, and the header's payload length counts both, so a frame may carry up to 65,552 bytes. The nonce is four zero bytes, then the frame's sequence number in that direction as 8 little-endian bytes, starting at 0. A frame that does not open closes the connection, without a reply. Fresh nonces on both sides make the keys new for every session, so a sequence number never repeats under one key.

Before a session, the agent and the probe answer `hello`, `pair_begin`, `pair_finish`, `session_begin` and `session_proof`, and refuse anything else with `not_paired`. Discovery stays plain. The host never sends anything else without a session: `rc3ds pair` is its only plain command. An endpoint given no way to find keys or make nonces does not open, so no title serves in clear.

The probe reads `console.id` when the game starts and `pairings` at each `session_begin`, so a host paired after the game started is accepted. It takes its nonces from `PS_GenerateRandomBytes`, which it starts itself; when `ps:ps` cannot be started, the game runs without the probe's port.

The risk was the cost of sealing every frame on the console's ARM11. Measured in the first pull request, ChaCha20-Poly1305 runs at 6 MB/s there: the largest compressed screenshot, 190 KB, takes 32 ms, at most 7% of its round trip. Every frame is sealed. The figures are in [research](research.md#sealing-cost).

### Self-update

`install_begin` carries the title id the host reads from the CIA. When it names the agent itself, the agent arranges the jump to its own title before it replies to `install_finish`, and the reply sets `relaunching`. As for any launch, the endpoint reads no further requests, the reply goes out and the agent leaves its main loop; the console then starts the new build.

The host waits for the old build to drop the connection, so that its last announcement is not taken for the new build. Then it waits for the agent to answer discovery again and reports the build that answered. `rc3ds install` skips `--launch` in that case, and `install_title` returns the build as `agent_restarted_as_build`. The simulator opens its port again on the same number when it installs itself.

### Plugin

The `plugin` directory is a Claude Code plugin, and `.claude-plugin/marketplace.json` at the root makes the repository its marketplace. The plugin starts `rc3ds-mcp` with `uvx` from the tag of the release it ships with, `v` and the plugin's version, so a plugin always runs the server it was tested with. Its four skills, build and deploy, test with scenarios, debug a crash and measure performance, say when to use each tool and how to read what it returns. A host test keeps the plugin true to the package: the manifests agree, the command names the package's MCP extra, its script and the release tag, a skill that shows a `uvx` command names the same source, and every tool call a skill shows exists on the server with those parameters.

Pull requests, each validated on the console:

1. Monocypher vendored, its test vectors in C and Python, and a throughput measurement on the console
2. Pairing: the `pair` exchange, the codes, the A and B prompt on the agent, keys on both sides, and `rc3ds pair` and `unpair`
3. Sessions: the nonce proof after `hello`, sealed frames, `not_paired`, in the agent, the probe, the simulator, the Python client and the MCP server
4. The agent launches itself again after a self-update
5. The soak script and its results
6. Skills and the plugin
7. The 0.1.0 release

The owner gave the go-ahead on 2026-12-08: the repository is public, its marketplace offers the plugin, `v0.1.0` is tagged on `main`, and `main` is the default branch, so visitors and the marketplace see the released version.

## Tool surface for agents

Few task-level tools, each returning a short structured result:

| Tool | Does |
|---|---|
| `reserve_console`, `release_console` | Keep the console for one project for a while, and give it back |
| `device_status` | Reachability, model, firmware, battery, Wi-Fi, free space, what is running |
| `build` | Runs the project build, returns artifacts or compiler diagnostics |
| `deploy` | Installs a CIA and optionally launches it |
| `launch`, `stop` | Start a title, return to the agent |
| `run_game`, `reload_game` | Run a build from its beginning, or put it into the game that runs |
| `read_variables`, `set_variable` | Any variable, by its name in the source |
| `record_game`, `rewind_game`, `replay_game` | Record the game, take it back to a frame, a time ago or a variable's last change, and play it again |
| `show_frames`, `film_game` | Several frames of the recorded game in one image, or a video with all of them |
| `burst_frames` | Frames in a row, in one image, that the game presents while nobody talks to the console |
| `profile_game` | Which functions took the time of the next frames, or of the slowest one recorded, and who called them |
| `blame_variable` | Which lines last changed a variable of the recorded game, from which value to which, and who called them |
| `debug_game` | What GDB prints for a list of its commands, which may go backwards. Only commands that look at the game or move it are taken, as GDB could run any program of the host |
| `screenshot` | Both screens, or one, as an image, optionally also saved to a file |
| `input` | A timed sequence of buttons, circle pad and touch, optionally followed by a screenshot |
| `logs` | Buffered output since a cursor |
| `metrics` | Frame time distribution, CPU and GPU time, memory, over a window |
| `state` | Named values the game registered |
| `step` | Pause the game, run it a number of frames, resume it |
| `run_test` | A scenario file: inputs, waits, assertions, golden screenshots |
| `crash_report` | Last crash, symbolicated against the ELF |
| `files` | List, push and pull on the SD card, through the agent or the running game |

The same operations exist in the CLI, so nothing requires an AI client.

## Validation

| Level | What runs | Where |
|---|---|---|
| Static | `-Wall -Wextra -Werror -Wconversion`, clang-tidy, cppcheck, clang-format; ruff, strict type checking | CI, every PR |
| Unit, C | `core` with ASan and UBSan, codec fuzzing | CI |
| Unit, Python | pytest, property-based tests of the codec against the golden vectors | CI |
| Integration | Host client against the simulator, including dropped connections and truncated streams | CI |
| Build | `agent` and `probe` in the `devkitpro/devkitarm` image, CIA as artifact | CI |
| Emulator | `agent` and a sample game in Azahar | Development host |
| Hardware | Full loop on a real console: deploy, launch, input, screenshot, crash, recovery; soak runs of repeated cycles; fault injection | Development host with a console |

A feature is done when its hardware test passes. Emulator and simulator results do not substitute for it.

## Performance budgets

Set against the measurements in [research.md](research.md#hardware-measurements), taken on an Old 3DS XL behind a Wi-Fi repeater.

| Metric | Measured baseline | Budget |
|---|---|---|
| Probe cost per frame when idle | 50 to 89 µs with the metrics spike, 37 to 78 µs of it the GPU perf log query | under 1% of a 16.7 ms frame, no allocation |
| Probe memory, excluding the socket buffer | not measured yet | under 256 KiB |
| Top screen screenshot, request to image on the host | 430 ms uncompressed; both screens, compressed, 79 to 309 ms for most scenes and 483 ms for a screen full of sprites | under 300 ms |
| Return from game to agent | 3.1 s | no regression |
| Agent screens per idle frame | 5.2 µs; a redraw, only on a change, 2.5 ms | under 1% of a 16.7 ms frame |
| Deploy of a 1 MiB CIA, build output to title running | about 11 s estimated: 8 s install, 3 s launch | under 10 s |
| A changed build into the running game | 71 ms, against 12.0 s to return, install and launch | under 500 ms |
| Watching a running game in the studio | 1 frame in 2,900 late while the game leaves 3 ms of each over, 1 in 25 when it leaves 1 ms | under 1% while the game leaves 3 ms |
| Large replies to the host | no late frame while the game leaves 2 ms of each over | under 1% while the game leaves 3 ms |
| Recording a game | 0.04 ms a frame, and 33 ms in one frame of about a hundred, when it keeps a moment: 2.2% of the time of the example game | under 2% of its time |

Install time is dominated by the title manager and the SD card, not by the network. Two consequences for the design:

- Development builds should keep large assets on the SD card, outside the CIA, so each deploy rewrites only code.
- The agent accepts a file push to the SD card as a separate operation from installing a title.

## Roadmap

Each phase is a series of small pull requests into `develop`.

| Phase | Outcome | Needs the console |
|---|---|---|
| 0 Foundations | Repository, license, CI skeleton, conventions, these documents | no |
| 1 Spikes | Done 2026-12-06: the five risks below measured on hardware | yes |
| 2 Protocol | Done 2026-12-06: `core`, schema and code generation, simulator, Python client, golden bytes, fuzzing | no |
| 3 Agent | Done 2026-12-07: device info, install, launch, delete, self-update, discovery, SD card files and the QR first install, through the `rc3ds` command line and the `rc3ds-mcp` server | yes |
| 4 Probe | Done 2026-12-07: logs, screenshots, input, return to the agent, crash reports and symbolication, through the `rc3ds` command line and the `rc3ds-mcp` server | yes |
| 5 Metrics | Done 2026-12-07: frame, CPU and GPU time, memory and budget assertions, through the `rc3ds` command line and the `rc3ds-mcp` server | yes |
| 6 Tests | Done 2026-12-07: state values, frame stepping, paused launch, golden images, scenarios and `rc3ds test`, the MCP test tools and the hardware suite | yes |
| 7 Release | Done 2026-12-08: pairing, sealed sessions, self-update, an hour of soak, skills, the plugin and its marketplace, v0.1.0 | yes |
| 8 Optimization | Done 2026-12-08: the bench, a faster agent loop and file reads, 384 KiB less of the game's heap, faster input waits, clearer errors and tighter skills, v0.2.0 | yes |
| 9 Branding | Done 2026-12-11: the agent's icon, banner and banner sound, its top screen and bottom log, screenshots of the agent, the last replies before a title exits, v0.3.0 | yes |
| 10 Changing a running game | Done 2026-12-23: reload, starting over, any variable by name, recording and going back, the profiler, who changed a variable, GDB forwards and backwards, films, the studio, one connection for many programs, v0.4.0 | yes |
| 11 A shared console | Done 2026-12-23: reservations, files while a game runs, late frames at any pace, large replies in the time that the game leaves over, v0.5.0 | yes |
| Later | Azahar backend, 3GX probe for titles without source, `.3dsx` path | |

## Risks and spikes

Measured on 2026-12-06 with the throwaway app on the `spike/hardware-risks` branch. Numbers are in [research.md](research.md#hardware-measurements).

| # | Risk | Outcome |
|---|---|---|
| 1 | Self-update of a running CIA has no settled recipe | Settled: overwrite install onto the running title, then chainload to self. 50 of 50 consecutive cycles passed |
| 2 | Chainload and return with a deliver argument | Works: 175 of 175 chainloads came back, 3.0 to 3.8 s each |
| 3 | `threadOnException` delivery on a retail unit | Works for data abort, prefetch abort and undefined instruction. The handler can `longjmp` back into the main loop and the process keeps running |
| 4 | Wi-Fi throughput is unknown | 550 to 600 KiB/s to the console, 620 to 790 KiB/s from it; chunks of 16 KiB or more |
| 5 | Reading the finished frame from a citro3d game | Works: 0 of 96,000 pixels differ from the test pattern, through `gfxGetFramebuffer` and through `GSPGPU_ImportDisplayCaptureInfo` |

Open after the spikes:

- Install time for the same CIA varied between 4.5 and 7.2 s across runs. Cause unknown. Host timeouts must allow for it.
- Nothing was measured on a New 3DS.

## What still needs a person

- Switching the console on and opening the agent once per boot.
- Enabling the Rosalina debugger, when the GDB backend is wanted.
- Pressing a button after a crash in a title built without the probe.

## Engineering conventions

- Git flow: `main` holds releases, `develop` integrates, work happens on `feature/<area>-<topic>`.
- Conventional Commits, one concern per commit, every commit builds and passes tests.
- Pull requests stay small: one behaviour, a body of a few lines stating what changed and how it was verified.
- Code explains itself through names and structure. Comments are for constraints the code cannot show, such as a hardware quirk.
- Dependencies point inwards: application services know interfaces, adapters implement them.

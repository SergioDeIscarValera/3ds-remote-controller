# Architecture

Status: scope and license confirmed on 2026-12-06. Nothing here is implemented. The facts behind each choice are in [research.md](research.md).

## Goal

An AI agent, or a person at a terminal, builds a 3DS homebrew game and then deploys, runs, observes, tests and debugs it on a real console over Wi-Fi. After the console is switched on and the agent app is opened, nobody touches it.

## Scope

In scope for v1:

- Games built from source with devkitARM and libctru, packaged as `.cia`.
- A console running Luma3DS, on the same LAN as the host.

Out of scope for v1:

- Titles that cannot be rebuilt (commercial games). They need code injected by a 3GX plugin or a replaced system module.
- Video streaming. Screenshots are on demand.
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
| `agent` | C17 | Resident CIA. Installs and deletes titles through `am:net`, launches them by chainload, moves files, reports device state, updates itself. |
| `probe` | C17 | Static library linked into the game in development builds. Serves logs, screenshots, injected input, metrics, named state values and crash reports, and returns to the agent on exit. |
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

## Protocol

- One TCP connection per client. Little-endian. Fixed header: magic, protocol version, message type, flags, request id, payload length.
- First exchange is `hello`: protocol version, role (`agent` or `probe`), feature bits, title id. The host refuses a major version it does not know.
- Requests carry an id; responses echo it. Unsolicited events (log lines, crash, exit) use id 0.
- Large payloads (CIA, framebuffers, files) are streamed in chunks with a final status, so neither side buffers a whole file.
- Message layouts live in one schema file. The C header and the Python module are generated from it, and both test suites read the same golden vectors.
- Discovery by UDP broadcast, with a fixed address as fallback.
- Pairing: the console shows a code on first contact; later connections prove knowledge of the shared secret by HMAC challenge. Without it, anyone on the LAN could install software on the console.

## Launch and return

1. Host asks the agent to launch a title. The agent stores the host address and its own title id in the 0x300-byte deliver argument, sets the chainloader and exits.
2. The game starts. The probe reads the deliver argument and connects back to the host.
3. On exit, on host request or after a crash report, the probe chainloads to the agent.

## Tool surface for agents

Few task-level tools, each returning a short structured result:

| Tool | Does |
|---|---|
| `device_status` | Reachability, model, firmware, battery, Wi-Fi, free space, what is running |
| `build` | Runs the project build, returns artifacts or compiler diagnostics |
| `deploy` | Installs a CIA and optionally launches it |
| `launch`, `stop` | Start a title, return to the agent |
| `screenshot` | Both screens as a downscaled image plus the path of the full-size file |
| `input` | A timed sequence of buttons, circle pad and touch, optionally followed by a screenshot |
| `logs` | Buffered output since a cursor |
| `metrics` | Frame time distribution, CPU and GPU time, memory, over a window |
| `state` | Named values the game registered |
| `run_test` | A scenario file: inputs, waits, assertions, golden screenshots |
| `crash_report` | Last crash, symbolicated against the ELF |
| `files` | List, push and pull on the SD card |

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

Provisional. Phase 1 measures Wi-Fi throughput and replaces these with numbers.

| Metric | Budget |
|---|---|
| Probe cost per frame when idle | under 1% of a 16.7 ms frame, no allocation |
| Probe memory, excluding the socket buffer | under 256 KiB |
| Screenshot, request to image on the host | under 500 ms |
| Deploy of a 1 MiB CIA, build output to title running | under 10 s |

## Roadmap

Each phase is a series of small pull requests into `develop`.

| Phase | Outcome | Needs the console |
|---|---|---|
| 0 Foundations | Repository, license, CI skeleton, conventions, these documents | no |
| 1 Spikes | The five risks below measured on hardware; decisions updated with numbers | yes |
| 2 Protocol | `core`, schema and code generation, simulator, Python client, golden vectors, fuzzing | no |
| 3 Agent | CIA with device info, install, launch, delete, files; CLI `deploy` and `run`; QR first install; first MCP tools | yes |
| 4 Probe | Logs, screenshot, input, return to agent, crash capture and symbolication | yes |
| 5 Metrics | Frame, CPU, GPU and memory telemetry; budget assertions | yes |
| 6 Tests | Scenario runner, golden images, frame stepping, state values, hardware suite | yes |
| 7 Release | Pairing, self-update, soak results, skills, plugin and marketplace, v0.1.0 | yes |
| Later | Azahar backend, GDB bridge, 3GX probe for titles without source, `.3dsx` path | |

## Risks and spikes

| # | Risk | Spike |
|---|---|---|
| 1 | Self-update of a running CIA has no settled recipe | Try overwrite install and delete-then-install on the console; keep the one that survives 50 cycles |
| 2 | Chainload and return with a deliver argument | Agent to game to agent, 100 round trips |
| 3 | `threadOnException` delivery on a retail unit | Force data abort, prefetch abort and undefined instruction; confirm report and return |
| 4 | Wi-Fi throughput is unknown | Measure upload and download at several chunk sizes on the target console |
| 5 | Reading the finished frame from a citro3d game | Compare a captured frame with a known test pattern, pixel by pixel |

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

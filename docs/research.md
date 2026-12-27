# Research

Snapshot: 2026-12-06. Facts the design depends on, with their source and how far each was checked.

- **source**: read in the upstream source code or official docs.
- **local**: confirmed in the toolchain installed on the development host (libctru 2.7.0 headers).
- **inferred**: follows from source that was read, not exercised.
- **unverified**: secondary source or memory.
- **measured**: exercised on a real console; see [Hardware measurements](#hardware-measurements).

## What already exists

| Finding | Status |
|---|---|
| No MCP server for the 3DS was found, for real hardware or for Citra-derived emulators. | unverified (absence of search results) |
| [FBI](https://github.com/Steveice10/FBI) 2.6.1 (2024-06-25) is frozen. Every remote install shows a Yes/No prompt on the console (`source/fbi/action/installurl.c`). | source |
| FBI QR payload is plain text: newline-separated URLs, file type detected by content magic. It needs `Content-Length`, follows 301/302/303 only, sends no Range requests. | source |
| FBI also listens on TCP 5000 for a 4-byte big-endian length plus URL list, and still prompts. | source |
| Homebrew Launcher netloader (TCP/UDP 17491) accepts one `.3dsx` after a human presses Y, then exits. | source ([3ds-hbmenu](https://github.com/devkitPro/3ds-hbmenu) `source/ui/netloader.c`) |
| `3dslink -s` gives one-way stdout from console to host (`link3dsStdio`). | source, local |
| [ci-3dslink](https://github.com/adryzz/ci-3dslink): a resident netloader in Rust. Depth not assessed. | unverified |
| [AllPawsonDeck/3DSLink](https://github.com/AllPawsonDeck/3DSLink) (GPL-3.0): MJPEG capture from a background module. Its README says capture is untested on hardware. Its CI builds the portable core for the PC with fake framebuffers. | source (README, `service/source/capture.c`) |
| NTR-HR streams 40-90 fps on New 3DS, 3-7 fps on Old 3DS, about 18 Mbit/s UDP ceiling. GPL-2.0. | source (README) |
| No published throughput numbers for the 3DS socket service. | unverified |

GPL projects above are references for behaviour only. No code is taken from them.

## Luma3DS and Rosalina

Read at [LumaTeam/Luma3DS](https://github.com/LumaTeam/Luma3DS) master `78d2a27`, release v13.5 (2026-11-02).

| Finding | Status |
|---|---|
| GDB stub on TCP 4000-4002 (attach) and 4003 (next launched application). Enabled only from the Rosalina menu, never persisted across reboot. | source (`sysmodules/rosalina/source/gdb/server.c`, `menus/debugger.c`) |
| Extended-remote `vRun;<titleId>;<mediaType>;<flags>` launches an installed title under the debugger. | source (`gdb/debug.c`) |
| Software breakpoints, two watchpoints, threads, `vFile` host I/O. No hardware breakpoints, no memory map. | source |
| InputRedirection on UDP 4950, 12 or 20 byte datagrams, enabled only from the Rosalina menu. Once enabled it can navigate that menu. | source (`input_redirection.c`) |
| With the debugger or InputRedirection enabled, sleep is blocked. Losing Wi-Fi can freeze the console. | source (release notes), unverified (freeze) |
| Rosalina screenshots: BMP under `/luma/screenshots`, menu only, no IPC. | source (`menus.c`) |
| Unhandled ARM11 crash: the console reboots, shows the exception screen and waits for a button. The dump is written only if A is pressed. | source (`arm9/source/exceptions.c`) |
| A thread that registers `threadOnException` gets the exception delivered to its own handler instead. Luma forces this on for retail units. | source (`k11_extension/source/fatalExceptionHandlersMain.c`, `arm9/source/patches.c`), measured |
| Luma replaces existing system modules only. It cannot start a new background module. | source (`arm9/source/firm.c`, `sysmodules/loader/source/loader.c`) |
| `hb:ldr` `SetTarget`/`SetArgv` select the `.3dsx` loaded the next time the takeover title starts. | source (`sysmodules/loader/source/hbldr.c`) |
| A CIA app can use `hb:ldr` and chainload to the takeover title to run a `.3dsx`. | inferred |
| 3GX plugins load into CIA homebrew only if the plugin header sets `allowHomebrewLoad`. They never load into `.3dsx` apps. | source (`plugin/file_loader.c`) |
| `config.ini` has no key for the GDB stub, InputRedirection or screenshots. `autoboot_mode = "3ds"` boots `/boot.3dsx` only. | source (`arm9/data/config_template.ini`) |

## libctru building blocks

| Need | API | Status |
|---|---|---|
| Install a CIA without a prompt | `AM_StartCiaInstall`, `FSFILE_Write`, `AM_FinishCiaInstall`, `AM_CancelCIAInstall`, `AM_DeleteTitle` through `am:net` | source (FBI, Universal-Updater), measured |
| Overwrite an installed title | `AM_StartCiaInstallOverwrite` | measured; not implemented in Azahar |
| Self-update | Three different recipes in FBI, Checkpoint and Universal-Updater. Checkpoint's overwrite install is the one that was measured | source, measured |
| Launch a title | `aptSetChainloader(titleId, mediaType)`, executed inside `aptExit()` | source (`libctru/source/services/apt.c`), measured |
| Pass data across the jump | `aptSetChainloaderArgs`, 0x300 bytes, read back with `APT_ReceiveDeliverArg` | measured |
| Return to the launcher | `aptSetChainloaderToCaller`, or chainload to a known title id | local |
| Crash handler | `threadOnException(handler, stack, data)` | measured |
| Read the displayed frame | `gfxGetFramebuffer`, `GSPGPU_ImportDisplayCaptureInfo`; screens are 240 px wide portrait buffers, BGR8 by default | measured |
| Frame timing | `svcGetSystemTick`, `osTickCounter*`, `C3D_GetProcessingTime`, `C3D_GetDrawingTime`, `C3D_GetCmdBufUsage` | local |
| GPU operation timing | `GSPGPU_SetPerfLogMode`, `GSPGPU_GetPerfLog` | source |
| Memory | `osGetMemRegionUsed/Free`, `linearSpaceFree`, `vramSpaceFree`, `mallinfo` | local |
| Wrap libctru from a game without changing its source | `-Wl,--wrap`: nothing inside libctru calls `aptMainLoop` or the `hid*` getters, so wrappers see every call the game makes | source (libctru master `0347d0d`) |
| Leave a game's loop on request | `aptMainLoop` returns `!aptShouldClose()`; `aptExit` then chainloads when a target is set and no close was ordered | source (`apt.c`) |
| Share the socket service | `socInit` returns -1 when `soc:` already exists; `socExit` tears it down with no reference count | source (`soc_init.c`) |
| Inject input | `hidScanInput` keeps held, down and up keys in statics of `hid.c` and merges `irrst` keys; `hidKeysDownRepeat` clears its value when read | source (`hid.c`) |
| Circle pad directions as keys | `hid.c` copies `KEY_CPAD_*` from shared memory, where the system sets them past a radius of 40, in sectors of 30 and 60 degrees around each axis; positions reach 156 | source (Azahar `hid.cpp`), not measured on hardware |
| Crash handler scope | `threadOnException` writes the handler into the calling thread's TLS; the handler must not return | source (`thread.h`) |
| Threads of an application | priority 0x18 to 0x3F, main thread usually 0x30; core 1 needs `APT_SetAppCpuTimeLimit` and allows one thread | source (`thread.h`, `svc.h`) |
| Device state | `APT_CheckNew3DS`, `CFGU_GetSystemModel`, `PTMU_GetBatteryLevel`, `MCUHWC_GetBatteryVoltage`, `osGetWifiStrength` | local |

Raw frame sizes: top 288,000 bytes, bottom 230,400 bytes in BGR8.

## Hardware measurements

Taken on 2026-12-06 with the throwaway app on the `spike/hardware-risks` branch.

Console: Old 3DS XL, system 11.17.0-50E, Luma3DS 13.4, on Wi-Fi behind a repeater, 67 to 90 ms ping from the host.

### Transfer over TCP

2 MiB per run.

| Chunk size | Host to console | Console to host |
|---|---|---|
| 1 KiB | 402 KiB/s | 498 KiB/s |
| 4 KiB | 538 KiB/s | 621 KiB/s |
| 16 KiB | 577 KiB/s | 706 KiB/s |
| 64 KiB | 608 KiB/s | 629 KiB/s |
| 128 KiB | 552 KiB/s | 786 KiB/s |

One run per cell, so differences above 16 KiB are within noise.

### The end of a reply

Measured on 2026-12-23 with a game that reads its own memory for the host, median of 12 replies of each size, same console and network. A reply that did not fit in one TCP segment took some 50 ms more than one that did: the console's stack holds the last, incomplete segment back until the host acknowledges the ones before it, and the host waits 40 ms before it acknowledges a segment on its own. `TCP_NODELAY` on the console's socket ends it:

| Reply | Before | With `TCP_NODELAY` |
|---|---|---|
| 1,000 bytes | 7 ms | 7 ms |
| 1,400 bytes | 56 ms | 10 ms |
| 1,500 bytes | 59 ms | 9 ms |
| 2,000 bytes | 58 ms | 15 ms |
| 24,000 bytes | 103 ms | 64 ms |
| 48,000 bytes | 170 ms | 115 ms |
| 65,000 bytes | 193 ms | 155 ms |

The socket buffers are 8 KiB by default. `SO_SNDBUF` is refused on an accepted socket. A listener asked for 64 KiB each way did not open: the service's memory, 128 KiB in the probe, did not hold it.

### Installing a CIA

Time on the console from the first byte to `AM_FinishCiaInstall` returning, with a 128 KiB write buffer.

| Case | Size | Total | Writing | Finishing |
|---|---|---|---|---|
| Overwrite of an installed title | 226 to 247 KiB | 4.5 to 7.2 s | 2.3 to 5.4 s | 1.7 to 2.7 s |
| Overwrite of an installed title | 2.24 MiB | 11.7 s | 8.7 s | 2.9 s |
| First install of a title | 226 KiB | 15.8 s | 13.8 s | 2.0 s |
| First install of a title | 2.24 MiB | 21.9 s | 19.4 s | 2.5 s |

- `AM_StartCiaInstall` on a title that already exists fails with `0xC8E083FC`.
- `AM_StartCiaInstallOverwrite` succeeds whether or not the title exists.
- Deleting the title first turns every install into a first install, about 10 s slower.
- Waiting after a relaunch before installing made no difference.
- No prompt appears on the console in any case.

### Self-update

The running title installed a new build of itself with `AM_StartCiaInstallOverwrite`, kept running, and reported the new build number after a chainload to itself. 50 of 50 consecutive cycles passed, each one an install onto the running title followed by a relaunch.

An earlier run stopped at cycle 16: the host script used a 5 s socket timeout and the slowest write phase took 5.4 s. The console was not affected and went on to serve 100 chainloads.

With the agent relaunching itself, on the Old 3DS XL: build 313 installed build 314, then 314 installed itself three more times, three through `rc3ds install` and one through the MCP tool `install_title`. Each install of 267,200 bytes took 5.9 to 6.7 s, and the new build answered discovery 2.8 to 2.9 s after the host saw the old one let go. The MCP call took 9.2 s in all and launched nothing, though asked to.

### Chainload and return

175 of 175 chainloads to self came back with the deliver argument intact, 3.0 to 3.8 s from the request to the relaunched process answering on TCP.

`APT_ReceiveDeliverArg` reported an argument as received on a cold boot, with sender `0xFFFFFFFFFFFFFFFF`. After a chainload the sender is the title that jumped.

### Crash handling

With `threadOnException` registered on the main thread, a write to address 0, a jump to an unmapped address and an undefined instruction each reached the handler with the exception type, fault address and full register set. The handler left with `longjmp` into the main loop and the process went on serving requests. `arm-none-eabi-addr2line` mapped each reported `pc` to the faulting source line.

The probe demo, build 180, crashed on request: SELECT wrote to address 0, Y failed an `assert`.

| Crash | Result |
|---|---|
| Write to address 0 | `rc3ds crash` 0.4 s after the input: data abort, fault address 0, status `0x805` (a write); `pc` mapped to the store, `main.c:15`, and `lr` to its caller in `main` |
| The same, with nobody reading | the agent answered again 34.1 s after the crash: the 30 s wait, then the usual return |
| Failed `assert` | the message with file, line and function; `pc` on the `bl` to `__assert_func`, which `addr2line` maps to `main.c:17` |
| `rc3ds stop` after a crash | the agent answered after 2.9 s |

The exception handler leaves with `exit`, so the game's `atexit` functions run, the probe's among them, and `aptExit` jumps to the agent. A crash inside a function that holds a lock the exit path needs, such as `malloc`'s, would stop that return; the console then needs a button press as before.

`rc3ds crash --elf` with the demo's ELF:
- **The write.** `pc` was located in `crash_on_request` at `main.c:15`, inlined into `main` at line 47. `lr` was located at the `hidKeysDown()` call on line 13.
- **The write's stack.** It held the address of `exit`, which crt0 leaves as `main`'s return. No instruction before that address is a call, so the scan listed no calls, which is correct.
- **The assert.** The scan found the return into `main.c:17` first. Below it were return addresses left by calls that had already returned: `snprintf` inside the wrapper, and `printf` in `report_input`. Without unwind tables a scan cannot tell those apart from live ones, so the command says that some may be left over.

### Soak

`python -m rc3ds.soak GAME --host HOST --minutes 60 --log soak.jsonl` repeats one cycle until the time is up, and writes each cycle as a JSON line:

1. Install the game's CIA over the last one.
2. Launch it and wait until its probe answers discovery.
3. Play A and wait until the game has read it.
4. Take a screenshot; it must have been taken between frames and its top screen must not be blank.
5. End the game. Odd cycles press SELECT, wait for the data abort report and stop the crashed game; even cycles stop it.
6. Wait until the agent answers discovery again.

A failed step ends the cycle, stops any game left running and waits for the agent, so the next cycle starts clean. The script ends with a Markdown summary.

On 2026-12-08, Old 3DS XL, agent build 314, the probe demo:

| Run | Demo | Result |
|---|---|---|
| 1, stopped by hand | before the exit fix | 23 of 23 cycles |
| 2 | before the exit fix | 34 cycles passed, then the console hung on the 18th crash: [Exit after a crash](#exit-after-a-crash) |
| 3, one hour | with the exit fix | 286 of 286 cycles in 60.1 min, 143 of them crashes |
| 4, half an hour | 0.2.0, agent build 360 | 138 of 138 cycles in 30.1 min, 69 of them crashes; longest install 7.44 s, longest input 0.62 s |
| 5, half an hour, over a VPN | agent build 389, with its screens | 108 of 109 cycles, 55 of them crashes: [Agent screens](#agent-screens) |

Run 3, step by step:

| Step | Median | p95 | Longest |
|---|---|---|---|
| Install, 250,816 bytes | 5.76 s | 7.85 s | 16.07 s |
| Launch until the probe answers | 3.07 s | 3.22 s | 5.07 s |
| Input | 0.13 s | 0.27 s | 2.30 s |
| Screenshot | 0.19 s | 0.35 s | 2.97 s |
| End | 0.07 s | 0.15 s | 0.59 s |
| Return until the agent answers | 2.98 s | 3.03 s | 3.14 s |

A cycle took 12.3 s at the median and 23.8 s at most. The slow steps came in bursts, cycles 1 to 24, 50 to 68 and 182 to 195, and hit installs, input and screenshots alike, which points to the Wi-Fi rather than to one step. Return, which waits on the console alone, never took more than 3.14 s.

### Bench

`python -m rc3ds.bench GAME --host HOST --runs 5 --out result.json` measures one build. Each run times the steps an agent repeats, then reads the game's memory and frame times. `--compare BEFORE AFTER` prints the change in the medians. The results kept in [`docs/bench`](bench) are the reference for each release.

On 2026-12-08, Old 3DS XL, agent build 333, the probe demo of 0.1.1, 5 runs ([`v0.1.1.json`](bench/v0.1.1.json)):

| Measure | Median | What |
|---|---|---|
| Import the command line | 146 ms | a new Python process imports `rc3ds.cli` |
| Import the MCP server | 609 ms | a new Python process imports `rc3ds.mcp_server`, 380 ms of it the MCP SDK |
| Discover | 114 ms | the console answers a query sent to its address |
| Connect | 102 ms | TCP connection, hello and session handshake with the agent |
| Request | 16.6 ms | hello over an open session |
| Device info | 133 ms | the same, asking the console's services |
| Push 1 MiB | 3.68 s | |
| Pull 1 MiB | 2.91 s | |
| Install | 6.31 s | the demo's CIA over the last one, 250,816 bytes |
| Launch | 3.02 s | until the game's probe answers |
| Probe connect | 68 ms | |
| Screenshot | 131 ms | both screens, decoded |
| Input | 78 ms | play A until the game has read it |
| Return | 2.96 s | from the stop request until the agent answers |
| Game heap | 1,391 KiB | the demo and its probe |
| Game frame | 16.71 ms | |
| Game CPU | 0.28 ms | main-thread time per frame |

0.2.0 against that baseline, the same day, agent build 360 from `develop` and the demo built with it, 10 runs ([`v0.2.0.json`](bench/v0.2.0.json)):

| Measure | 0.1.1 | 0.2.0 | Change |
|---|---|---|---|
| Discover | 114 ms | 81 ms | -28% |
| Connect | 102 ms | 41 ms | -60% |
| Request | 16.6 ms | 5.3 ms | -68% |
| Device info | 133 ms | 120 ms | -10% |
| Push 1 MiB | 3.68 s | 2.53 s | -31% |
| Pull 1 MiB | 2.91 s | 2.55 s | -12% |
| Install | 6.31 s | 6.52 s | +3% |
| Launch | 3.02 s | 3.01 s | 0% |
| Probe connect | 68 ms | 53 ms | -22% |
| Screenshot | 131 ms | 138 ms | +6% |
| Input | 78 ms | 46 ms | -41% |
| Return | 2.96 s | 2.96 s | 0% |
| Game heap | 1,391 KiB | 1,007 KiB | -384 KiB |
| Game frame, game CPU | 16.71 ms, 0.28 ms | 16.71 ms, 0.28 ms | 0% |

Where the time goes, from separate runs on the same day:

- **Requests.** The agent read the network once per frame, so a request waited up to 16.7 ms before it was read. A hello took exactly one frame.
- **Install.** The first 64 KiB chunk took 2 to 3 s and each later one about 120 ms; finishing took 2.4 s. AM reads the CIA's headers in the first chunk and commits the title at the end. Deleting the title first made it worse: the first chunk then took 13.5 s.
- **Launch and return.** The agent closed the connection 12 ms after the launch request. When the host reached the probe, the game had run 12 frames, 0.2 s. The other 2.8 s belong to the system closing one application and starting the next.
- **Files.** A 64 KiB chunk took 120 to 200 ms each way. One run showed 33 ms for a 16-byte read against 10 ms for a hello. Later runs of the same build showed both at 6.7 ms, so opening the file per chunk is not what costs. Socket buffers of 64 KiB on the client socket changed neither push nor pull beyond the Wi-Fi's own variation. Neither did 1, 2, 4 or 8 chunks in flight.

### Exit after a crash

The second soak run hung the console in its 35th cycle. The demo had crashed on SELECT, the host had read the report and sent `stop`, and the agent never answered again. Luma showed an ARM11 prefetch abort in kernel mode while the demo was the current process: CPSR `0x60000033`, `pc` `0x60000012`, `lr` `0xFFF25D58`. The last data fault on record was a write to `0x0800B874`, in the game's heap, which was no longer mapped.

libctru's `__libctru_exit` unmaps the linear heap and the heap, then calls `svcExitProcess`; the unmapping lets a homebrew loader reuse the memory. Every `threadCreate` stack lives in that heap. A diagnostic build printed where the threads' stacks were:

| Thread | Address in the demo |
|---|---|
| GSP's event thread, a local in a VBlank callback | `0x0800B86C` |
| The probe's socket buffer | `0x0800D000` to `0x0808D000` |
| The probe's network thread, a local in its loop | `0x0809520C` |

The fault was 8 bytes from the GSP event thread's frame. A game that leaves normally calls `gfxExit`, which stops that thread; a crashed game never does. When a VBlank woke the thread between the unmapping and the end of the process, it wrote to its stack, and the kernel died handling that fault: once in 30 crash exits over both runs, and never in 28 stops.

Widening the window to 200 ms did not make it happen every time, since GSP stops waking the thread once the game has handed the screens over. A thread that wrote to its heap stack every millisecond did:

| Build | Result |
|---|---|
| libctru's exit, with that thread | Hung at the first exit, a plain stop, with the same Luma screen: `pc` `0x60000012`, `lr` `0xFFF25D58` |
| The probe's exit, with that thread | 10 of 10 soak cycles, 5 crashes and 5 stops |

So the probe wraps `__libctru_exit`. When no homebrew loader started the game, it calls `svcExitProcess` at once, and the kernel ends every thread before it frees the memory. A game that leaves its own threads running, such as an audio thread, is covered too.

### Closing without the agent

Ending the process at once left something out. A game that does not jump to the agent, because the HOME Menu opened it or closes it, tells the system so in `aptExit`, with `APT_PrepareToCloseApplication`. libctru completes the close with `APT_CloseApplication`, which it keeps for the end of `__libctru_exit` in `__system_retAddr`. The probe's exit never called it, from 0.1.0 to 0.5.0. On 2026-12-24 a player closed a game with the probe by hand, and the console restarted. The soak and the hardware suite only end games with a stop or a crash, after a launch from the agent, and those jump.

What Azahar logs when START ends the hot reload example, started without the agent. A stop after an `abort()` logs the same:

| Build | Calls to APT |
|---|---|
| 0.5.0 | `PrepareToCloseApplication`, then the process ends |
| Now | `PrepareToCloseApplication`, `CloseApplication` |

The same day, on the Old 3DS XL, the player closed the same game by hand again, built with the fix as probe build 625. The console did not restart.

### A GPU that hangs

The console's GPU never finishes some command lists that emulators draw. libctru then waits in `gxCmdQueueWait` without end, no game that is started later can draw, and until now the way out was to hold the power button. A laboratory game, driven through `rc3ds poke`, hung the GPU of an Old 3DS XL on purpose with a vertex shader that never ends, and tried each step on its own:

| After the hang | An empty list ends | 30 frames are drawn |
| --- | --- | --- |
| Open GSP again | no | no |
| `GSPGPU_ResetGpuCore` and its registers, nothing else | no | no |
| Reset, registers, registered with GSP again | yes | only with the shaders sent again |
| All of it | yes | yes |

- **The reset alone hangs a healthy GPU.** It clears registers that libctru writes only for the first program after the console starts. The list that comes next never ends, unless `GPUREG_START_DRAW_FUNC0` is 1 again.
- **GSP keeps waiting** for the list that hung, and starts none of the fills, transfers and lists behind it. A program that registers its interrupt queue again is served again.
- **citro3d takes its shaders to be in the GPU**, also after `C3D_Fini` and `C3D_Init`, and does not send them. Its hook for the return from the HOME Menu makes it send everything.
- **Reading a P3D register while it hangs stops the console**, down to the network: only the power button is left. The probe reads none. The registers outside P3D can be read.

With this in the probe the game tells of the hang after 2 s, and goes on at 59.8 fps in the same process, with `rc3ds reload` as with `rc3ds run`. `rc3ds rewind` goes back 60 frames out of it, and a replay hangs in the same frame again. `rc3ds stop` is back at the agent in 2.8 s, and the next game draws at 59.8 fps. Left alone, the game leaves by itself, and the agent answered 36 s after the hang. A game started on a GPU that was already hung crashes in its first frame, after 2 s, and brings it back as well.

### Frame capture

A citro2d test pattern on the top screen, read back and compared pixel by pixel on the host.

| Screen | Format | Bytes | Request to image | Result |
|---|---|---|---|---|
| Top, citro2d | BGR8 | 288,000 | 420 to 436 ms | 0 of 96,000 pixels differ, with either API |
| Bottom, text console | RGB565 | 153,600 | 229 ms | readable |

### Screenshot compression

Ten frames, both screens each, captured from devkitPro's citro3d and citro2d examples linked with the probe: textured, lit and fogged models, a gradient, sprites, particles and text. Compressed on the console from the SD card, best of 3 runs; memory is what the codec takes from the game's heap.

| Codec | Ratio | Time per frame | Memory |
|---|---|---|---|
| LZ4 | 6.6 | 26 ms | 16 KiB |
| zstd level 1 | 8.2 | 55 ms | 565 KiB |
| zlib level 1 | 8.4 | 135 ms | about 256 KiB |
| Difference from the pixel before, then LZ4 | 8.4 | 54 ms | 16 KiB |
| Difference from the pixel before, then zstd level 1 | 11.6 | 81 ms | 565 KiB |

The benchmark's difference pass, one branch per byte, took 31 ms of those 54. The difference turns gradients into runs (a gradient frame: 204 KB with LZ4, 44 KB after the difference) and costs little on busy textures (sprites: 181 KB, 198 KB after). A pure Python LZ4 decoder takes 2.7 ms per frame on the host and undoing the difference 19.5 ms.

The probe uses the difference and LZ4: zstd's better ratio would take 565 KiB from the game. Both screens, request to image on the host, median of 8:

| Scene | Raw | Difference and LZ4 | Compressed size |
|---|---|---|---|
| Text console | 799 ms | 80 ms | 3,944 bytes |
| Textured cube in fog | 776 ms | 79 ms | 3,143 bytes |
| Gradient | 771 ms | 198 ms | 45,929 bytes |
| Normal-mapped cube | 829 ms | 309 ms | 126,496 bytes |
| 300 sprites | 941 ms | 483 ms | 190,314 bytes |

Capturing and encoding take 44 to 108 ms of those; the rest is Wi-Fi.

### Input

The probe demo, build 172, printed every key it saw pressed or released, with the frame and the touch and circle pad positions.

| Played | Seen by the game |
|---|---|
| `a:3 wait a+b:2` | A pressed at frame 15, released at 18; A and B pressed at 19, released at 21 |
| `touch=160,120:2` | `KEY_TOUCH` at 160,120 for 2 frames, then the real position again |
| `circle=0,156:5` | `KEY_CPAD_UP` and 0,156 for 5 frames |
| `circle=30,-30` | `KEY_CPAD_RIGHT` and `KEY_CPAD_DOWN` |
| `wait:60` | played in 1.01 s |
| `start` | the demo left its loop; the agent answered 3.8 s after the command |

When no step moved the circle pad, the game read its real resting position, -5,-8.

### Metrics

The `spike/metrics` branch measured each frame from the wrapped `aptMainLoop`. CPU time was the frame minus the time in `gspWaitForEvent`, `gspWaitForAnyEvent`, `gxCmdQueueWait` and `aptMainLoop` itself. GPU time was the change in the P3D entry of `GSPGPU_GetPerfLog`. Each figure is the median of 120 frames.

| Scene | Frame | CPU | GPU | citro3d's own CPU and GPU |
|---|---|---|---|---|
| Probe demo | 16,713 µs | 274 µs | 0 | |
| Probe demo with a 5 ms busy loop each frame | 16,713 µs | 5,288 µs | 0 | |
| `gpusprites`, 384 sprites | 16,712 µs | 1,987 µs | 6,435 µs | 1,323 µs, 7,184 µs |
| `gpusprites`, 768 sprites | 16,708 µs | 3,728 µs | 12,839 µs | 2,641 µs, 13,938 µs |
| `gpusprites`, 768 sprites, with its 4 console lines per frame | 17,523 µs; 72 of 120 frames over 17.5 ms | 6,685 µs | 13,439 µs | 2,662 µs, 14,125 µs |

- **CPU.** The busy loop added 5,014 µs to CPU time, for 5,000 µs spent. citro3d counts only the time between `C3D_FrameBegin` and `C3D_FrameEnd`; the gap to the probe's figure grew with the sprite count, the sprite movement the example does outside that span. The bottom-screen console text cost about 3 ms of CPU per frame, enough to push 768 sprites past the frame.
- **GPU.** The perf log reads 5 to 11 % below citro3d's drawing time.
- **Probe cost.** The probe's wrappers cost 50 µs a frame in `gpusprites` and 89 µs in the demo. Of that, the perf log query took 37 and 78 µs.
- **Memory.** `mallinfo` reported 577 KiB of heap in use in the demo and 581 KiB in `gpusprites`. `linearSpaceFree` was 31.9 MB and 30.6 MB. `vramSpaceFree` was 0 in the demo, which allocates no VRAM, and 5.7 MB in `gpusprites`. `osGetMemRegionUsed(MEMREGION_APPLICATION)` read 64 MiB in both.

`rc3ds metrics` against the probe's own timing, build 200, each figure from the frames of 3 or 4 s:

| Scene | Frame p50 / p99 / max | CPU p50 / p99 | Late frames |
|---|---|---|---|
| Probe demo | 16.71 / 16.73 / 16.74 ms | 0.23 / 0.48 ms | 0 of 249 |
| Probe demo, X: 5 ms of busy work per frame | 16.71 / 16.74 / 16.74 ms | 5.22 / 5.45 ms | 0 of 189 |
| `gpusprites`, 384 sprites, with its console lines | 16.71 / 16.91 / 17.20 ms | 4.41 / 4.85 ms | 0 of 189 |
| `gpusprites`, 768 sprites, with its console lines | 17.19 / 22.91 / 23.08 ms | 6.18 / 6.66 ms | 12 of 181 |

At 768 sprites the longest frames came every 19 frames: #865, #884, #903 and #922.

GPU time and memory, build 210, frames of 2 s:

| Scene | GPU p50 / p99 | Heap in use of its size | Linear free of its size | VRAM free |
|---|---|---|---|---|
| Probe demo | 0 / 0 ms | 564 KiB of 31.3 MiB | 30.5 of 32.0 MiB | 0: none allocated |
| `gpusprites`, 384 sprites | 7.02 / 7.58 ms | 568 KiB of 31.2 MiB | 29.2 of 32.0 MiB | 5.5 MiB |
| `gpusprites`, 768 sprites | 13.62 / 14.83 ms | 568 KiB of 31.2 MiB | 29.2 of 32.0 MiB | 5.5 MiB |

The demo's idle CPU median was 0.28 ms with the performance log read on the main thread each frame, against 0.23 ms in build 200 without it.

`rc3ds metrics --seconds 2` with four budgets, `frame.p95<=16.8ms`, `late==0`, `gpu.p95<10ms` and `heap_used<1MiB`, on `gpusprites`:

| Sprites | Failed | Exit status |
|---|---|---|
| 384 | `frame.p95` at 16.80 ms, just over the limit: 1 of 4 | 1 |
| 768 | `frame.p95` at 22.73 ms, 40 late frames, `gpu.p95` at 14.23 ms: 3 of 4 | 1 |

At two decimals the first failure read as 16.80 ms against a limit of 16.8. Budget lines now show times to the microsecond.

### Late frames

On 2026-12-23, in Azahar. The example game with work of a given time in each frame, which counts the refreshes it misses with `C3D_FrameCounter`. 3.5 s of each. The rule before took a frame for late when it lasted over 17.55 ms:

| Game | Frames | Late, rule before | Late now | Refreshes missed, by the game |
|---|---|---|---|---|
| 60 fps, work that varies by 5 ms | 215 | 0 | 0 | 0 |
| 60 fps, one frame of 60 takes 20 ms | 211 | 4 | 4 | 4 |
| 60 fps, 18 ms of work | 107 | 107 | 107 | 107 |
| 30 fps | 108 | 108 | 0 | 0 |
| 30 fps, 18 ms of work | 107 | 107 | 0 | 0 |
| 30 fps, one frame of 30 takes 40 ms | 105 | 105 | 3 | 3 |
| 45 fps | 165 | 55 | 0 | 0 |
| Two waits for the display in each frame | 108 | 108 | 0 | 0 |

The same day on the Old 3DS XL, 4 s of each:

| Game | Frames | Late, rule before | Late now | Refreshes missed, by the game |
|---|---|---|---|---|
| 60 fps, work that varies by 5 ms | 243 | 0 | 0 | 0 |
| 60 fps, 18 ms of work | 124 | 124 | 124 | 121 |
| 30 fps, 18 ms of work | 122 | 122 | 0 | 0 |
| 30 fps, one frame of 30 takes 40 ms | 118 | 118 | 4 | 4 |

The game's count is read a moment after the probe's, so they may differ by the frames in between.

### State values

The probe demo, build 226, watched four values through `rc3ds_game.h`: its frame counter, the times A was pressed, the busy-work switch and its scene name. `rc3ds state` read them from the copy taken at the start of each frame.

| Check | Result |
|---|---|
| After launch | frame 64: `frames = 64`, `a_presses = 0`, `busy = false`, `scene = "title"` |
| After `rc3ds input a wait:10 a x wait:5` | `a_presses = 2`, `busy = true`, `scene = "playing"` |
| 300 reads in a row over one connection | the frame counter equalled the copy's frame in all 300, and frames never went back; round trip 5.9 ms median, 23.1 ms p95, 34.2 ms max |
| A name the demo does not watch | refused with the names it does watch, exit status 1 |
| Frames meanwhile | 191 over 3.19 s, none late; CPU median 0.28 ms, as before the change |

### Frame stepping

The probe demo, build 233, paused, stepped and resumed through `rc3ds` and `Probe`, over Wi-Fi.

| Check | Result |
|---|---|
| `rc3ds pause`, `step`, `step 60`, `resume` | held at frame 75, then 76 and 136; `rc3ds state` read frame 136, and a screenshot came while held |
| Input `a wait a x` played while held, then four steps of one frame, three times | each run read A in the first step, A in the third and X in the fourth, the same way every time |
| 50 steps of one frame | 26.3 ms median, 43.1 ms p95, 57.7 ms max, request to hold |
| One step of 60 frames | 1.02 s |
| Held for 10 minutes, read every minute | still at frame 2139 after 601 s; a screenshot, then a step of 30 frames to 2169 |
| HOME pressed while held, then back to the game | the probe answered throughout and the game stayed at frame 11945; it then stepped 5 frames, took a screenshot and ran on |
| Frames after these runs | 0 late; frames that held were left out of the summaries, 70 after the one-frame steps |

A step of several frames holds only in its first and last frames; the frames between run at the game's own pace and count as timed frames.

### Launch paused

Agent and probe demo, build 243. The launch argument gained a flags byte after the return title id.

| Check | Result |
|---|---|
| `rc3ds launch 000400000F3D5B00 --paused --wait` | the probe answered 2.8 s later, held at frame 0 with `frames = 0` and the scene still `"title"` |
| The same launch, input `a wait:2 touch=100,50 circle=0,100:3 x` queued, then `rc3ds step 70`, twice | both runs held at frame 70 with the same state, and the two screenshots were byte for byte the same; the demo logged the input on frames 0, 1, 3, 4, 7 and 8 |

The agent that installed its own update kept running its old build until it was launched again. Build 147 could not read the new `title_launch`, so it was relaunched with the request in its old form.

### Golden images

The probe demo, build 243, launched paused with `a:3` queued and stepped 70 frames, then checked with `rc3ds screenshot --expect` over Wi-Fi.

| Check | Result |
|---|---|
| `--update` with no golden | recorded both screens, 400x480 |
| The same launch again, stepped 70 frames | 0 of 192,000 pixels differ |
| One more frame, 71 | 0 differ: the demo draws nothing new until the next second |
| Frame 130 | exit 1 in 0.34 s: 140 pixels differ, the largest channel difference 198; the difference image marks only the new line, `second 2`, in red |
| Frame 130, `--ignore 0,80,400,8` around that line | 0 of 188,800 pixels differ |
| Frame 130, `--max-different 0.5%` | matches, 140 of 960 allowed; the files the mismatch left were removed |
| `--screen top` against the golden of both screens | refused: the golden image is 400x480, the screenshot 400x240 |

On the host, comparing two full screenshots in which every pixel differs takes 0.15 s, the difference image 0.20 s, and reading a 400x480 PNG filtered with Paeth on every row 0.12 s.

### Scenarios

Three scenarios of the probe demo, build 243, run twice in a row with `rc3ds test` over Wi-Fi.

| Scenario | Result, both runs |
|---|---|
| Launch paused, check frame 0, `a:3`, step 70, check the state and a golden image of both screens, wait for the log line `second 2`, until `frames >= 150`, resume, then 2 s of metrics with `frame.p95<=17ms` and `late==0` | passed in 12.9 and 13.3 s; the log and until steps stepped the held game one frame at a time |
| Launch paused, `a:3`, step 10, expect `a_presses == 2` | failed at step 4 with `a_presses is 1` at frame 10, a screenshot and the demo's output |
| Launch, SELECT, until `frames > 100000` with a timeout of 3 s | failed at once with the data abort at address 0 |

Each run began with the demo crashed by the run before; the first launch stopped it. A launch that met the console between the crashed demo and the agent first found nothing listening, so a launch now waits for the agent through discovery when no one answers.

### The game through MCP

The `rc3ds-mcp` tools drove the probe demo, build 180, from one client session.

| Tool | Result |
|---|---|
| `launch_title`, `wait_for_game` | the probe answered 3.1 s after the launch; 3.30 s for the call |
| `read_game_log` | the demo's output from cursor 0, 66 bytes, in 0.03 s |
| `take_screenshot`, `save_to` | both screens, 400x480, as an image and a file, in 0.17 s |
| `play_input` of `a:3 wait touch=160,120:2`, `screenshot` | 3 steps, 6 frames, played in 0.12 s, then both screens; 0.23 s for the call |
| `crash_report` after SELECT | data abort at address 0, with registers and stack, in 0.02 s |
| `stop_game` after the crash | the agent answered 2.8 s later |
| `game_metrics`, 2 s of `gpusprites`, budgets `frame.p95<=16.8ms`, `late==0`, `gpu.p95<10ms` | 384 sprites: 120 frames, every budget held; 768 sprites: 122 frames, 36 late, p95 22.40 ms, GPU p95 14.19 ms, every budget failed; 2.06 and 2.22 s for the calls |

### Hardware suite

`uv run pytest -m hardware` on the console with the probe demo, rebuilt with the deadzone below and still reporting build 243: 3 passed in 40.4 s. The demo's three scenarios, its golden images included, took 27.9 s, and a crash reported and the return to the agent 6.0 s. The same scenarios passed three times in a row through `rc3ds test`, in 28.0 to 30.3 s.

The first golden images showed `circle -5,-8` on every line the demo printed: this console's circle pad reads a few units off centre at rest, and another console reads other figures. The demo now reads the pad through a deadzone of 15, so it prints `circle 0,0` at rest and `0,100` for the input played, the same on every console.

### Tests through MCP

The `rc3ds-mcp` tools drove the probe demo, build 243, from one client session.

| Tool | Result |
|---|---|
| `launch_title` paused, `wait_for_game` | held at its first frame; the probe answered 2.8 s later |
| `game_state` | frame 0: `frames` 0, `a_presses` 0, `busy` false, `scene` "title", in 0.04 s |
| `play_input` of `a:3`, then `step_frames` of 70 | the input was queued, then the game held at frame 70 after 1.19 s |
| `game_state` of `scene`, `a_presses` and `frames` | frame 70: "playing", 1 and 70, in 0.02 s |
| `step_frames` resume, then pause | ran from frame 70, then held at frame 72 |
| `game_state` of `level` | refused, naming the four values the demo watches |
| `run_test` of two scenarios | 1 passed in 13.3 s and 1 failed, with the step, the reason and a screenshot; 19.4 s for the call |

### The agent

Builds 84 and 85 of `rc3ds-agent`, driven with the `rc3ds` command line from the host.

| Operation | Result |
|---|---|
| First install of the agent, 225 KiB, through the spike | 19.0 s (write 16.6 s, finish 2.4 s) |
| `rc3ds install --launch` of the agent onto itself, 3 runs | install 5.3 to 6.4 s; agent answering again 9.3 to 10.3 s after the command started |
| `rc3ds info` | model, system version, Luma version, battery, Wi-Fi and SD space all match the console |
| `rc3ds delete` of a title that is not installed | refused with `0xD8A083FA`; the agent keeps serving |

IANA assigns TCP 17500, the first default port, to Dropbox LAN sync (`db-lsp`). A PC on the test network listened on it and reset every connection. The default moved to 33300, which IANA leaves unassigned.

For a while the console answered neither ping nor TCP ("no route to host"). It came back on the same address without any action on the host. The address comes from DHCP, so it can change between sessions.

### Agent screens

On 2026-12-11, Old 3DS XL, agent build 389, the first with its own screens. The console was away from the host's network and reached through ZeroTier, with a round trip of 37 to 227 ms instead of a few milliseconds, so network timings here are not comparable with the [bench](#bench).

The agent timed its own drawing with `svcGetSystemTick`, over three installs of the probe demo, a screenshot after each and the time in between:

| What | Count | Mean | Longest |
|---|---|---|---|
| A frame with nothing to redraw | 6,458 | 5.2 µs | 10.4 µs |
| A redraw of the panel or the log | 28 | 2.5 ms | 4.9 ms |
| The first draw of both screens | 1 | 8.6 ms | 8.6 ms |

An idle frame spends 0.03% of its 16.7 ms on the screens. The 28 redraws of three installs, which took 7.7 to 8.8 s each, add up to about 70 ms.

The agent's screenshots of its own screens took 0.13 to 0.16 s each on the local network, with build 373, and 0.43 to 0.49 s over the VPN.

A soak of half an hour over the VPN passed 108 of 109 cycles, 55 of them crashes:

| Step | Median | p95 | Longest |
|---|---|---|---|
| Install, 259,008 bytes | 8.18 s | 10.03 s | 13.20 s |
| Launch until the probe answers | 3.32 s | 3.77 s | 9.12 s |
| Input | 0.38 s | 1.26 s | 5.22 s |
| Screenshot | 0.49 s | 1.09 s | 1.62 s |
| End | 0.27 s | 0.49 s | 1.92 s |
| Return until the agent answers | 3.13 s | 3.31 s | 4.18 s |

The one failure was cycle 4: its install took 16.2 s, twice the median, and the launch after it got no reply within 10 s. The link stalled there; the agent kept serving and the 105 cycles after it passed. Return, which waits on the console alone, stayed within 0.2 s of the local network's.

### Discovery

Builds 93 (queries) and 95 (announcements) on UDP 33300, host on the same Wi-Fi network, the console behind a repeater.

| Path | Result |
|---|---|
| Unicast query to the console | 20 of 20 answered, 7 to 57 ms |
| Broadcast query, to 255.255.255.255 and to 192.168.1.255 | 2 of 40 answered |
| Announcement broadcast by the console every 2 s | 14 of 14 received over 30 s, the first 3 s after launch |
| `rc3ds info` with no address | console found and answered in 1.2 s end to end |

Broadcasts from another PC on the network did reach the host, so the loss is on the console's receive side. That matches 802.11 power saving, where a station may sleep through the beacons that carry buffered broadcasts while unicast frames wait for it. The console's MAC seen by the host is locally administered (`ae:…`), which suggests the repeater translates addresses.

### Files

Builds 123 and 124, driven from the host on the same Wi-Fi network.

| Operation | Result |
|---|---|
| Write 1 MiB, then read it back | 297 KiB/s write, 390 KiB/s read, identical |
| `rc3ds push`, then `rc3ds pull`, 2 MiB | 373 KiB/s up, 438 KiB/s down, identical |
| List 300 entries with 200-byte names | 24.4 s through stdio, 0.84 s through `FSDIR_Read` |
| List the SD card root, 20 entries | 0.05 s |
| Read a missing file; list a missing directory | `0x2` (`ENOENT` from stdio); `0xC8804478` (FS service) |

- `readdir` in devkitARM gives no size, and `stat` costs about 80 ms per entry on the console. The agent therefore lists directories with `FSUSER_OpenDirectory` and `FSDIR_Read`, which return name, attributes and size in batches.
- `rename` on the console does not replace an existing file. A write goes to `<path>.rc3ds-part`, and committing it removes the old file first.
- File transfers reach about half to two thirds of the raw TCP rates measured above. Whether the SD card or the agent loop takes the rest is not measured yet.

On 2026-12-23 the probe served them too, from the example game with a loop that takes a given time in each frame. A file of 384 KB, 5 times each way, by the size of its parts:

| CPU time of the game | Parts of | Pull | Push | Late frames |
|---|---|---|---|---|
| 0.9 ms | 16 KB | 342 KB/s | 363 KB/s | 0 of 684 |
| 0.9 ms | 32 KB, and 64 KB up | 397 KB/s | 372 KB/s | 0 of 638 |
| 14.7 ms | 16 KB | 195 KB/s | 217 KB/s | 0 of 1,194 |
| 14.7 ms | 32 KB, and 64 KB up | 235 KB/s | 248 KB/s | 0 of 1,022 |

- Sealed at once and one part of 16 KB in each refresh of the screen, 46% of the frames were late while a file came at 14.7 ms, and 58% while one went; with parts of 8 KB, 9 to 31%. Sealed [in spare time](#large-replies), none is, whatever the size, so the parts are as large as the buffers.
- The game opens and closes nothing for a transfer to go on: each part opens the file anew, and the game may write it in between.
- A path of 266 characters stopped the console: a kernel panic in the process `fs`, where Luma3DS showed 0x216, the bytes of that path with its end, in R5, and 0x200 in R2. It was a write to a path of 255, the longest that the agent took, which goes to one with `.rc3ds-part` after it until it is whole. In Azahar it works. A path has now 253 characters at most, with that ending.
- A file that the game holds open for writing can be read. It is not replaced nor deleted: the console refuses.

### First install

Build 135 of the agent, served by `rc3ds bootstrap` from the host and installed by FBI's Remote Install, Scan QR Code, over build 124.

| Step | Result |
|---|---|
| QR code from `--qr`, shown on another screen | scanned by the console's camera |
| Download | one GET from 192.168.1.64, served whole |
| Install | FBI replaced the installed agent without asking |
| Agent opened from the HOME Menu | answered `rc3ds info` with build 135 |

### Sealing cost

Monocypher 4.0.2, built with the probe's flags (`-O2`, ARM11 at 268 MHz), in a throwaway title on the Old 3DS XL. The input was a fixed pattern. Each figure is the mean of 10 to 2,000 runs. The title ran twice, the second time with the 190 KiB rows added; the figures both runs measured agree to within 4%.

| Operation | Size | Time | Throughput |
|---|---|---|---|
| `PS_GenerateRandomBytes` | 32 bytes | 2.1 to 2.4 ms | |
| X25519 public key | | 8.1 ms | |
| X25519 shared secret | | 8.1 ms | |
| ChaCha20-Poly1305 | 64 bytes | 0.03 ms | 2.6 MB/s |
| ChaCha20-Poly1305 | 16 KiB | 2.6 ms | 6.4 MB/s |
| ChaCha20-Poly1305 | 190 KiB | 32 ms | 6.1 MB/s |
| ChaCha20-Poly1305 | 518,400 bytes, both screens raw | 85 ms | 6.1 MB/s |
| Poly1305 alone | 190 KiB | 13 ms | 15 MB/s |
| ChaCha20 alone | 190 KiB | 19 ms | 10 MB/s |
| Keyed BLAKE2b | 16 KiB | 5.4 ms | 3.0 MB/s |
| Keyed BLAKE2b | 518,400 bytes | 173 ms | 3.0 MB/s |

Screenshots travel compressed: 3 to 190 KB in the scenes measured under [Screenshot compression](#screenshot-compression), 80 to 483 ms from request to image. Sealing them adds under 1 ms to 32 ms, at most 7% of the round trip. A tag alone would save 19 ms on the largest and leave game output, files and CIAs readable on the network, so every frame is sealed. BLAKE2b is half as fast as the seal and stays on small inputs: key derivation and the proof after `hello`. Pairing costs two X25519 operations on the console, 16 ms.

With sessions in place, agent build 304, on the same console and network the same evening:

| Measure | Plain, build 291 | Sealed, build 304 |
|---|---|---|
| `rc3ds install` of the agent, 267,200 bytes | 7.1 s | 4.9 and 5.4 s |
| `pytest -m hardware`, 3 tests with the demo's scenarios | 40.4 s | 42.6 s |

The install varies more with the Wi-Fi than with sealing, which adds about 45 ms over 267 KB at 6 MB/s.

## Changing a running game

On 2026-12-23, on the Old 3DS XL with Luma3DS 13.4 and agent build 403. The game is [`examples/hot-reload`](../examples/hot-reload), built twice with another gravity, title and colours. `python -m rc3ds.bench` with `--edited`, 5 runs, 10 reloads ([`v0.4.0.json`](bench/v0.4.0.json)); the same runs gave the first three rows. The day before, the first version of each had taken what the last column tells:

| Measure | Median | Fastest | Slowest | The first version |
|---|---|---|---|---|
| Return to the agent | 2,925 ms | 2,820 ms | 2,986 ms | |
| Install, 299,968 bytes | 6,115 ms | 5,218 ms | 6,560 ms | |
| Launch | 2,950 ms | 2,884 ms | 3,019 ms | |
| Put an edited build into the running game | 71 ms | 53 ms | 149 ms | 187 ms |
| Run the game from its beginning in the same process | 97 ms | 84 ms | 113 ms | 213 ms |
| Start recording | 151 ms | 116 ms | 161 ms | 306 ms |
| Go 60 frames back | 104 ms | 93 ms | 119 ms | 195 ms |
| Both screens, from the request to the image | 76 ms | 64 ms | 81 ms | 155 ms |

So a change reaches the game in 0.07 s instead of 12.0 s, 169 times sooner, and the game keeps its state. Over a longer time, 225 reloads in a row had a median of 73 ms.

Half of the first version was the host at work, comparing and linking in Python. Now it reads each build once and works while the console answers. The rest was a radio that had gone to sleep, the [end of a reply](#the-end-of-a-reply) that waited, and memory, which is now compared and copied a line of the cache at a time.

| Check | Where | Result |
|---|---|---|
| Six recorded frames, near and far, reached by going back | Azahar | the game's memory and both screens the same as when they were recorded, byte for byte |
| Three recorded frames, reached by going back | console | the game's world and both screens the same as when they were recorded, byte for byte |
| Replay from the oldest frame to the last | Azahar | ends with the same memory and the same screens |
| `abort()` at frame 60, then 10 frames back, 9 ahead, and on | Azahar | alive again, then the same crash in the same frame |
| A crash, then 20 frames back, and on | console | alive again, then the same crash in the same frame |
| A crash, 20 frames back, then a reload with the fix, and on | console | the game goes past the frame that crashed |
| A crash, then a reload with the fix | console | the game goes on from the frame that crashed |
| A recorded game | console | CPU median 0.85 ms a frame without recording, 0.89 ms with it; one frame of about a hundred takes 50 ms, in which a moment is kept, 33 ms of work. No other frame is late |
| Loop over the frames that lead to that crash, then a reload with the fix | Azahar | the loop crashes and starts again each time; with the fix the game goes past frame 60 and plays on |
| `rc3ds rewind --to-change the_world.bounces` | Azahar | the frame that changed it, with the value before and after, in 0.45 to 0.53 s |
| A game that streams sound through ndsp, taken back and looped | Azahar | the buffers go on in turn |
| A screenshot of the running game | console | the game's heap holds as much after it as before |

### The compiler's flags

On 2026-12-23, on the Old 3DS XL. `probe.mk` compiles a game with flags that make its functions replaceable. One game holds the same C++ source compiled three ways: 300 soldiers in a `std::vector`, each looking for the nearest enemy among an eighth of the others, through short methods that the header defines. It times each in turn, on every frame, and checks that the three armies end the same:

| Flags | Time a frame, mean of 1,364 | Code | Calls left in it |
|---|---|---|---|
| `RC3DS_RELOAD := no` | 1.774 ms | 1,116 bytes | 9 |
| 0.4.0 and 0.5.0: `-flive-patching=inline-only-static` | 5.023 ms | 2,500 bytes | 79 |
| Now, in C++: `-flive-patching=inline-clone`, with cloning off | 1.772 ms | 1,140 bytes | 9 |

GCC takes a method that a class defines for one that other files may call, so with the first setting it merges none. The second merges what is short, and still assumes nothing about a function that a reload may replace. The price is that a short function of the file that `main` is in may become part of `main`, which a reload cannot replace while it runs. In C that happens to `static` functions only, which is why C keeps the first setting.

A whole game in C was built both ways too: its simulation of 300 soldiers takes 3.577 ms with the flags and 3.582 ms without, means of 30 frames.

### Watching a game

The example game with a loop added that takes a given time in each frame, 6 s of each, on 2026-12-23. The studio is open with one page, which asks for up to 30 pictures a second. A frame is late when it misses a refresh of the display. At first the game's thread compared the screens between two frames, and the probe's thread, which goes before it, packed and sent the picture. Now a thread that goes after all others [does all of it](architecture.md#probe).

| CPU time of the game | Late, not watched | Late, watched at first | Late, watched now | Pictures a second now |
|---|---|---|---|---|
| 0.9 ms | 0 | 0 | 0 of 368 | 15 to 24 |
| 6.9 ms | 0 | 35% | 0 of 361 | 12 to 22 |
| 10.9 ms | 0 | 50% | 0 of 361 | 12 to 15 |
| 13.9 ms | 0 | 56% | 0 of 362 | 9 to 11 |
| 15.8 ms | 0 | 52% | 14 of 360, 4% | 5 |

Another run had 1 late frame of the 1,441 with up to 13.9 ms, so in both together 1 in 2,900 was late. Two things made frames late before the last version of it: the system runs no thread at all while it writes a whole screen of 288,000 bytes back from the cache, so that goes 16 KB at a time; and a picture that was sealed and sent before the game went on came 1 to 2 ms late.

Five seconds of the example game, 300 frames, took 19.0 s to film, and 12.5 s once the console ran the next frame while the picture of the last was on its way.

### Bursts

On 2026-12-25, on the Old 3DS XL. A game at 30 fps lost, in most frames, the first thing that it drew after turning on the fog. It counted those frames itself, for 3.5 s at a time in the same place, five times under each condition. The figures say whether the host hides such a fault.

| Meanwhile, the host | Frames that lost it |
|---|---|
| Sends nothing | 464 of 516, 90 % |
| Only keeps the radio awake | 459 of 513, 89 % |
| Asks for state, some 110 times a second | 352 of 515, 68 % |
| Takes screenshots, one after another | 374 of 517, 72 % |
| Sends nothing, with the fault fixed | 0 of 314 |

So the radio changes nothing, and requests make the fault rarer but do not hide it. Neither does holding the game: stepped one frame at a time, it lost the same thing in 28 of 30. Bursts showed it missing in 48 of 52 pictures, and in none of 18 with the fix.

| Burst | Result |
|---|---|
| Hot reload example at 60 fps, 16 bursts of 16 | All 256 in a row |
| Time between its pictures | At most 17.0 ms, and 16.9 ms when left alone |
| Game at 30 fps | At most 33.9 ms, and 34.2 ms when left alone |
| Room in a game with 5.9 MiB left in its heap | 10 pictures of the top screen |

At first, 2 of 18 bursts at 60 fps had a gap of one picture. Something of the system had kept both the game and the copy waiting for a frame. A burst that loses one now starts over.

### Large replies

Sealing 16 KB takes 2.6 ms, and the thread that serves goes before the game's main one, so a large reply came out of the frame in course. On 2026-12-23, on the Old 3DS XL, with the example game and a loop that takes a given time in each frame. 3 s of each, over and over: the times of the last 1,024 frames five times a second, or 64 KB of memory, one reading after another.

| CPU time of the game | Asked for | Late, sealed at once | Late, sealed in spare time | Time of a reply, before and now |
|---|---|---|---|---|
| 12.8 ms | frame times | 9.0% | 0 of 189 | 43 and 103 ms |
| 12.8 ms | memory | 11.0% | 0 of 189 | 146 and 187 ms |
| 14.7 ms | frame times | 9.0% | 0 of 319 | 41 and 79 ms |
| 14.7 ms | memory | 12.9% | 0 of 183 | 126 and 217 ms |

Encoding the times of 1,024 frames took 2.6 ms more, field by field through a 64-bit value, and 1.7 ms since a scalar is copied as it lies in memory. Without that, the frame times were still late in 9.0% of the frames at 14.7 ms. The medians of the last column change more from run to run than between them, as the console's Wi-Fi does: its round trip went from 13 to 900 ms that evening.

A game that leaves nothing over, with frames of 3 s, gives 32 KB of memory in 166 to 217 ms, where an idle one takes 72 to 147: the seal goes ahead after 100 ms.

With pictures at leisure, a file of 200 KB each way, 64 KB of memory, frame times and listings all asked for at once, a game that works for 12.8 ms had 84 of its 8,376 frames late, 1%, and 179 of 2,914 with each reply sealed at once, 6%. While a picture is being made, the other replies are still sealed at once.

### Writing the game's code

The first way was to make a page of the game's code writable with `svcControlProcessMemory`, write to it, and take the permission back. It works in the emulator, which does not implement that call, and hung the console:

| Step | Result |
|---|---|
| Make a page of the game's heap and one of its variables executable | done |
| Change them, then write back the data cache and empty the instruction cache, with Luma3DS's `svc 0x92` and `0x94` | done, the game running on |
| Make the first page of the game's code writable, write 4 bytes to it as they were, and take the permission back | no answer. The port closed 30 s later, as after a crash, and the agent never came back |

Later the same evening an older build with that code, put into the game by a reload, was caught by Luma3DS's exception screen: a prefetch abort, `Permission - Page`, with `pc` in the function of the probe that was writing. The call had taken the permission to execute from the page that the probe itself was running in.

The way it works now: the probe writes through the mapping that Luma3DS keeps of the physical memory at `0x80000000`, uncached and writable for every process (`k11_extension/source/main.c`), which Luma3DS itself uses to change the code of a game; the code's permissions never change. And a reload never replaces the probe's own code, whatever the new build brings.

### A console full of events

A soak that reloaded, rewound and started the game over hung the console at its 475th change, in its 19th start over. The console still answered a ping and took connections until its queue was full, but nothing in the game answered them, not even discovery. The emulator had gone through 49 start overs without it.

libctru takes an event from the kernel each time it opens GSP, and `gspExit` does not close it. The kernel gives a program 32. The process had opened GSP as it started, and had started over once in a first test, 12 times in a second and 19 in this one: 33 events. The last call failed, nothing looks at its result, and libctru's thread for the GPU, of priority `0x1A`, then waits for a handle that is not there. The wait returns at once, for ever, and no other thread of the game runs again: neither the main one nor the probe's.

The probe now closes the event of the time before as GSP opens again. The same soak then ran for ten minutes, until it was told to stop, over Wi-Fi:

| Step | Times | Median | Slowest |
|---|---|---|---|
| Reload one of two builds in turn | 1,234 | 178 ms | 698 ms |
| Go up to 300 frames back | 411 | 139 ms | 821 ms |
| Screenshot | 176 | 153 ms | 702 ms |
| Start over | 49 | 175 ms | 729 ms |

The game answered after each of them, and its heap held 54,488 bytes at the end.

## Azahar

Read at [azahar-emu/azahar](https://github.com/azahar-emu/azahar) master, release 2127.1.

| Finding | Status |
|---|---|
| `soc:U` maps onto host sockets, so a listener inside the emulator is reachable from the host. | confirmed by running the spike in Azahar 2127.1 and driving it from the host |
| CIA install and title delete are implemented. Overwrite install is not. | source (`src/core/hle/service/am/am_net.cpp`) |
| UDP RPC on 45987: memory, screenshot, input, performance stats, save states. Off by default (`enable_rpc_server`). | source (`src/core/rpc/`) |
| Only the Qt frontend builds. No confirmed headless mode. | source |

## MCP and Claude Code

| Finding | Status |
|---|---|
| Current MCP revision is `2026-07-28`: stateless, no `initialize`, no sessions. Stateful servers pass explicit handles as arguments. | source ([changelog](https://modelcontextprotocol.io/specification/latest/changelog)) |
| Python SDK `mcp` 2.x renamed `FastMCP` to `MCPServer`; in-process tests use `mcp.Client(server)`. | source ([migration guide](https://py.sdk.modelcontextprotocol.io/migration/)) |
| TypeScript SDK 2.x split into `@modelcontextprotocol/server` and others; its in-memory transport covers the 2025 protocol only. | source |
| Tool results in Claude Code: 25k token default cap, 2 minute foreground limit, images shown inline and downscaled. | source ([Claude Code MCP docs](https://code.claude.com/docs/en/mcp.md)) |
| Plugins: `.claude-plugin/plugin.json`, `skills/<name>/SKILL.md`, `.mcp.json`, `userConfig` for values such as a device address, `.claude-plugin/marketplace.json` to make a repository installable. | source ([plugin reference](https://code.claude.com/docs/en/plugins/manifest-reference.md)) |
| Claude Code 2.1.354 opens with `server/discover` and falls back to `initialize`. It sends `subscriptions/listen` to a server that declares `listChanged` or `subscribe`, which `MCPServer` does unless made with `subscriptions=False`. A subscribed server cannot be held back until its first call. | verified 2026-12-27, traffic of a session recorded with and without it |
| `rc3ds-mcp` takes 81 MB at rest, 69 of them the MCP SDK, and its `uv` launcher 26. It opens no port and reaches for no console before a call. | verified 2026-12-27, resident memory on Linux with Python 3.15 |
| Launching the server with `uvx` works as a plain stdio command but is not a documented plugin pattern. | inferred |
| Skill names: lowercase, digits and hyphens, matching the directory, without `claude` or `anthropic`. | source ([Agent Skills spec](https://agentskills.io/specification)) |

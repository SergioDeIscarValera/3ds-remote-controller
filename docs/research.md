# Research

Snapshot: 2026-12-06. Facts the design depends on, with their source and how far each was checked.

- **source**: read in the upstream source code or official docs.
- **local**: confirmed in the toolchain installed on the development host (libctru 2.7.0 headers).
- **inferred**: follows from source that was read, not exercised.
- **unverified**: secondary source or memory.

Nothing below has been exercised on hardware yet. The hardware spikes in [architecture.md](architecture.md#risks-and-spikes) exist to close that gap.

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
| A thread that registers `threadOnException` gets the exception delivered to its own handler instead. Luma forces this on for retail units. | source (`k11_extension/source/fatalExceptionHandlersMain.c`, `arm9/source/patches.c`), local (`3ds/thread.h`) |
| Luma replaces existing system modules only. It cannot start a new background module. | source (`arm9/source/firm.c`, `sysmodules/loader/source/loader.c`) |
| `hb:ldr` `SetTarget`/`SetArgv` select the `.3dsx` loaded the next time the takeover title starts. | source (`sysmodules/loader/source/hbldr.c`) |
| A CIA app can use `hb:ldr` and chainload to the takeover title to run a `.3dsx`. | inferred |
| 3GX plugins load into CIA homebrew only if the plugin header sets `allowHomebrewLoad`. They never load into `.3dsx` apps. | source (`plugin/file_loader.c`) |
| `config.ini` has no key for the GDB stub, InputRedirection or screenshots. `autoboot_mode = "3ds"` boots `/boot.3dsx` only. | source (`arm9/data/config_template.ini`) |

## libctru building blocks

| Need | API | Status |
|---|---|---|
| Install a CIA without a prompt | `AM_StartCiaInstall`, `FSFILE_Write`, `AM_FinishCiaInstall`, `AM_CancelCIAInstall`, `AM_DeleteTitle` through `am:net` | source (FBI, Universal-Updater), local |
| Overwrite an installed title | `AM_StartCiaInstallOverwrite` | local; not implemented in Azahar |
| Self-update | Three different recipes in FBI, Checkpoint and Universal-Updater | source; no settled idiom |
| Launch a title | `aptSetChainloader(titleId, mediaType)`, executed inside `aptExit()` | source (`libctru/source/services/apt.c`), local |
| Pass data across the jump | `aptSetChainloaderArgs`, 0x300 bytes | local |
| Return to the launcher | `aptSetChainloaderToCaller`, or chainload to a known title id | local |
| Crash handler | `threadOnException(handler, stack, data)` | local |
| Read the displayed frame | `gfxGetFramebuffer`, `GSPGPU_ImportDisplayCaptureInfo`; screens are 240 px wide portrait buffers, BGR8 by default | local |
| Frame timing | `svcGetSystemTick`, `osTickCounter*`, `C3D_GetProcessingTime`, `C3D_GetDrawingTime`, `C3D_GetCmdBufUsage` | local |
| GPU operation timing | `GSPGPU_SetPerfLogMode`, `GSPGPU_GetPerfLog` | source |
| Memory | `osGetMemRegionUsed/Free`, `linearSpaceFree`, `vramSpaceFree`, `mallinfo` | local |
| Device state | `APT_CheckNew3DS`, `CFGU_GetSystemModel`, `PTMU_GetBatteryLevel`, `MCUHWC_GetBatteryVoltage`, `osGetWifiStrength` | local |

Raw frame sizes: top 288,000 bytes, bottom 230,400 bytes in BGR8.

## Azahar

Read at [azahar-emu/azahar](https://github.com/azahar-emu/azahar) master, release 2127.1.

| Finding | Status |
|---|---|
| `soc:U` maps onto host sockets, so a listener inside the emulator is reachable from the host. | inferred from `src/core/hle/service/soc/soc_u.cpp` |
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
| Launching the server with `uvx` works as a plain stdio command but is not a documented plugin pattern. | inferred |
| Skill names: lowercase, digits and hyphens, matching the directory, without `claude` or `anthropic`. | source ([Agent Skills spec](https://agentskills.io/specification)) |

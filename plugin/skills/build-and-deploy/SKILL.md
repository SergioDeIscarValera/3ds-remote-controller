---
name: build-and-deploy
description: Build a Nintendo 3DS homebrew game as a CIA with devkitPro and run it on a real console through the rc3ds tools. Use when asked to build, install, deploy, launch or run a 3DS game, or to get a console ready for that.
---

# Build and deploy a 3DS game

The rc3ds tools drive a 3DS that runs the RC3DS Agent app, over the local network. The console must be on, with the agent app open, on the same network as this machine.

## Once per console and host

These steps need a person, so hand them over rather than running them:

1. The agent is installed once through FBI: `rc3ds bootstrap rc3ds-agent.cia --qr agent-qr.png`, then FBI's Remote Install, Scan QR Code. After that, installing a new `rc3ds-agent.cia` updates the agent by itself.
2. The host pairs once: `rc3ds pair` shows a six-digit code on both screens. The person compares them, presses A on the console and answers `y`. Until then every tool fails with "not paired"; the fix is always `rc3ds pair`, never a retry.

Without a checkout, run the command line as `uvx --from "git+https://github.com/SergioDeIscarValera/3ds-remote-controller@v0.1.0#subdirectory=host" rc3ds pair`.

## Build

A devkitPro project builds its CIA with its own Makefile, usually `make cia`; check the Makefile for the target and the output path. To observe and drive the game, add the probe at the end of the Makefile, from a checkout of 3ds-remote-controller:

```make
include path/to/3ds-remote-controller/device/probe/probe.mk
```

The game's source does not change. Keep the ELF next to the CIA: crash reports need it to name source lines.

## Deploy and run

1. `install_title(cia_path=..., launch=true, wait_for_game=true)` installs the CIA over any older build with the same title id, starts it, and returns once its probe answers. It reports the title id and the timings.
2. Check that it runs: `take_screenshot()` shows both screens, `read_game_log()` returns what the game printed.
3. `stop_game()` ends the game and returns to the agent. `launch_title(title_id=..., wait_for_game=true)` starts it again without reinstalling.

`paused=true` on a launch holds the game at the start of its first frame, so a test starts from frame 0; `step_frames` then runs it.

## When something fails

| Message | Meaning |
|---|---|
| no console answered | The agent app is closed or the console is asleep; ask the person to open it |
| not paired, or no longer knows this host | Run `rc3ds pair` with the person at the console |
| runs the agent, not a game built with the probe | The game is not running, or was built without `probe.mk` |
| `agent_restarted_as_build` is set | The CIA was the agent itself; it restarted as that build and launched nothing |

Use `console_info()` to see the console's model, system version, battery, free space and agent build.

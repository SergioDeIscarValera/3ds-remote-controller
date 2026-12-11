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

Without a checkout, run the command line as `uvx --from "git+https://github.com/SergioDeIscarValera/3ds-remote-controller@v0.3.0#subdirectory=host" rc3ds pair`.

## Build

A devkitPro project builds its CIA with its own Makefile, usually `make cia`; check the Makefile for the target and the output path. To observe and drive the game, add the probe at the end of the Makefile, from a checkout of 3ds-remote-controller:

```make
include path/to/3ds-remote-controller/device/probe/probe.mk
```

The game's source does not change. Keep the ELF next to the CIA: crash reports need it to name source lines.

## Deploy and run

1. While a game runs, the agent is closed: `stop_game()` first, or install and launch fail with "runs the game …, not the agent".
2. After a rebuild, `install_title(cia_path=..., launch=true, wait_for_game=true)` installs the CIA over any older build with the same title id, starts it, and returns once its probe answers.
3. Without a rebuild, `launch_title(title_id=..., wait_for_game=true)` starts it again and skips the install.
4. Check that it runs:
   - `take_screenshot(screen="top")` returns half the image of `both`, so ask for both screens only when the bottom one matters.
   - `read_game_log()` returns what the game printed; pass its `next_cursor` back as `cursor` to read only what is new.
   - `play_input(steps=[...], screenshot=true)` presses and returns the screens afterwards, in one call.
5. `stop_game()` ends the game and returns to the agent.

`paused=true` on a launch holds the game at the start of its first frame, so a test starts from frame 0; `step_frames` then runs it.

On an Old 3DS an install of about 250 KB takes 5 to 8 s, most of it in the console's title manager. A launch or a stop takes about 3 s until the other side answers, and a screenshot, input or log read under 0.2 s. Wait for them rather than retry.

## When something fails

| Message | Meaning |
|---|---|
| no console answered | The agent app is closed or the console is asleep; ask the person to open it |
| runs the game …, not the agent | A game is running: `stop_game()`, then retry |
| not paired, or no longer knows this host | Run `rc3ds pair` with the person at the console |
| runs the agent, not a game built with the probe | The game is not running, or was built without `probe.mk` |
| `agent_restarted_as_build` is set | The CIA was the agent itself; it restarted as that build and launched nothing |

Use `console_info()` to see the console's model, system version, battery, free space and agent build. When no game runs, `take_screenshot()` shows the agent itself: its state, such as a pairing code waiting for an answer or an install's progress, and its last log lines in red when something failed.

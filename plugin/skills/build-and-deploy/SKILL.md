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

Without a checkout, run the command line as `uvx --from "git+https://github.com/SergioDeIscarValera/3ds-remote-controller@v0.5.0#subdirectory=host" rc3ds pair`.

## When other projects use the console

`discover_consoles()` tells in `others` who has reserved the console and which projects used it in the last minutes. If one did, ask the person before installing or launching over it. `reserve_console(minutes=20, purpose="measuring frames")` keeps it for this project during a long test, and `release_console()` gives it back: do so as soon as the work is done.

## Build

A devkitPro project builds its CIA with its own Makefile, usually `make cia`; check the Makefile for the target and the output path. To observe and drive the game, add the probe at the end of the Makefile, from a checkout of 3ds-remote-controller:

```make
include path/to/3ds-remote-controller/device/probe/probe.mk
```

The game's source does not change. Keep the ELF next to the CIA: crash reports need it to name source lines, and later builds go into the running game by comparing with it.

## Deploy and run

1. `run_game(elf=...)` runs a build from its beginning. It installs the CIA beside the ELF the first time, and afterwards has the running game start over in its process, which takes a fraction of a second.
2. After each change to the code, build the ELF and call `reload_game(elf=...)`. The changed functions, constants and texts go into the running game between two frames, and it keeps its state: the level, the score and the positions stay as they were. This is the loop to work in.
   - It names what changed, the variables whose new initial value was not applied because the game had set them (`reset=["name"]` applies it), and the functions that go on as they were because the game is inside them, as `main` always is. A short function that is `static`, or in C++, may be part of the one that calls it: when `main` is named instead of the function you edited, use `run_game(elf=...)`, or mark that function `__attribute__((noinline))`.
   - What cannot change in place, such as the size of a structure or variable, is refused with the reason and nothing is touched: use `run_game(elf=...)`.
   - Objects the game allocated keep the layout they had. After moving the members of a structure that lives on the heap, use `run_game` too.
3. `read_variables(names=["player.position.x", "enemies[2]"])` reads any variable by its name in the source, and `set_variable(name="lives", value="99")` changes it, to try a value before writing it down or to reach a situation at once.
4. `run_game(elf=..., record=true)` also records the game from its first frame, and `record_game()` one that runs already. `rewind_game(frames=120)` then takes it back, to try a change again from the same situation, and `replay_game()` plays those frames again.
5. `install_title(cia_path=..., launch=true, wait_for_game=true)` and `launch_title(title_id=..., wait_for_game=true)` install and launch in full, when no game runs. While one runs, the agent is closed: `stop_game()` first.
6. Check that it runs:
   - `take_screenshot(screen="top")` returns half the image of `both`, so ask for both screens only when the bottom one matters.
   - `read_game_log()` returns what the game printed; pass its `next_cursor` back as `cursor` to read only what is new.
   - `play_input(steps=[...], screenshot=true)` presses and returns the screens afterwards, in one call.
7. `push_file`, `pull_file` and `list_directory` work while the game runs: bring back a save or a log it is writing, or put in an asset that it loads again.
8. If the person wants to watch, `rc3ds studio game.elf` prints a link to a page with the live game, its frame times and variables. Run it in the background: it stays open, puts each new build into the game by itself, and these tools work through it meanwhile.
9. `stop_game()` ends the game and returns to the agent.

`paused=true` on `run_game` or a launch holds the game at the start of its first frame, so a test starts from frame 0; `step_frames` then runs it.

On an Old 3DS an install of about 250 KB takes 5 to 8 s, most of it in the console's title manager. A launch or a stop takes about 3 s until the other side answers, and a screenshot, input or log read under 0.2 s. Wait for them rather than retry.

## When something fails

| Message | Meaning |
|---|---|
| no console answered | The agent app is closed or the console is asleep; ask the person to open it |
| runs the game …, not the agent | A game is running: `stop_game()`, then retry |
| the console is reserved by … | Another project works with it: wait, or ask the person. Reading, screenshots and metrics still work |
| not paired, or no longer knows this host | Run `rc3ds pair` with the person at the console |
| none of the builds this host knows | Another machine installed the running build: `run_game(elf=...)` installs this one |
| runs the agent, not a game built with the probe | The game is not running, or was built without `probe.mk` |
| `agent_restarted_as_build` is set | The CIA was the agent itself; it restarted as that build and launched nothing |

Use `console_info()` to see the console's model, system version, battery, free space and agent build. When no game runs, `take_screenshot()` shows the agent itself: its state, such as a pairing code waiting for an answer or an install's progress, and its last log lines in red when something failed.

---
name: debug-a-crash
description: Find why a 3DS game built with the rc3ds probe crashed on a real console, down to the source line. Use when a 3DS game crashes, freezes, hits a failed assert or abort, or returns to the agent unexpectedly.
---

# Debug a crash on the console

A game built with the probe catches data aborts, prefetch aborts, undefined instructions, VFP exceptions, failed asserts, calls to `abort` and a GPU that hangs. It then waits 30 s for the host to read the report, and returns to the agent on its own. Read the report within that window.

## Read the report

1. `crash_report(elf="path/to/game.elf")` gives the kind, the fault address, the registers, the stack and, with the ELF, the function and source line for `pc`, `lr` and the return addresses on the stack. The ELF must be the one built with the installed CIA.
2. `read_game_log()` gives what the game printed before it crashed. Its last lines often say which state it was in.
3. `stop_game()` ends the 30 s wait and returns to the agent at once. Read the report and the log before it: after the stop they are gone.

Without the ELF the report still has the addresses; ask for the ELF rather than guessing lines.

## Read it well

- A data abort at a fault address near 0 is a null pointer: look at the line named for `pc` and at what it dereferences.
- A prefetch abort with `pc` outside the game's code is a jump through a bad function pointer or a corrupted return address; the stack's return addresses show who called it.
- A failed assert carries its message, file and line.
- A GPU hang names the command that the GPU did not finish. The frame that drew it is the one before the call shown, which only waited for it. An emulator runs what the console's GPU does not, so a game that draws there can hang here: look at what that frame gave the GPU, such as its vertex formats, index buffers, shaders and textures, and take parts out until it draws. The probe has already brought the GPU back: reload the fix, go back in the recording or stop the game as after any crash, with no need to restart the console.
- When `crash_report` says the game has not crashed but it stopped responding, take `take_screenshot()` and `game_metrics(seconds=2)`: a game that still renders frames is stuck in its logic, not crashed.

`read_variables(names=[...])` still reads the crashed game's variables, such as the pointer or the index behind the fault.

## Go back before it

A game that is being recorded can leave the crash and be looked at on its way there. Start it with `run_game(elf=..., record=true)`, or record one that runs with `record_game()`, and reproduce the crash. Then:

1. `blame_variable(variable="player.target")` names the line that wrote a bad value last, from which value to which, and who called it. This is the shortest way from the fault to its cause: start here when the crash names a pointer or an index that is wrong. A structure is told member by member.
2. When one value does not tell it, `debug_game(commands=[...])` runs GDB on the crashed game, and here GDB goes backwards too: `["bt", "info locals", "watch player.target", "reverse-continue", "bt", "info locals"]` shows the crash, then the moment the pointer was set. `reverse-next`, `reverse-step` and `reverse-finish` walk back line by line; `break` and `continue` go forwards. Ask for all you want to know in one call: the game runs on after it, into the crash again.
3. `rewind_game(frames=30)` takes it back out of the crash, held half a second before. `rewind_game(to_change="player.target")` takes it to the last frame that changed a variable.
4. `step_frames(frames=1)` runs the same frames again, with the time and the input they had. `read_variables(names=[...])` and `take_screenshot()` at each one show how it got there. `show_frames(count=8, every=4)` shows several of them in one image, which tells a jump or a flicker that a single screenshot hides.
5. Fix the code, build the ELF and call `reload_game(elf=...)`: the fix goes into the recorded frames too.
6. `replay_game()` plays the frames up to where it crashed. It must pass them now. `replay_game(loop=60)` plays them again and again, for what has to be seen.

Video memory, files, the network and the game's own threads do not go back. A replay that asks for the time or the input in another way than was recorded is reported with the frame where it strayed: a fix may do so on purpose.

## A flicker

When the player sees something flicker or go missing, bring the game to the place and call `burst_frames()`. It leaves the console alone for a while and then shows frames in a row as the player sees them: a screenshot shows one, and what the host asks takes time from the game, which can change how often it happens. Nothing else may use the console meanwhile, such as the studio. To tell whether a fix holds, take a burst of the same place with and without it.

## Fix it while it waits

Within the 30 s, change the code, build the ELF and call `reload_game(elf=...)`. The game goes on from the start of the frame that crashed, with the new code and the state it had, so the fix is tried in the very situation that broke. Too late, or a fix that cannot go in place: `run_game(elf=...)` starts the game over, also out of a crash.

## Reproduce it, then prove the fix

Write the input that led to the crash as a scenario, launched paused so it replays on the same frames, and run it with `run_test`; the failure includes the crash report. Fix the code, rebuild, `run_game(elf=...)`, and run the scenario again: it must pass before the crash is called fixed. For a crash that comes seldom, leave the game recording until it does: the last seconds are then there to go back to.

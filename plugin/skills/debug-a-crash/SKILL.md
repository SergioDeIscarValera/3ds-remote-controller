---
name: debug-a-crash
description: Find why a 3DS game built with the rc3ds probe crashed on a real console, down to the source line. Use when a 3DS game crashes, freezes, hits a failed assert or abort, or returns to the agent unexpectedly.
---

# Debug a crash on the console

A game built with the probe catches data aborts, prefetch aborts, undefined instructions, VFP exceptions, failed asserts and calls to `abort`. It then waits 30 s for the host to read the report, and returns to the agent on its own. Read the report within that window.

## Read the report

1. `crash_report(elf="path/to/game.elf")` gives the kind, the fault address, the registers, the stack and, with the ELF, the function and source line for `pc`, `lr` and the return addresses on the stack. The ELF must be the one built with the installed CIA; the line lookup needs `arm-none-eabi-addr2line` from devkitARM.
2. `read_game_log()` gives what the game printed before it crashed. Its last lines often say which state it was in.
3. `stop_game()` ends the 30 s wait and returns to the agent at once. Read the report and the log before it: after the stop they are gone.

Without the ELF the report still has the addresses; ask for the ELF rather than guessing lines.

## Read it well

- A data abort at a fault address near 0 is a null pointer: look at the line named for `pc` and at what it dereferences.
- A prefetch abort with `pc` outside the game's code is a jump through a bad function pointer or a corrupted return address; the stack's return addresses show who called it.
- A failed assert carries its message, file and line.
- When `crash_report` says the game has not crashed but it stopped responding, take `take_screenshot()` and `game_metrics(seconds=2)`: a game that still renders frames is stuck in its logic, not crashed.

`read_variables(names=[...])` still reads the crashed game's variables, such as the pointer or the index behind the fault.

## Fix it while it waits

Within the 30 s, change the code, build the ELF and call `reload_game(elf=...)`. The game goes on from the start of the frame that crashed, with the new code and the state it had, so the fix is tried in the very situation that broke. Too late, or a fix that cannot go in place: `run_game(elf=...)` starts the game over, also out of a crash.

## Reproduce it, then prove the fix

Write the input that led to the crash as a scenario, launched paused so it replays on the same frames, and run it with `run_test`; the failure includes the crash report. Fix the code, rebuild, `run_game(elf=...)`, and run the scenario again: it must pass before the crash is called fixed.

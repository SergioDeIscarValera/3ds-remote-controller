---
name: measure-performance
description: Measure a 3DS game's frame time, CPU and GPU time and memory on a real console with the rc3ds probe, and check performance budgets. Use when asked whether a 3DS game holds 60 fps, why it stutters or slows down, how much memory it uses, which function is slow, or to guard performance in tests.
---

# Measure a 3DS game's performance

A game built with the probe times every frame it draws, on the console itself.

## Measure

`game_metrics()` answers at once from the last 1024 frames the game kept, about 17 s at 60 fps: use it when the game has already been in the scene that long. `game_metrics(seconds=5)` times the next 5 seconds of frames instead, at most 15. It returns, for frames, CPU and GPU:

- percentiles p50, p95 and p99 and the maximum, in milliseconds, and the longest frames with their numbers;
- `fps`, and `late_frames`, those that missed the refresh of the screen they were meant for. A game that asks citro3d for 30 fps, or waits for two refreshes, has two for each frame;
- memory: heap used, free linear memory and free VRAM.

Read it this way:

- A frame time above 16.7 ms drops below 60 fps, and one above 33.4 ms below 30.
- The CPU time is the main thread's time between its waits for the GPU and the vertical blank. A CPU time close to the frame time means the game is CPU bound.
- A high GPU time with a low CPU time means it is GPU bound: fewer draws, smaller textures or simpler shaders.
- A few long frames among short ones are spikes, usually loading or allocation; the longest frames' numbers tell when they happened.

## Find the cause

`profile_game()` names the functions that take the time of the next 30 frames. It needs no other build and no change to the game: its table gives each function's own time, its total with what it called, and its calls per frame, and the tree shows who called whom in the busiest frame. Waits for the GPU and the display stand apart, so a high time there means the CPU is not the problem.

For a spike, record first and ask about the past:

1. `record_game()`, or `run_game(elf=..., record=true)` from the first frame. Play until the game has stuttered.
2. `profile_game(at="slowest")` goes back to the recorded frame that kept the CPU busy for longest, runs it again under the profiler, and returns the game to where it was. `at=1520` does so for any recorded frame.
3. Change the slowest function, build, `reload_game(elf=...)`, and `profile_game(at=...)` the same frame again: the same input and the same state, so the difference is the change.

## Check budgets

`game_metrics(seconds=5, budgets=["frame.p95<=16.8ms", "late==0", "heap_used<20MiB"])` checks each budget and says which failed. A budget is NAME OP VALUE: NAME is `frame`, `cpu` or `gpu` with `.p50`, `.p95`, `.p99` or `.max`, or `late`, `heap_used`, `linear_free` or `vram_free`. Times take `us`, `ms` or `s`; memory takes `B`, `KiB` or `MiB`.

## Compare fairly

Measure the same scene each time. Launch the game paused and drive it to that scene with input, or use a scenario. Then compare before and after a change with the same `seconds`. To guard a budget from now on, add a `metrics` step to a scenario and run it with `run_test`; on the command line, `rc3ds metrics --assert 'frame.p95<=16.8ms'` exits with status 1 when a budget fails, for CI.

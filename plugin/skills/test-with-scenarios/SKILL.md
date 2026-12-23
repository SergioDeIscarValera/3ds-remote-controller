---
name: test-with-scenarios
description: Write and run scenario tests for a 3DS game built with the rc3ds probe, on a real console. Use when asked to test a 3DS game, check that a change did not break it, record golden screenshots, or add a regression test.
---

# Test a 3DS game with scenarios

A scenario is a TOML file of steps that drive the game and check it. `run_test(paths=[...])` runs scenario files, or every `.toml` under a directory, and stops each scenario at its first failing step. The game must be built with the probe and installed; see the build-and-deploy skill. A `launch` step stops any game already running, so the console can be at the agent or in a game.

## Write one

```toml
name = "A starts the game"

[[steps]]
launch = "000400000F3D5B00"
paused = true

[[steps]]
input = ["a:3"]

[[steps]]
step = 70

[[steps]]
expect = ['scene == "playing"', "a_presses == 1"]

[[steps]]
screenshot = "goldens/playing.png"
screen = "top"
```

Each `[[steps]]` table holds one action and its options. Paths are relative to the scenario file.

| Action | Does |
|---|---|
| `launch = "<title id>"`, `paused = true` | Stops the running game, launches the title, waits for its main loop; paused, holds it at frame 0 |
| `input = ["a:3", "wait", "touch=160,120"]` | Plays input; a held game plays it on the frames it steps |
| `step = 10` | Runs a held game that many frames and holds it again |
| `pause = true`, `resume = true` | Holds the game, or lets it run freely |
| `until = "score >= 100"`, `timeout` | Waits for a condition; a crash ends the wait |
| `log = "level 2"`, `timeout` | Waits for text in the game's output |
| `expect = ["lives == 3"]` | Checks conditions now |
| `metrics = ["frame.p95<=16.8ms"]`, `seconds` | Times frames and checks budgets |
| `screenshot = "goldens/x.png"` | Compares a screen with a golden image; options `screen`, `tolerance`, `max_different`, `ignore` |
| `wait = 1.5`, `stop = true` | Waits, or ends the game |

Conditions compare a value the game watches through `rc3ds_game.h` (`rc3ds_watch_i32("score", &score)`, `rc3ds_watch_text("scene", scene, sizeof scene)`) with a number, `true`, `false` or a text in double quotes. `game_state()` lists the values a running game watches.

## Make it repeatable

Launch paused, play input, then `step`: the game sees the input on the same frames every run, so values and screens match byte for byte. A game that runs freely depends on timing; check it with `until` and `log`, which wait, not with `expect` after a `wait`.

## Run it

1. First run: `run_test(paths=[...], update_goldens=true)` records each missing golden image. Look at the recorded images before trusting them.
2. Later runs: `run_test(paths=[...], in_place=true)`. Where a scenario launches the game that already runs, the game starts over in its process instead, in a fraction of a second. Leave `in_place` out for a last run from a fresh process. A failure names the step and why, with the game's crash report, a screenshot of both screens and its last 20 lines of output.
3. On the command line, `rc3ds test scenarios --junit results/rc3ds.xml` writes JUnit XML for CI and exits with status 1 on a failure.

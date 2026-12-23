# Scenarios

A scenario is one test of a game: a TOML file of steps that drive the game and check it. `rc3ds test` runs scenario files, or every `.toml` file under a directory, in order, and stops each scenario at its first step that fails.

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

```sh
uv run rc3ds test scenarios --update                     # record the golden images
uv run rc3ds test scenarios --junit results/rc3ds.xml    # check them, and report for CI
uv run rc3ds test scenarios --in-place                   # start over instead of launching again
```

With `--in-place`, a `launch` step of the game that runs already has it start over in its process, which takes a fraction of a second instead of the 6 s of a stop and a launch. The game's variables get their first values again; what it left on the SD card or allocated and never freed stays. Run a release's scenarios without it.

`name` defaults to the file's name. Each `[[steps]]` table holds one action and that action's options. Paths are relative to the scenario file.

## Steps

| Action | Options | Does |
|---|---|---|
| `launch = "000400000F3D5B00"` | `paused = true` | Stops the game that runs, launches the title, and waits until it reaches its main loop. Paused, it holds at the start of its first frame |
| `input = ["a:3", "wait", "touch=160,120"]` | | Plays input in the syntax of `rc3ds input`. A game that runs freely plays it before the next step; a held game plays it on the frames it steps |
| `step = 10` | | Runs a held game that many frames, then holds it again |
| `pause = true` | | Holds the game at the start of its next frame |
| `resume = true` | | Lets a held game run freely |
| `stop = true` | | Ends the game and waits for the agent |
| `wait = 1.5` | | Waits that many seconds |
| `until = "score >= 100"` | `timeout`, 10 s by default | Waits until a condition holds. A held game is stepped one frame at a time meanwhile. A crash ends the wait |
| `expect = ["lives == 3", 'scene == "playing"']` | | Checks conditions now |
| `log = "level 2"` | `timeout`, 10 s by default | Waits until a text appears in what the game wrote since its launch. A held game is stepped meanwhile |
| `metrics = ["frame.p95<=16.8ms", "late==0"]` | `seconds`, 2 by default | Times that many seconds of frames and checks budgets in the syntax of `rc3ds metrics --assert` |
| `screenshot = "goldens/title.png"` | `screen`, `tolerance`, `max_different`, `ignore` | Compares a screen with a golden image, as `rc3ds screenshot --expect` does. `screen` is `both`, `top` or `bottom`; `max_different` is a count or a share such as `"0.5%"`; `ignore` lists regions as `"X,Y,WIDTH,HEIGHT"` |

A condition compares a value the game watches, through `rc3ds_game.h`, with a number, `true`, `false` or a text in double quotes: `==`, `!=`, `<`, `<=`, `>` and `>=`. Text and true or false take only `==` and `!=`.

## Results

`rc3ds test` prints one line for each scenario, and exits with status 1 when one failed. A failure names the step and why it failed, and adds what the game can still tell: its crash report, a screenshot of both screens in `rc3ds-results`, or the directory given with `--artifacts`, and the last 20 lines it wrote. `--update` records the golden image of each `screenshot` step that is missing or does not match, and names it. `--junit` also writes the results as JUnit XML.

```text
PASS  A starts the demo (scenarios/a-starts.toml), 12.9 s
FAIL  a wrong expectation fails (scenarios/b-wrong.toml), 6.1 s
      step 4, expect a_presses == 2: at frame 10, a_presses == 2 does not hold: a_presses is 1
      screenshot rc3ds-results/b-wrong.failure.png
      last output:
        frame 0 pressed 00000001 released 00000000 touch 0,0 circle 0,0
        frame 3 pressed 00000000 released 00000001 touch 0,0 circle 0,0
2 scenarios: 1 passed, 1 failed in 19.0 s
```

[`examples/probe-demo/scenarios`](../examples/probe-demo/scenarios) holds the probe demo's scenarios and golden images.

A scenario that launches its game paused, plays input on the frames it steps and checks held frames sees the same frames on every run. One that lets the game run freely depends on timing: check it with `until` and `log`, which wait, rather than with `expect` after a `wait`.

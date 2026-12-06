# Contributing

## Branches

- `main`: released versions only.
- `develop`: integration branch. Pull requests target it.
- `feature/<area>-<topic>`: one change, branched from `develop`.
- `spike/<topic>`: throwaway experiments. Never merged; their results go into `docs/`.

## Commits

- [Conventional Commits](https://www.conventionalcommits.org/) subjects, 72 characters at most after the prefix. CI rejects anything else.
- One concern per commit.
- Every commit builds and passes the tests on its own.

## Pull requests

- One behaviour per pull request.
- The body says what changed and how it was verified, in a few lines.
- Merged with a merge commit once CI is green, so the individual commits stay in history.

## Code

- Names and structure carry the meaning. Add a comment only for a constraint the code cannot show, such as a hardware quirk.
- Dependencies point inwards: application logic depends on interfaces, platform code implements them.
- A feature that touches the console is done when its test passes on real hardware.

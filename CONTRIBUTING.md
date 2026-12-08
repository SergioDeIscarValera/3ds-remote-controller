# Contributing

## Branches

- `main`: released versions only, each tagged `vX.Y.Z`. The default branch.
- `develop`: integration branch. Pull requests target it.
- `feature/<area>-<topic>`: one change, branched from `develop`.
- `spike/<topic>`: throwaway experiments. Never merged; their results go into `docs/`.
- `release/X.Y.Z`: from `develop`: the version, the plugin's pinned tag and the changelog. Merged into `main`, tagged, then merged back into `develop`.

## Commits

- [Conventional Commits](https://www.conventionalcommits.org/) subjects, 72 characters at most after the prefix. CI rejects anything else.
- One concern per commit.
- Every commit builds and passes the tests on its own.

## Pull requests

- One behaviour per pull request.
- The body says what changed and how it was verified, in a few lines.
- Merged with a merge commit once CI is green, so the individual commits stay in history.
- `main` and `develop` take changes only through pull requests, merged once every CI check passes and every review conversation is resolved. Neither accepts force-pushes or deletion, and release tags `v*` cannot be moved or deleted. These rules bind the maintainers too.
- Dependabot opens weekly pull requests against `develop` for the GitHub Actions and the host's Python dependencies. Actions are pinned to full commit SHAs, and the repository runs only GitHub's own actions and `astral-sh/setup-uv`.

## Issues

Open one with the bug report or feature request form; each asks for what is needed to act on it, such as `rc3ds --version` and `rc3ds info`.

## Security

Report vulnerabilities privately, as [SECURITY.md](SECURITY.md) explains, never in a public issue.

## Code

- Names and structure carry the meaning. Add a comment only for a constraint the code cannot show, such as a hardware quirk.
- Dependencies point inwards: application logic depends on interfaces, platform code implements them.
- A feature that touches the console is done when its test passes on real hardware.

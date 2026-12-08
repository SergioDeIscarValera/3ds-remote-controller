# Changelog

## 0.1.1, 2026-12-08

Repository and documentation only. The agent, the probe, the protocol and the host's code are the same as in 0.1.0; the agent's build number differs only because it counts commits.

### Security

- `SECURITY.md`: what the design protects, what stays plain on the network, and how to report a vulnerability privately through GitHub.
- Dependabot opens weekly updates for the GitHub Actions and the host's Python dependencies.
- `CODEOWNERS` names the owner of every path; pull requests from anyone else need the owner's approval.

### Documentation

- The architecture diagram shows pairing and sealing on the wire, and the README's badges show the latest release.

## 0.1.0, 2026-12-08

The first release. Tested on an Old 3DS XL with Luma3DS 13.4.0 and system 11.17.0.

### Console agent

- Installs CIAs over older builds, launches and deletes titles, and reports the model, system and Luma versions, battery, Wi-Fi and free space.
- Copies files to and from the SD card, lists, deletes and creates directories.
- Announces itself on the network every 2 s, so the host finds it without an address.
- First install through FBI's QR code with `rc3ds bootstrap`; after that, installing a new `rc3ds-agent.cia` updates the agent, which answers again about 3 s later.

### Probe

- A static library added to a game with one line in its Makefile; the game's source does not change.
- The game's output, both screens as PNG, input played on exact frames, pause and frame stepping, and a paused launch at frame 0.
- Crash reports for data and prefetch aborts, undefined instructions, VFP exceptions, failed asserts and `abort`, symbolicated against the game's ELF. A crashed game returns to the agent on its own after 30 s.
- Frame, CPU and GPU times, memory, and budgets that fail a run.
- Values the game names through `rc3ds_game.h`, read by tests.

### Host

- `rc3ds`, a command line for all of the above, and `rc3ds-mcp`, an MCP server with the same operations for AI agents.
- Scenario tests in TOML with golden screenshots and JUnit XML: `rc3ds test` and the `run_test` tool.
- `python -m rc3ds.soak`, which repeats the whole loop for as long as asked.

### Security

- A host pairs once with a six-digit code shown on both screens and accepted with A. The console serves paired hosts only.
- Every frame after `hello` is sealed with ChaCha20-Poly1305, with keys from X25519 and BLAKE2b (Monocypher).

### Claude Code plugin

- Registers `rc3ds-mcp` and adds four skills: build and deploy, test with scenarios, debug a crash, measure performance.
- `claude plugin marketplace add SergioDeIscarValera/3ds-remote-controller`, then `claude plugin install rc3ds@3ds-remote-controller`.

### Known limits

- Nothing was measured on a New 3DS.
- Games must be built with the probe and installed as CIAs; `.3dsx` and titles without source are not supported yet.
- A game that crashes while holding a lock its exit needs, such as `malloc`'s, does not return to the agent; the console then needs a button press.

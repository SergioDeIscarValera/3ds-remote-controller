# Security policy

## Supported versions

Security fixes go into the latest release. Older releases get none: update the agent with `rc3ds install rc3ds-agent.cia` and the host from the same release.

| Version | Supported |
|---|---|
| 0.1.x | yes |

## Reporting a vulnerability

Report it privately through GitHub: [Report a vulnerability](https://github.com/SergioDeIscarValera/3ds-remote-controller/security/advisories/new), on the repository's Security tab. Please do not open a public issue, pull request or discussion about it.

Include the version, the component, the steps to reproduce and what an attacker gains. The report stays private until a fix is released; reporters are credited in the advisory unless they ask otherwise.

## What the design protects

The agent and the probe listen on the local network, on TCP and UDP port 33300.

- A host must pair once: the console shows a six-digit code, and the person at the console accepts it with A. The console serves only paired hosts; holding L, R and START for 2 s on the agent's screen forgets them all.
- After `hello`, both sides prove they hold the pairing key, and every later frame is sealed with ChaCha20-Poly1305 under per-session keys: it cannot be read, altered, replayed or reordered. Keys come from X25519 and BLAKE2b, through [Monocypher](https://monocypher.org/).
- Some traffic stays plain:
  - `hello` and the pairing exchange.
  - Discovery datagrams. They tell the network that a console runs the agent or a game built with the probe, with its build, title id, port and user name.
  - `rc3ds bootstrap`, which serves the agent's CIA over plain HTTP for FBI's first install.

## In scope

- Anything that lets a host or a device on the network act on a console without a pairing, or read or alter sealed traffic.
- Memory safety bugs in the agent, the probe and the C core reachable from the network.
- The host's handling of what a console or the network sends: frames, screenshots, crash reports, discovery, files pulled from the SD card.
- The MCP server and the command line acting outside what they are asked to do.

## Out of scope

- Physical access to the console, its SD card or the computer running the host.
- Luma3DS, FBI, the 3DS system software and devkitPro themselves.
- Games built with the probe: the probe is for development builds and should not ship in a release of a game.

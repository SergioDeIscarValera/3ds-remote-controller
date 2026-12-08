# Monocypher

`monocypher.c`, `monocypher.h` and `LICENCE.md` from Monocypher 4.0.2, unchanged, under the BSD 2-Clause license or CC0, at our choice.

- Source: https://monocypher.org/download/monocypher-4.0.2.tar.gz, directory `src/`; the archive on the GitHub release is byte for byte the same
- SHA-256 of that archive: `38d07179738c0c90677dba3ceb7a7b8496bcfea758ba1a53e803fed30ae0879c`

Pairing and sealed sessions use its X25519, BLAKE2b and ChaCha20-Poly1305 on the console, in the simulator and in the C tests. It is compiled without `-Wconversion`, which it does not pass.

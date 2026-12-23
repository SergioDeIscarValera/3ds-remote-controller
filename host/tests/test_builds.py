"""The builds that the host keeps of each game."""

import os
import shutil
from pathlib import Path

from rc3ds.builds import MOST_BUILDS, Builds
from tests.machine import RELOAD_GAMES, game

GAME = 0x000400000F3D5B00
BUILT = 1_700_000_000 * 10**9


def keep(builds: Builds, name: str, elf: Path) -> Path:
    shutil.copy(RELOAD_GAMES / f"{name}.elf", elf)
    os.utime(elf, ns=(BUILT, BUILT))
    builds.keep(elf)
    kept = builds.find(game(name).digest)
    assert kept is not None
    return kept


def test_a_build_kept_tells_when_it_was_built(tmp_path: Path) -> None:
    builds = Builds(GAME, tmp_path / "kept")

    kept = keep(builds, "first", tmp_path / "game.elf")
    builds.keep(kept)

    assert kept.stat().st_mtime_ns == BUILT


def test_the_builds_used_least_recently_are_dropped(tmp_path: Path) -> None:
    builds = Builds(GAME, tmp_path / "kept")
    first = keep(builds, "first", tmp_path / "game.elf")
    second = keep(builds, "second", tmp_path / "game.elf")
    later = 2 * BUILT
    for index in range(MOST_BUILDS - 2):
        other = builds.directory / f"00000000-{index:08x}-0.elf"
        other.write_bytes(b"")
        os.utime(other, ns=(later, later))
    builds.keep(RELOAD_GAMES / "first.elf")

    keep(builds, "wider", tmp_path / "game.elf")

    assert first.exists()
    assert not second.exists()

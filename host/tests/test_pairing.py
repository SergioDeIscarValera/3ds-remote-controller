"""The host's side of pairing. The values match device/agent/tests/pairing_test.c, so the
host and the console derive the same code, key and id from the same keys."""

import stat
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

from rc3ds import pairing
from rc3ds.pairing import Pairing, PairingError, PairingStore

HOST_SECRET = bytes.fromhex("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
CONSOLE_SECRET = bytes(range(1, 33))
HOST_PUBLIC = "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"
CONSOLE_PUBLIC = "07a37cbc142093c8b755dc1b10e86cb426374ad16aa853ed0bdfc0b2b86d1c7c"


def _sample(console_id: str = "ab" * 16, name: str = "3DS XL") -> Pairing:
    return Pairing(
        console_id=console_id,
        pairing_id="cd" * 16,
        key="ef" * 32,
        address="192.168.1.64",
        name=name,
        paired_at="2026-12-07T21:00:00+00:00",
    )


def test_both_sides_derive_what_the_console_derives() -> None:
    host = X25519PrivateKey.from_private_bytes(HOST_SECRET)
    console = X25519PrivateKey.from_private_bytes(CONSOLE_SECRET)
    host_public, console_public = pairing.public_bytes(host), pairing.public_bytes(console)
    shared = host.exchange(X25519PublicKey.from_public_bytes(console_public))

    key, pairing_id = pairing.derive(shared, host_public, console_public)

    assert host_public.hex() == HOST_PUBLIC
    assert console_public.hex() == CONSOLE_PUBLIC
    assert pairing.commitment(host_public).hex() == (
        "258111e6869aa50336f6bbd550d22df4a8b4f4b8edd1123163d78e7dee7c23ae"
    )
    assert pairing.code(host_public, console_public) == 258658
    assert key.hex() == "830767a87815162f3cbcfa6b3ac5545c6e1283d934d1d46443ad78813821f901"
    assert pairing_id.hex() == "ed0d9e9b271206b3ce4b09a9f1c51639"


@pytest.mark.parametrize(
    ("value", "shown"), [(258658, "258 658"), (7, "000 007"), (999999, "999 999")]
)
def test_codes_show_as_two_groups_of_three_digits(value: int, shown: str) -> None:
    assert pairing.format_code(value) == shown


def test_the_store_lives_under_the_xdg_config_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert PairingStore().path == tmp_path / "rc3ds" / "pairings.json"

    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert PairingStore().path == tmp_path / "home" / ".config" / "rc3ds" / "pairings.json"


def test_kept_pairings_come_back_and_only_the_owner_reads_them(tmp_path: Path) -> None:
    store = PairingStore(tmp_path / "rc3ds" / "pairings.json")
    first, second = _sample(), _sample("12" * 16, "New 3DS")

    store.keep(first)
    store.keep(second)

    assert store.load() == {first.console_id: first, second.console_id: second}
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.path.parent.stat().st_mode) == 0o700
    assert list(store.path.parent.iterdir()) == [store.path]


def test_pairing_again_replaces_the_console(tmp_path: Path) -> None:
    store = PairingStore(tmp_path / "pairings.json")
    store.keep(_sample(name="old"))

    store.keep(_sample(name="new"))

    assert [paired.name for paired in store.load().values()] == ["new"]


def test_forgetting_drops_one_console_or_all(tmp_path: Path) -> None:
    store = PairingStore(tmp_path / "pairings.json")
    first, second = _sample(), _sample("12" * 16)
    store.keep(first)
    store.keep(second)

    assert store.forget(first.console_id) == first
    assert store.forget(first.console_id) is None
    assert list(store.load()) == [second.console_id]
    assert store.forget_all() == 1
    assert store.load() == {}
    assert not store.path.exists()


def test_a_store_that_does_not_parse_is_reported(tmp_path: Path) -> None:
    store = PairingStore(tmp_path / "pairings.json")
    for text in ("not json", '{"ab": {"name": "x"}}', "[1, 2]"):
        store.path.write_text(text)
        with pytest.raises(PairingError, match="does not hold pairings"):
            store.load()

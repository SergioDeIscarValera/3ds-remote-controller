"""Pairing against the simulated console, which answers as RC3DS_SIMULATOR_PAIRING says."""

import asyncio
import io
import stat
import subprocess
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from rc3ds import cli, pairing, session
from rc3ds.connection import Connection, RemoteError
from rc3ds.pairing import Pairing, PairingError, PairingStore
from rc3ds.protocol.messages import (
    ErrorCode,
    PairBeginRequest,
    PairBeginResponse,
    PingRequest,
    PingResponse,
)

PAIRINGS_HEADER = 6
RECORD_SIZE = 16 + 32 + 1 + 32


@pytest.fixture
def paired_host() -> None:
    """Pairing starts from a console that knows no host yet."""


def _console_records(state: Path) -> list[tuple[str, str, str]]:
    data = (state / "sd" / "3ds" / "rc3ds" / "pairings").read_bytes()
    assert data[:5] == b"RC3P\x01"
    records = []
    for index in range(data[5]):
        record = data[PAIRINGS_HEADER + index * RECORD_SIZE :][:RECORD_SIZE]
        host = record[49 : 49 + record[48]].decode()
        records.append((record[:16].hex(), record[16:48].hex(), host))
    return records


def _answering(same: bool, shown: list[str]) -> Callable[[str], Awaitable[bool]]:
    async def confirm(code: str) -> bool:
        shown.append(code)
        return same

    return confirm


async def _pair(port: int, confirm: Callable[[str], Awaitable[bool]]) -> Pairing:
    async with await Connection.open("127.0.0.1", port) as connection:
        return await pairing.pair(
            connection, "laptop", confirm, address="127.0.0.1", name="simulator"
        )


def test_both_sides_show_the_same_code_and_keep_the_same_pairing(
    simulator_process: subprocess.Popen[str], simulator_port: int, simulator_state: Path
) -> None:
    shown: list[str] = []

    paired = asyncio.run(_pair(simulator_port, _answering(True, shown)))

    assert simulator_process.stdout is not None
    console_line = simulator_process.stdout.readline()
    assert console_line.startswith('pairing with "laptop", code ')
    console_code = console_line.removeprefix('pairing with "laptop", code ')[:6]
    assert shown == [f"{console_code[:3]} {console_code[3:]}"]
    assert _console_records(simulator_state) == [(paired.pairing_id, paired.key, "laptop")]
    console_id = (simulator_state / "sd" / "3ds" / "rc3ds" / "console.id").read_bytes()
    assert paired.console_id == console_id.hex()
    assert (paired.address, paired.name) == ("127.0.0.1", "simulator")


def test_pairing_twice_keeps_one_console_id_and_two_keys(
    simulator_port: int, simulator_state: Path
) -> None:
    first = asyncio.run(_pair(simulator_port, _answering(True, [])))
    second = asyncio.run(_pair(simulator_port, _answering(True, [])))

    assert first.console_id == second.console_id
    assert first.key != second.key
    assert [record[0] for record in _console_records(simulator_state)] == [
        first.pairing_id,
        second.pairing_id,
    ]


def test_a_new_pairing_opens_a_session_while_the_console_keeps_running(
    simulator_port: int, tmp_path: Path
) -> None:
    store = PairingStore(tmp_path / "pairings.json")
    store.keep(asyncio.run(_pair(simulator_port, _answering(True, []))))

    async def ping() -> int:
        async with await session.connect("127.0.0.1", simulator_port, "laptop", store) as sealed:
            return (await sealed.request(PingRequest(token=9), PingResponse)).token

    assert asyncio.run(ping()) == 9


@pytest.mark.parametrize("simulator_pairing", ["decline"])
def test_a_console_that_declines_keeps_nothing(simulator_port: int, simulator_state: Path) -> None:
    with pytest.raises(PairingError, match="declined"):
        asyncio.run(_pair(simulator_port, _answering(True, [])))

    assert not (simulator_state / "sd" / "3ds" / "rc3ds" / "pairings").exists()


@pytest.mark.parametrize("simulator_pairing", ["wait"])
def test_codes_that_differ_on_the_host_end_the_pairing(
    simulator_port: int, simulator_state: Path
) -> None:
    with pytest.raises(PairingError, match="codes differ"):
        asyncio.run(_pair(simulator_port, _answering(False, [])))

    assert not (simulator_state / "sd" / "3ds" / "rc3ds" / "pairings").exists()
    asyncio.run(_pair_begin(simulator_port))


async def _pair_begin(port: int) -> PairBeginResponse:
    """The console is free to pair again once the host has gone."""
    async with await Connection.open("127.0.0.1", port) as connection:
        return await connection.request(
            PairBeginRequest("laptop", pairing.commitment(bytes(32))), PairBeginResponse
        )


def test_a_commitment_of_the_wrong_size_is_refused(simulator_port: int) -> None:
    async def begin() -> None:
        async with await Connection.open("127.0.0.1", simulator_port) as connection:
            await connection.request(PairBeginRequest("laptop", bytes(31)), PairBeginResponse)

    with pytest.raises(RemoteError) as raised:
        asyncio.run(begin())
    assert raised.value.code is ErrorCode.INVALID_ARGUMENT


def test_the_cli_pairs_lists_and_forgets(
    simulator_port: int,
    simulator_state: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))

    assert cli.main(["--host", f"127.0.0.1:{simulator_port}", "pair", "--name", "desk"]) == 0

    store = PairingStore()
    (paired,) = store.load().values()
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert _console_records(simulator_state) == [(paired.pairing_id, paired.key, "desk")]
    output = capsys.readouterr().out
    assert f"paired with console {paired.console_id}" in output

    assert cli.main(["pairings"]) == 0
    assert paired.console_id in capsys.readouterr().out
    assert cli.main(["unpair", paired.console_id[:6]]) == 0
    assert "forgot 127.0.0.1" in capsys.readouterr().out
    assert store.load() == {}


def test_the_cli_keeps_nothing_when_the_person_says_no(
    simulator_port: int,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))

    assert cli.main(["--host", f"127.0.0.1:{simulator_port}", "pair"]) == 1

    assert "codes differ" in capsys.readouterr().err
    assert PairingStore().load() == {}


def test_unpair_needs_an_id_that_names_one_console(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))

    assert cli.main(["unpair"]) == 1
    assert "--all" in capsys.readouterr().err
    assert cli.main(["unpair", "ab"]) == 1
    assert "no paired console" in capsys.readouterr().err
    assert cli.main(["pairings"]) == 0
    assert "no console is paired" in capsys.readouterr().out

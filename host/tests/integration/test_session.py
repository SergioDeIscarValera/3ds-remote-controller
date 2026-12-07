"""The console serves nothing but pairing until a paired host proves its key."""

import dataclasses
from pathlib import Path

import pytest

from rc3ds import cli, session
from rc3ds.agent import Agent
from rc3ds.connection import Connection, RemoteError
from rc3ds.pairing import Pairing, PairingStore
from rc3ds.probe import Probe
from rc3ds.protocol.messages import ErrorCode, PingRequest, PingResponse
from rc3ds.session import NotPairedError


async def test_a_paired_host_is_served_once_its_session_is_sealed(simulator_port: int) -> None:
    async with await session.connect("127.0.0.1", simulator_port, "test") as connection:
        assert connection.sealed
        assert (await connection.request(PingRequest(token=7), PingResponse)).token == 7


@pytest.mark.parametrize("port", ["simulator_port", "probe_port"])
async def test_a_connection_without_a_session_is_refused_as_not_paired(
    port: str, request: pytest.FixtureRequest
) -> None:
    async with await Connection.open("127.0.0.1", request.getfixturevalue(port)) as connection:
        await connection.hello("test")
        with pytest.raises(RemoteError) as refused:
            await connection.request(PingRequest(token=1), PingResponse)

    assert refused.value.code is ErrorCode.NOT_PAIRED


async def test_a_game_that_links_the_probe_holds_sessions_too(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "test") as connection:
        assert (await Probe(connection).hello()).console_id.hex() == (
            PairingStore().load().popitem()[0]
        )


async def test_a_host_with_no_pairing_is_told_to_pair(simulator_port: int, tmp_path: Path) -> None:
    with pytest.raises(NotPairedError, match=r"not paired with console 5e5510ed.*rc3ds pair"):
        await session.connect("127.0.0.1", simulator_port, "test", PairingStore(tmp_path / "none"))


async def test_a_host_the_console_forgot_is_told_to_pair_again(
    simulator_port: int, simulator_state: Path
) -> None:
    (simulator_state / "sd" / "3ds" / "rc3ds" / "pairings").unlink()

    with pytest.raises(NotPairedError, match="no longer knows this host"):
        await session.connect("127.0.0.1", simulator_port, "test")


async def test_a_device_that_cannot_prove_the_key_is_not_trusted(
    simulator_port: int, paired_host: Pairing, tmp_path: Path
) -> None:
    store = PairingStore(tmp_path / "pairings.json")
    store.keep(dataclasses.replace(paired_host, key="00" * 32))

    with pytest.raises(NotPairedError, match="could not prove the key"):
        await session.connect("127.0.0.1", simulator_port, "test", store)


async def test_the_console_serves_a_new_session_after_a_refused_one(
    simulator_port: int, tmp_path: Path
) -> None:
    with pytest.raises(NotPairedError):
        await session.connect("127.0.0.1", simulator_port, "test", PairingStore(tmp_path / "none"))

    async with await session.connect("127.0.0.1", simulator_port, "test") as connection:
        assert await Agent(connection).device_info()


def test_the_cli_tells_an_unpaired_host_to_pair(
    simulator_port: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))

    assert cli.main(["--host", f"127.0.0.1:{simulator_port}", "info"]) == 1

    assert "rc3ds: this host is not paired with console 5e5510ed" in capsys.readouterr().err

import threading
import time
import urllib.request
from pathlib import Path

import pytest

from rc3ds import cli, discovery
from rc3ds.discovery import Console
from rc3ds.protocol.messages import Role
from tests.test_cia import TITLE_ID, build_cia


def run(port: int, *arguments: str) -> int:
    return cli.main(["--host", f"127.0.0.1:{port}", *arguments])


def events(state: Path) -> list[str]:
    return (state / "events.log").read_text().splitlines()


def test_info_prints_the_device_state(
    simulator_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(simulator_port, "info") == 0

    output = capsys.readouterr().out
    assert "model    3DS XL" in output
    assert "luma     13.4.0" in output
    assert "battery  77%" in output
    assert "sd free  4.0 of 8.0 GiB" in output


def test_install_sends_the_file_and_names_its_title(
    simulator_port: int, simulator_state: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    title = tmp_path / "game.cia"
    title.write_bytes(build_cia())

    assert run(simulator_port, "install", str(title)) == 0

    assert (simulator_state / "installed.cia").read_bytes() == title.read_bytes()
    assert f"installed game.cia as {TITLE_ID:016X}" in capsys.readouterr().out
    assert events(simulator_state) == [f"install {title.stat().st_size}"]


def test_installing_the_agent_updates_it_and_skips_the_launch(
    simulator_port: int, simulator_state: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    agent = tmp_path / "rc3ds-agent.cia"
    agent.write_bytes(build_cia(0x000400000F3D5A00))

    assert run(simulator_port, "install", str(agent), "--launch") == 0

    assert "the agent updated itself: build 0 answered after" in capsys.readouterr().out
    assert events(simulator_state) == [
        f"install {agent.stat().st_size}",
        "launch 000400000f3d5a00",
    ]


def test_install_with_launch_starts_the_title(
    simulator_port: int, simulator_state: Path, tmp_path: Path
) -> None:
    title = tmp_path / "game.cia"
    title.write_bytes(build_cia())

    assert run(simulator_port, "install", str(title), "--launch") == 0

    assert events(simulator_state)[-1] == f"launch {TITLE_ID:016x}"


def test_a_title_that_is_not_installed_is_not_launched(
    simulator_port: int, simulator_state: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(simulator_port, "launch", f"{0:016X}") == 1

    assert "could not launch the title: is it installed?" in capsys.readouterr().err
    assert not (simulator_state / "events.log").exists()


def test_install_and_launch_can_hold_the_game_at_its_first_frame(
    simulator_port: int, simulator_state: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    title = tmp_path / "game.cia"
    title.write_bytes(build_cia())

    assert run(simulator_port, "install", str(title), "--launch", "--paused") == 0
    assert run(simulator_port, "launch", f"{TITLE_ID:016X}", "--paused") == 0

    assert events(simulator_state)[-2:] == [f"launch {TITLE_ID:016x} paused"] * 2
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"launched {TITLE_ID:016X}, held at its first frame"
    )


def test_launch_and_delete_take_a_hexadecimal_title_id(
    simulator_port: int, simulator_state: Path
) -> None:
    assert run(simulator_port, "launch", "000400000F3D5000") == 0
    assert run(simulator_port, "delete", "000400000f3d5100") == 0

    assert events(simulator_state) == ["launch 000400000f3d5000", "delete 000400000f3d5100"]


def test_a_refusal_from_the_device_is_reported_and_fails(
    simulator_port: int, simulator_state: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (simulator_state / "refuse-install").touch()
    title = tmp_path / "game.cia"
    title.write_bytes(build_cia())

    assert run(simulator_port, "install", str(title)) == 1

    message = capsys.readouterr().err
    assert "operation_failed" in message
    assert "0xC8E083FC" in message


def test_a_file_that_is_not_a_cia_is_refused_before_sending(
    simulator_port: int, simulator_state: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    not_a_title = tmp_path / "notes.txt"
    not_a_title.write_bytes(b"x" * 0x3000)

    assert run(simulator_port, "install", str(not_a_title)) == 1

    assert "not a CIA" in capsys.readouterr().err
    assert not (simulator_state / "events.log").exists()


def test_push_copies_a_file_to_the_card(
    simulator_port: int, simulator_state: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    local = tmp_path / "notes.txt"
    local.write_bytes(b"remember the milk")

    assert run(simulator_port, "push", str(local), "/3ds/") == 0
    assert run(simulator_port, "push", str(local), "/renamed.txt") == 0

    assert (simulator_state / "sd" / "3ds" / "notes.txt").read_bytes() == b"remember the milk"
    assert (simulator_state / "sd" / "renamed.txt").read_bytes() == b"remember the milk"
    assert "pushed notes.txt to /3ds/notes.txt: 17 bytes in" in capsys.readouterr().out


def test_pull_copies_a_file_from_the_card(
    simulator_port: int, simulator_state: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (simulator_state / "sd" / "log.txt").write_bytes(b"frame 1")
    renamed = tmp_path / "copy.txt"

    assert run(simulator_port, "pull", "/log.txt", str(tmp_path)) == 0
    assert run(simulator_port, "pull", "/log.txt", str(renamed)) == 0

    assert (tmp_path / "log.txt").read_bytes() == b"frame 1"
    assert renamed.read_bytes() == b"frame 1"
    assert f"pulled /log.txt to {tmp_path / 'log.txt'}: 7 bytes in" in capsys.readouterr().out


def test_ls_lists_directories_first_then_files_with_their_sizes(
    simulator_port: int, simulator_state: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sd = simulator_state / "sd"
    (sd / "b.bin").write_bytes(b"x" * 1234)
    (sd / "Nintendo 3DS").mkdir()
    (sd / "a.txt").touch()

    assert run(simulator_port, "ls") == 0

    assert capsys.readouterr().out.splitlines() == [
        "            3ds/",
        "            Nintendo 3DS/",
        "         0  a.txt",
        "      1234  b.bin",
    ]


def test_mkdir_and_rm_change_the_card(
    simulator_port: int, simulator_state: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sd = simulator_state / "sd"
    (sd / "old.bin").touch()

    assert run(simulator_port, "mkdir", "/saves") == 0
    assert run(simulator_port, "rm", "/old.bin") == 0

    assert sorted(path.name for path in sd.iterdir()) == ["3ds", "saves"]
    assert (sd / "saves").is_dir()
    assert capsys.readouterr().out.splitlines() == ["created /saves", "deleted /old.bin"]


def test_a_missing_file_on_the_card_fails_without_a_local_file(
    simulator_port: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    downloads = tmp_path / "downloads"
    downloads.mkdir()

    assert run(simulator_port, "pull", "/nothing.bin", str(downloads)) == 1

    assert "operation_failed" in capsys.readouterr().err
    assert list(downloads.iterdir()) == []


def test_an_unreachable_console_fails_with_a_message(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--host", "127.0.0.1:1", "info"]) == 1

    assert capsys.readouterr().err.startswith("rc3ds: ")


def test_a_malformed_address_fails_before_connecting(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--host", "127.0.0.1:port", "info"]) == 1

    assert "does not end in a port" in capsys.readouterr().err


def console(name: str, port: int, address: str = "127.0.0.1") -> Console:
    return Console(address, port, Role.AGENT, 95, 0x000400000F3D5A00, name)


def pretend_the_network_holds(monkeypatch: pytest.MonkeyPatch, *consoles: Console) -> None:
    async def fake_discover(timeout: float = 0, **options: object) -> list[Console]:
        return list(consoles)

    monkeypatch.delenv(cli.HOST_VARIABLE, raising=False)
    monkeypatch.setattr(discovery, "discover", fake_discover)


def test_without_an_address_the_discovered_console_is_used(
    simulator_port: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pretend_the_network_holds(monkeypatch, console("simulator", simulator_port))

    assert cli.main(["info"]) == 0

    captured = capsys.readouterr()
    assert "model    3DS XL" in captured.out
    assert "using 'simulator' at 127.0.0.1" in captured.err


def test_without_an_address_and_no_console_around_it_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pretend_the_network_holds(monkeypatch)

    assert cli.main(["info"]) == 1

    assert "no console found on the local network" in capsys.readouterr().err


def test_discover_lists_every_console(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pretend_the_network_holds(
        monkeypatch, console("Sergio", 33300, "192.168.1.64"), console("kitchen", 33300, "10.0.0.9")
    )

    assert cli.main(["discover"]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "192.168.1.64:33300  Sergio  agent build 95, title 000400000F3D5A00",
        "10.0.0.9:33300  kitchen  agent build 95, title 000400000F3D5A00",
    ]


def test_discover_with_nothing_found_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pretend_the_network_holds(monkeypatch)

    assert cli.main(["discover"]) == 1

    assert "no console answered" in capsys.readouterr().err


def test_bootstrap_serves_the_cia_behind_a_qr_code_until_it_is_downloaded(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    title = tmp_path / "agent.cia"
    title.write_bytes(build_cia())
    image = tmp_path / "qr.png"
    exit_codes: list[int] = []
    arguments = [
        "bootstrap",
        str(title),
        "--address",
        "127.0.0.1",
        "--port",
        "0",
        "--qr",
        str(image),
    ]
    serving = threading.Thread(target=lambda: exit_codes.append(cli.main(arguments)))
    serving.start()

    output = ""
    deadline = time.monotonic() + 10
    while "http://" not in output and time.monotonic() < deadline:
        time.sleep(0.05)
        output += capsys.readouterr().out
    url = output.split(" at ", 1)[1].split()[0]
    with urllib.request.urlopen(url, timeout=5) as response:
        assert response.read() == title.read_bytes()
    serving.join(timeout=10)
    output += capsys.readouterr().out

    assert exit_codes == [0]
    assert f"({TITLE_ID:016X})" in output
    assert "127.0.0.1 downloaded agent.cia" in output
    assert image.read_bytes().startswith(b"\x89PNG")


def test_bootstrap_gives_up_after_its_timeout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    title = tmp_path / "agent.cia"
    title.write_bytes(build_cia())

    arguments = [
        "bootstrap",
        str(title),
        "--address",
        "127.0.0.1",
        "--port",
        "0",
        "--timeout",
        "0.2",
    ]
    assert cli.main(arguments) == 1

    assert "nobody downloaded agent.cia in 0.2 s" in capsys.readouterr().err


def test_bootstrap_refuses_a_file_that_is_not_a_cia(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    notes = tmp_path / "notes.txt"
    notes.write_bytes(b"x" * 0x3000)

    assert cli.main(["bootstrap", str(notes), "--address", "127.0.0.1", "--port", "0"]) == 1

    assert "not a CIA" in capsys.readouterr().err

import pytest

from rc3ds import discovery, target
from rc3ds.discovery import Console
from rc3ds.protocol.messages import DEFAULT_PORT, Role
from rc3ds.target import Target, TargetError, locate, parse_host


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("192.168.1.64", Target("192.168.1.64", DEFAULT_PORT)),
        ("192.168.1.64:17500", Target("192.168.1.64", 17500)),
        ("3ds.local:1", Target("3ds.local", 1)),
        ("::1", Target("::1", DEFAULT_PORT)),
        ("fe80::1%wlan0", Target("fe80::1%wlan0", DEFAULT_PORT)),
        ("[::1]", Target("::1", DEFAULT_PORT)),
        ("[::1]:65535", Target("::1", 65535)),
    ],
)
def test_an_address_may_carry_a_port(text: str, expected: Target) -> None:
    assert parse_host(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        ":33300",
        "[]:1",
        "host:",
        "host:port",
        "host:0",
        "host:65536",
        "host:-1",
        "host: 1",
        "[::1",
        "[::1]33300",
        "[::1]:",
        "host:٣",
    ],
)
def test_a_malformed_address_is_refused(text: str) -> None:
    with pytest.raises(TargetError):
        parse_host(text)


async def test_a_given_host_wins_over_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(target.HOST_VARIABLE, "10.0.0.1")

    assert await locate("10.0.0.2:5") == Target("10.0.0.2", 5)
    assert await locate() == Target("10.0.0.1", DEFAULT_PORT)


async def test_without_an_address_the_first_console_discovered_is_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_discover(timeout: float = 0, **options: object) -> list[Console]:
        assert options == {"first_only": True}
        return [Console("10.0.0.9", 4000, Role.AGENT, 1, 0, "kitchen")]

    monkeypatch.delenv(target.HOST_VARIABLE, raising=False)
    monkeypatch.setattr(discovery, "discover", fake_discover)

    assert await locate() == Target("10.0.0.9", 4000, "kitchen")


async def test_without_an_address_or_a_console_around_it_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_discover(timeout: float = 0, **options: object) -> list[Console]:
        return []

    monkeypatch.delenv(target.HOST_VARIABLE, raising=False)
    monkeypatch.setattr(discovery, "discover", fake_discover)

    with pytest.raises(TargetError, match="no console found"):
        await locate()

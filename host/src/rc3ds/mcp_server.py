"""MCP server that lets AI agents drive a 3DS: the resident agent, and the game once it runs."""

from __future__ import annotations

import asyncio
import codecs
import posixpath
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import TextContent, ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from rc3ds import (
    blame,
    burst,
    cia,
    crash,
    deploy,
    discovery,
    film,
    gdb_script,
    metrics,
    movie,
    pairing,
    profile_report,
    profiler,
    recording,
    reload,
    runner,
    running_code,
    scenario,
    screens,
    session,
    state,
    symbols,
    target,
    usage,
)
from rc3ds.agent import Agent
from rc3ds.blame import BlameError
from rc3ds.builds import keep_build
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.debugger import Debugger
from rc3ds.deploy import CANNOT_START_OVER
from rc3ds.device import luma_version, model_name
from rc3ds.gdb_script import GdbScriptError
from rc3ds.input import MAX_STEPS, InputSyntaxError, describe_steps, parse_steps
from rc3ds.probe import (
    HELD_INPUT,
    MOST_FRAMES_A_STEP,
    NO_GAME_RUNS,
    FrameStalledError,
    InputStalledError,
    Probe,
)
from rc3ds.profiler import ProfileError
from rc3ds.program import DebuggerError
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import EntryKind, HelloResponse, MemoryStatusResponse, Role
from rc3ds.radio import Vigil
from rc3ds.recording import DEFAULT_INTERVAL, DEFAULT_ROOM, MEBIBYTE, RecordingError
from rc3ds.reload import Reloader
from rc3ds.screenshot import Mirror, Screen
from rc3ds.sd_card import SdCard, TransferError
from rc3ds.target import TargetError
from rc3ds.toolchain import ToolchainError
from rc3ds.turns import turn
from rc3ds.variables import VariableError, Variables

CLIENT_NAME = "rc3ds-mcp"
LOG_LIMIT = 256 * 1024
METRICS_MAX_SECONDS = 15.0
MOST_COMMANDS = 100
MOST_DEBUG_SECONDS = 300.0
_BEYOND_THE_LAST_FRAME = 0xFFFFFFFF
_between_calls = Vigil(seconds=60)
"""An agent takes some seconds to think of its next call."""
_mirrors: defaultdict[str, Mirror] = defaultdict(Mirror)
"""By the address of the console: most of what it shows is there from one screenshot to the next."""
INSTRUCTIONS = """\
Drives a Nintendo 3DS that runs the RC3DS Agent app, over the local network.
Consoles are found automatically; pass host only to choose among several.
Build a .cia on this machine, then install_title with launch=true to run it.
Files live on the SD card under absolute paths such as /3ds/game/log.txt.
Other projects may use the same console: others, in discover_consoles, tells who does.
reserve_console before a long test keeps them from changing what it runs.
A console that cannot be found usually has the agent app closed or is asleep.
take_screenshot shows the agent's screens when no game runs.

A game built with the rc3ds probe answers in the agent's place while it runs:
launch it with wait_for_game=true, then read_game_log, take_screenshot,
play_input and crash_report work on it, and stop_game returns to the agent.
A game that crashes waits 30 s for crash_report, then returns on its own.
game_metrics times its frames, CPU and GPU, reads its memory, and checks budgets.
game_state reads the values the game watches through rc3ds_game.h. step_frames
pauses the game, steps it frame by frame and resumes it; input played while it
holds lands on the frames it steps, the same way on every run. run_test runs
scenario files, TOML tests of steps that drive the game and check it.

After a change to the code, build it and call reload_game: the new functions go
into the running game between two frames, in a fraction of a second, and its
state stays. It works on a crashed game too, which then goes on. run_game has
the new build start from its beginning instead, nearly as fast. Only a first
run needs install_title. read_variables and set_variable reach any variable of
the game by its name in the source.

record_game keeps what the game goes through, so that a bug need not be made to
happen again: rewind_game takes the game back, also out of a crash, to a frame or
to the one that last changed a variable, and replay_game or step_frames run the
same frames again with the same input. show_frames puts several frames in one image, to see
how things move, and film_game makes a video of them. A reload_game in between shows whether a
fix holds. profile_game times the functions of the frames to come, or of a recorded
one: at="slowest" shows what made the worst frame slow. blame_variable names the
line of the source that last changed a variable, which finds who broke it. burst_frames
shows a flicker as the player sees it, without a recording. debug_game
runs GDB commands on the game, which go backwards too: from a crash, "watch pointer" and
"reverse-continue" stop where the pointer was last set."""

_REFUSED = (
    *CANNOT_START_OVER,
    VariableError,
    RecordingError,
    movie.MovieError,
    ProfileError,
    BlameError,
    DebuggerError,
    GdbScriptError,
    ToolchainError,
)

Host = Annotated[
    str | None,
    Field(
        description="console address, optionally with :port; "
        f"omit to use ${target.HOST_VARIABLE} or the first console discovered"
    ),
]
SdPath = Annotated[
    str,
    Field(description="absolute SD card path, such as /3ds/game/log.txt", pattern=r"^/"),
]
Steps = Annotated[
    list[str],
    Field(
        min_length=1,
        max_length=MAX_STEPS,
        description=(
            "each step is PART+PART...[:FRAMES]: a button (a b x y l r zl zr start select "
            "up down left right), wait, touch=X,Y (0..319, 0..239) or circle=X,Y "
            "(-156..156), held for FRAMES calls to hidScanInput, 1 by default; buttons "
            "missing from the next step are released, so pressing one twice needs a wait "
            'between: ["a", "wait", "a"]'
        ),
    ),
]
Paused = Annotated[
    bool,
    Field(
        description="hold the game at the start of its first frame, so a test starts from "
        "frame 0; only for games built with the probe"
    ),
]
WaitForGame = Annotated[
    bool,
    Field(
        description="once launched, wait until the game's probe answers; "
        "only for games built with the probe"
    ),
]
TitleId = Annotated[
    str,
    Field(
        description="title id in hexadecimal, such as 000400000F3D5A00",
        pattern=r"^(0x)?[0-9A-Fa-f]{1,16}$",
    ),
]


NewBuild = Annotated[
    str, Field(description="the game's new ELF on this machine, with its .cia beside it")
]


Others = Annotated[
    list[str], Field(description="who has reserved the console, and which projects used it lately")
]


class ConsoleCard(BaseModel):
    model_config = ConfigDict(frozen=True)

    address: str
    port: int
    name: str
    role: str
    build: int
    title_id: str
    others: Others


class ConsoleInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    address: str
    agent_build: int
    agent_title_id: str
    model: str
    system_version: str
    luma_version: str
    battery_percent: int
    charging: bool
    wifi_strength: int
    sd_free_bytes: int
    sd_total_bytes: int
    others: Others


class InstallResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    title_id: str
    size_bytes: int
    seconds: float
    write_ms: int
    finish_ms: int
    launched: bool
    agent_restarted_as_build: int | None = Field(
        default=None,
        description="set when the CIA was the agent itself: the build that answered after it "
        "started again",
    )


class FileTransfer(BaseModel):
    model_config = ConfigDict(frozen=True)

    local_path: str
    sd_path: str
    size_bytes: int
    seconds: float


class GameLog(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str
    next_cursor: int
    lost_bytes: int


class CrashSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    crashed: bool
    kind: str | None
    message: str
    report: str


class TimeSpread(BaseModel):
    model_config = ConfigDict(frozen=True)

    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float


class LongFrame(BaseModel):
    model_config = ConfigDict(frozen=True)

    number: int
    frame_ms: float
    cpu_ms: float
    gpu_ms: float


class BudgetResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    budget: str
    held: bool
    measured: str


class GameMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    frames: int
    seconds: float
    fps: float
    late_frames: int
    held_frames: int
    frame: TimeSpread | None
    cpu: TimeSpread | None
    gpu: TimeSpread | None
    longest: list[LongFrame]
    heap_used_bytes: int
    heap_size_bytes: int
    linear_free_bytes: int
    linear_size_bytes: int
    vram_free_bytes: int
    budgets: list[BudgetResult]
    all_budgets_held: bool
    crash: str | None


class GameState(BaseModel):
    model_config = ConfigDict(frozen=True)

    frame: int
    values: dict[str, bool | int | float | str]
    crash: str | None


class FrameStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    frame: int
    held: bool


class ScenarioResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    file: str
    passed: bool
    seconds: float
    failed_step: int | None
    failed_action: str | None
    reason: str | None
    crash: str | None
    screenshot: str | None
    last_output: str
    notes: list[str]


class TestRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    passed: int
    failed: int
    seconds: float
    scenarios: list[ScenarioResult]


class DirectoryItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    kind: Literal["file", "directory"]
    size_bytes: int


server: MCPServer[Any] = MCPServer(
    "rc3ds", instructions=INSTRUCTIONS, version=version("rc3ds"), subscriptions=False
)


def _hex(title_id: int) -> str:
    return f"{title_id:016X}"


@asynccontextmanager
async def _connection(host: str | None) -> AsyncIterator[tuple[str, Connection]]:
    try:
        console = await target.locate(host)
    except TargetError as error:
        raise ToolError(str(error)) from error
    try:
        async with await session.connect(console.address, console.port, CLIENT_NAME) as connection:
            yield console.address, connection
        _between_calls.begin(console.address)
    except (
        pairing.PairingError,
        RemoteError,
        ConnectionLostError,
        ProtocolError,
        TransferError,
        InputStalledError,
        FrameStalledError,
        symbols.SymbolsError,
        OSError,
    ) as error:
        raise ToolError(f"{console.address}: {error or type(error).__name__}") from error


@asynccontextmanager
async def _agent(host: str | None) -> AsyncIterator[tuple[str, Agent]]:
    async with _connection(host) as (address, connection):
        agent = Agent(connection, client_name=CLIENT_NAME)
        hello = connection.greeting or await agent.hello()
        if hello.role is not Role.AGENT:
            raise ToolError(
                f"{address} runs the game {hello.title_id:016X}, not the agent; stop_game ends it"
            )
        yield address, agent


@asynccontextmanager
async def _card(host: str | None) -> AsyncIterator[SdCard]:
    """The SD card, through the agent or through the running game."""
    async with _connection(host) as (_, connection):
        yield SdCard(connection)


@asynccontextmanager
async def _probe(host: str | None) -> AsyncIterator[tuple[str, Probe, HelloResponse]]:
    async with _connection(host) as (address, connection):
        probe = Probe(connection, client_name=CLIENT_NAME)
        hello = connection.greeting or await probe.hello()
        if hello.role is not Role.PROBE:
            raise ToolError(
                f"{address} runs the agent, not a game built with the probe; "
                "launch one with wait_for_game=true first"
            )
        yield address, probe, hello


@asynccontextmanager
async def _game(host: str | None) -> AsyncIterator[tuple[Probe, HelloResponse]]:
    """The running game, for the tools that work on the code and variables of its build."""
    async with _probe(host) as (_, probe, hello):
        try:
            yield probe, hello
        except _REFUSED as error:
            raise ToolError(str(error)) from error


async def _wait_for(address: str, role: Role, title_id: int | None = None) -> str:
    started = time.monotonic()
    console = await discovery.wait_for(address, role, title_id=title_id)
    if console is None:
        raise ToolError(
            f"no {role.name.lower()} answered at {address} in {discovery.RETURN_TIMEOUT:g} s"
        )
    elapsed = time.monotonic() - started
    return f"{role.name.lower()} build {console.build} answered after {elapsed:.1f} s"


@asynccontextmanager
async def _progress(ctx: Context) -> AsyncIterator[Callable[[int, int], None]]:
    """Forwards transfer progress to the client without holding the transfer back."""
    reports: set[asyncio.Task[None]] = set()

    def report(done: int, total: int) -> None:
        progress: Coroutine[Any, Any, None] = ctx.report_progress(done, total)
        reports.add(asyncio.ensure_future(progress))

    try:
        yield report
    finally:
        await asyncio.gather(*reports, return_exceptions=True)


@server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
async def discover_consoles(
    timeout: Annotated[float, Field(gt=0, le=30, description="seconds to listen")] = (
        discovery.DEFAULT_TIMEOUT
    ),
) -> list[ConsoleCard]:
    """List the consoles running the agent on the local network."""
    return [
        ConsoleCard(
            address=console.address,
            port=console.port,
            name=console.name,
            role=console.role.name.lower(),
            build=console.build,
            title_id=_hex(console.title_id),
            others=usage.known(console.address, console.port),
        )
        for console in await discovery.discover(timeout)
    ]


@server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
async def console_info(host: Host = None) -> ConsoleInfo:
    """Report the console model, firmware, battery, Wi-Fi, SD space and agent build."""
    async with _agent(host) as (address, agent):
        hello = await agent.hello()
        info = await agent.device_info()
        others = usage.Ledger(hello.console_id.hex()).lines(usage.whoami())
    return ConsoleInfo(
        address=address,
        agent_build=hello.build,
        agent_title_id=_hex(hello.title_id),
        model=model_name(info.model),
        system_version=info.system_version,
        luma_version=luma_version(info.luma_version),
        battery_percent=info.battery_percent,
        charging=bool(info.is_charging),
        wifi_strength=info.wifi_strength,
        sd_free_bytes=info.sd_free_bytes,
        sd_total_bytes=info.sd_total_bytes,
        others=others,
    )


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True))
async def reserve_console(
    minutes: Annotated[
        float, Field(gt=0, le=usage.MOST_MINUTES, description="for how long")
    ] = usage.DEFAULT_MINUTES,
    purpose: Annotated[str, Field(description="what for, told to the others")] = "",
    host: Host = None,
) -> str:
    """Keep the console for this project: others can look at it, but not change what it runs.
    Again, it starts the time anew."""
    async with _connection(host) as (_, connection):
        hello = connection.greeting or await connection.hello(CLIENT_NAME)
        ledger = usage.Ledger(hello.console_id.hex())
        me = usage.whoami()
        made = ledger.reserve(me, minutes, purpose)
        return ". ".join([f"The console is {made}", *(str(use) for use in ledger.uses(but=me))])


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True))
async def release_console(host: Host = None) -> str:
    """Give back the console that reserve_console kept, once the work on it is done."""
    async with _connection(host) as (_, connection):
        hello = connection.greeting or await connection.hello(CLIENT_NAME)
        ended = usage.Ledger(hello.console_id.hex()).release(usage.whoami())
    return "nothing was reserved" if ended is None else f"released: it was {ended}"


@server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True))
async def install_title(
    cia_path: Annotated[str, Field(description="path of a .cia file on this machine")],
    ctx: Context,
    launch: Annotated[bool, Field(description="start the title once installed")] = False,
    paused: Paused = False,
    wait_for_game: WaitForGame = False,
    host: Host = None,
) -> InstallResult:
    """Install a CIA on the console, replacing any installed title with the same id."""
    try:
        data = Path(cia_path).expanduser().read_bytes()
        identifier = cia.title_id(data)
    except (OSError, cia.CiaError) as error:
        raise ToolError(f"{cia_path}: {error}") from error

    async with _progress(ctx) as report, _agent(host) as (address, agent):
        installed = await agent.install(data, report, title_id=identifier)
        keep_build(Path(cia_path).expanduser(), identifier)
        launch = launch and installed.restarted_build is None
        if launch:
            await agent.launch(identifier, paused=paused)
    if launch and wait_for_game:
        await _wait_for(address, Role.PROBE, identifier)
    return InstallResult(
        title_id=_hex(identifier),
        size_bytes=installed.size,
        seconds=round(installed.elapsed_seconds, 2),
        write_ms=installed.write_ms,
        finish_ms=installed.finish_ms,
        launched=launch,
        agent_restarted_as_build=installed.restarted_build,
    )


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
async def launch_title(
    title_id: TitleId,
    paused: Paused = False,
    wait_for_game: WaitForGame = False,
    host: Host = None,
) -> str:
    """Start an installed title. The agent closes; it returns when the game ends."""
    identifier = int(title_id, 16)
    async with _agent(host) as (address, agent):
        await agent.launch(identifier, paused=paused)
    launched = f"launched {identifier:016X}{', held at its first frame' if paused else ''}"
    if not wait_for_game:
        return launched
    return f"{launched}; {await _wait_for(address, Role.PROBE, identifier)}"


@server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False))
async def delete_title(title_id: TitleId, host: Host = None) -> str:
    """Delete an installed title from the SD card."""
    async with _agent(host) as (_, agent):
        await agent.delete(int(title_id, 16))
    return f"deleted {int(title_id, 16):016X}"


@server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True))
async def push_file(
    local_path: Annotated[str, Field(description="path of a file on this machine")],
    sd_path: Annotated[
        str,
        Field(
            description="absolute SD card path; one ending in / keeps the file name",
            pattern=r"^/",
        ),
    ],
    ctx: Context,
    host: Host = None,
) -> FileTransfer:
    """Copy a file from this machine to the SD card, replacing any file at that path."""
    source = Path(local_path).expanduser()
    try:
        data = source.read_bytes()
    except OSError as error:
        raise ToolError(f"{local_path}: {error}") from error
    destination = sd_path + source.name if sd_path.endswith("/") else sd_path

    started = time.monotonic()
    async with _progress(ctx) as report, _card(host) as card:
        await card.write_file(destination, data, report)
    return FileTransfer(
        local_path=str(source),
        sd_path=destination,
        size_bytes=len(data),
        seconds=round(time.monotonic() - started, 2),
    )


@server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True))
async def pull_file(
    sd_path: SdPath,
    local_path: Annotated[
        str,
        Field(description="file on this machine to write, or a directory to write it into"),
    ],
    ctx: Context,
    host: Host = None,
) -> FileTransfer:
    """Copy a file from the SD card to this machine, replacing any local file at that path."""
    destination = Path(local_path).expanduser()
    if destination.is_dir():
        destination /= posixpath.basename(sd_path)

    started = time.monotonic()
    async with _progress(ctx) as report, _card(host) as card:
        data = await card.read_file(sd_path, report)
    try:
        destination.write_bytes(data)
    except OSError as error:
        raise ToolError(f"{destination}: {error}") from error
    return FileTransfer(
        local_path=str(destination),
        sd_path=sd_path,
        size_bytes=len(data),
        seconds=round(time.monotonic() - started, 2),
    )


@server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
async def list_directory(sd_path: SdPath = "/", host: Host = None) -> list[DirectoryItem]:
    """List a directory on the SD card, sorted by name; directories have size 0."""
    async with _card(host) as card:
        entries = await card.list_directory(sd_path)
    return [
        DirectoryItem(
            name=entry.name,
            kind="directory" if entry.kind is EntryKind.DIRECTORY else "file",
            size_bytes=entry.size,
        )
        for entry in sorted(entries, key=lambda entry: entry.name.casefold())
    ]


@server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False))
async def delete_path(sd_path: SdPath, host: Host = None) -> str:
    """Delete a file or an empty directory on the SD card."""
    async with _card(host) as card:
        await card.delete_path(sd_path)
    return f"deleted {sd_path}"


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
async def create_directory(sd_path: SdPath, host: Host = None) -> str:
    """Create a directory on the SD card; its parent must exist."""
    async with _card(host) as card:
        await card.create_directory(sd_path)
    return f"created {sd_path}"


@server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False))
async def stop_game(
    wait: Annotated[
        bool, Field(description="return once the agent answers again, about 3 s later")
    ] = True,
    host: Host = None,
) -> str:
    """End the running game: it leaves its main loop, runs its cleanup and returns to the agent."""
    async with _connection(host) as (address, connection):
        probe = Probe(connection, client_name=CLIENT_NAME)
        hello = connection.greeting or await probe.hello()
        if hello.role is Role.AGENT:
            return NO_GAME_RUNS
        await probe.stop()
    stopped = f"stopped {hello.title_id:016X}"
    if not wait:
        return stopped
    return f"{stopped}; {await _wait_for(address, Role.AGENT)}"


@server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
async def read_game_log(
    cursor: Annotated[
        int,
        Field(ge=0, description="where to start: 0, or next_cursor from the previous call"),
    ] = 0,
    host: Host = None,
) -> GameLog:
    """The running game's stdout and stderr from cursor on, as UTF-8.

    Pass next_cursor back to read only what is new. lost_bytes counts output
    overwritten before it was read; the probe keeps the most recent output only.
    """
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    parts: list[str] = []
    lost = 0
    read = 0
    async with _probe(host) as (_, probe, _):
        while read < LOG_LIMIT:
            chunk = await probe.read_log(cursor)
            lost += max(chunk.start - cursor, 0)
            if not chunk.text:
                break
            parts.append(decoder.decode(chunk.text))
            read += len(chunk.text)
            cursor = chunk.next
    pending, _ = decoder.getstate()
    return GameLog(text="".join(parts), next_cursor=cursor - len(pending), lost_bytes=lost)


@server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
async def take_screenshot(
    screen: Annotated[
        Screen, Field(description="both stacks the bottom screen under the top one")
    ] = "both",
    save_to: Annotated[
        str | None, Field(description="also write the PNG to this file on this machine")
    ] = None,
    host: Host = None,
) -> list[TextContent | Image]:
    """What the console shows, as a PNG: the running game, or the agent when no game runs."""
    async with _connection(host) as (address, connection):
        hello = connection.greeting or await connection.hello(CLIENT_NAME)
        console: Probe | Agent = (
            Agent(connection, client_name=CLIENT_NAME)
            if hello.role is Role.AGENT
            else Probe(connection, client_name=CLIENT_NAME)
        )
        return await _screenshot(console, _mirrors[address], screen, save_to)


async def _screenshot(
    console: Probe | Agent, mirror: Mirror, screen: Screen, save_to: str | None
) -> list[TextContent | Image]:
    started = time.monotonic()
    shot = await console.screenshot(mirror)
    image = shot.image(screen)
    data = screens.png(image)
    shown = "both screens" if screen == "both" else f"the {screen} screen"
    lines = [f"{shown}, {image.width}x{image.height}, in {time.monotonic() - started:.2f} s"]
    if save_to is not None:
        path = Path(save_to).expanduser()
        try:
            path.write_bytes(data)
        except OSError as error:
            raise ToolError(f"{save_to}: {error}") from error
        lines.append(f"saved to {path}")
    if not shot.between_frames:
        lines.append("the game did not reach its main loop in time; a frame may be half drawn")
    return [TextContent(type="text", text="\n".join(lines)), Image(data=data, format="png")]


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
async def play_input(
    steps: Steps,
    wait: Annotated[
        bool, Field(description="return once every step has played, not as soon as they start")
    ] = True,
    screenshot: Annotated[
        bool, Field(description="once the steps have played, take a screenshot of both screens")
    ] = False,
    host: Host = None,
) -> list[TextContent | Image]:
    """Press buttons, touch the bottom screen and move the circle pad in the running game.

    The steps replace any still playing. The real buttons keep working alongside them.
    """
    try:
        parsed = parse_steps(steps)
    except InputSyntaxError as error:
        raise ToolError(str(error)) from error
    async with _probe(host) as (address, probe, _):
        started = time.monotonic()
        await probe.play_input(parsed)
        if not wait and not screenshot:
            return [TextContent(type="text", text=f"playing {describe_steps(parsed)}")]
        if not await probe.plays_out_input():
            queued = f"queued {describe_steps(parsed)}: {HELD_INPUT}"
            return [TextContent(type="text", text=queued)]
        played = f"played {describe_steps(parsed)}, in {time.monotonic() - started:.2f} s"
        result: list[TextContent | Image] = [TextContent(type="text", text=played)]
        if screenshot:
            result.extend(await _screenshot(probe, _mirrors[address], "both", None))
    return result


@server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
async def crash_report(
    elf: Annotated[
        str | None,
        Field(
            description="the game's ELF on this machine, to name the source lines; not needed "
            "for a game installed or reloaded from here with its .elf beside its .cia"
        ),
    ] = None,
    host: Host = None,
) -> CrashSummary:
    """How the running game crashed, if it did: kind, registers, stack and, with its ELF, lines.

    A crashed game waits 30 s for this, then returns to the agent; stop_game ends the wait.
    """
    try:
        given = None if elf is None else running_code.ElfCode(Path(elf).expanduser())
        async with _probe(host) as (_, probe, hello):
            report = await probe.crash_report()
            if report is None:
                return CrashSummary(
                    crashed=False, kind=None, message="", report="the game has not crashed"
                )
            code = given or await running_code.of(probe, hello.title_id)
        found = None if code is None else crash.symbolicate(report, code)
    except symbols.SymbolsError as error:
        raise ToolError(str(error)) from error
    return CrashSummary(
        crashed=True,
        kind=report.kind.name.lower(),
        message=report.message,
        report=crash.describe(report, found),
    )


@server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
async def game_metrics(
    seconds: Annotated[
        float | None,
        Field(
            gt=0,
            le=METRICS_MAX_SECONDS,
            description="time the next N seconds; omit for the frames the game kept, "
            "its last 1024, about 17 s at 60 fps",
        ),
    ] = None,
    budgets: Annotated[
        list[str] | None,
        Field(
            description="limits to check, NAME OP VALUE such as frame.p95<=16.8ms, late==0 or "
            "heap_used<20MiB; NAME is frame, cpu or gpu with .p50 .p95 .p99 .max, late, "
            "heap_used, linear_free or vram_free; times take us, ms or s, memory B, KiB or MiB"
        ),
    ] = None,
    host: Host = None,
) -> GameMetrics:
    """How long the running game's frames take, on the CPU and the GPU, and its memory.

    A frame is the time between two calls to aptMainLoop; a late frame missed the
    refresh of the screens it was meant for, the second one in a game that asks for
    30 fps. CPU time is the part the main thread did not spend waiting for the GPU,
    the display or the system. Frames the game was held in for stepping are counted
    apart and left out of the rest.
    """
    try:
        parsed = [metrics.parse_budget(budget) for budget in budgets or ()]
    except metrics.BudgetSyntaxError as error:
        raise ToolError(str(error)) from error
    async with _probe(host) as (_, probe, _):
        cursor = 0
        if seconds is not None:
            cursor = (await probe.read_metrics(_BEYOND_THE_LAST_FRAME)).next
            await asyncio.sleep(seconds)
        timed = await probe.read_metrics(cursor)
        memory = await probe.memory_status()
        crashed = await _headline(probe)
    summary = metrics.summarize(timed.start, timed.frames)
    if summary is None and parsed:
        raise ToolError("no frames were timed to check the budgets against")
    return _game_metrics(
        summary,
        memory,
        parsed,
        held=len(timed.frames) if summary is None else summary.held,
        crashed=crashed,
    )


def _game_metrics(
    summary: metrics.Summary | None,
    memory: MemoryStatusResponse,
    budgets: list[metrics.Budget],
    *,
    held: int,
    crashed: str | None,
) -> GameMetrics:
    results = []
    if summary is not None:
        for budget in budgets:
            held, measured = metrics.check(budget, summary, memory)
            results.append(BudgetResult(budget=budget.text, held=held, measured=measured))
    return GameMetrics(
        frames=0 if summary is None else summary.count,
        seconds=0.0 if summary is None else round(summary.seconds, 3),
        fps=0.0 if summary is None else round(summary.fps, 1),
        late_frames=0 if summary is None else summary.late,
        held_frames=held,
        frame=None if summary is None else _spread(summary.frame),
        cpu=None if summary is None else _spread(summary.cpu),
        gpu=None if summary is None else _spread(summary.gpu),
        longest=[]
        if summary is None
        else [
            LongFrame(
                number=number,
                frame_ms=_ms(sample.frame_us),
                cpu_ms=_ms(sample.cpu_us),
                gpu_ms=_ms(sample.gpu_us),
            )
            for number, sample in summary.longest
        ],
        heap_used_bytes=memory.heap_used,
        heap_size_bytes=memory.heap_size,
        linear_free_bytes=memory.linear_free,
        linear_size_bytes=memory.linear_size,
        vram_free_bytes=memory.vram_free,
        budgets=results,
        all_budgets_held=all(result.held for result in results),
        crash=crashed,
    )


async def _headline(probe: Probe) -> str | None:
    report = await probe.crash_report()
    return None if report is None else crash.headline(report)


def _spread(values: metrics.Spread) -> TimeSpread:
    return TimeSpread(
        p50_ms=_ms(values.p50),
        p95_ms=_ms(values.p95),
        p99_ms=_ms(values.p99),
        max_ms=_ms(values.max),
    )


def _ms(microseconds: int) -> float:
    return microseconds / 1000


@server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
async def game_state(
    names: Annotated[
        list[str] | None,
        Field(description="the values to read; omit for every value the game watches"),
    ] = None,
    host: Host = None,
) -> GameState:
    """The values the running game watches through rc3ds_game.h, as they were at the start of
    its last frame, with that frame's number."""
    async with _probe(host) as (_, probe, _):
        crashed = await _headline(probe)
        if crashed is None:
            await probe.wait_for_main_loop()
        watched = state.read(await probe.read_state())
    try:
        return GameState(frame=watched.frame, values=watched.pick(names or ()), crash=crashed)
    except state.StateError as error:
        raise ToolError(str(error)) from error


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True))
async def reload_game(
    elf: NewBuild,
    reset: Annotated[
        list[str] | None,
        Field(description="variables to give their initial value in the new build"),
    ] = None,
    host: Host = None,
) -> str:
    """Put a new build into the running game, which keeps its state and goes on.

    Changed functions, constants and texts take effect from the next frame. A crashed game
    goes on from the start of the frame that crashed. What cannot change in place, such as
    the size of a variable, is refused with the reason and nothing is changed: use run_game.
    """
    path = Path(elf).expanduser()
    async with _game(host) as (probe, hello):
        reloader = await Reloader.attach(probe, hello.title_id, build=path)
        return reload.describe(await reloader.load(path, reset=reset or ()))


@server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False))
async def run_game(
    elf: NewBuild,
    paused: Paused = False,
    record: Annotated[
        bool, Field(description="record it from its first frame, as record_game does later")
    ] = False,
    host: Host = None,
) -> str:
    """Run a build of a game from its beginning, the fastest way there is.

    If the game runs already, or has crashed, it starts over in its process with the new
    code in a fraction of a second. Otherwise the .cia beside the ELF is installed and
    launched, which takes seconds. The result tells which it was.
    """
    async with _connection(host) as (_, connection):
        path = Path(elf).expanduser()
        try:
            if not record:
                return deploy.describe(
                    await deploy.run_build(connection, path, paused=paused, client_name=CLIENT_NAME)
                )
            done, started = await deploy.run_and_record(
                connection, path, paused=paused, client_name=CLIENT_NAME
            )
        except (*CANNOT_START_OVER, TargetError, cia.CiaError) as error:
            raise ToolError(str(error)) from error
    return f"{deploy.describe(done)}\n{recording.describe_start(started)}"


@server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
async def read_variables(
    names: Annotated[
        list[str] | None,
        Field(
            description="variables as in the source: score, player.position.x, enemies[2], "
            "*boss, draw.c:top for one static to a file, update::count for one static to a "
            "function; omit to list the game's own with short values"
        ),
    ] = None,
    host: Host = None,
) -> str:
    """The values of any variables of the running game, read from its memory as C writes
    them. The game need not watch them."""
    async with _game(host) as (probe, hello):
        variables = await Variables.of(probe, hello.title_id)
        return "\n".join([line async for line in variables.lines(names or ())])


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True))
async def set_variable(
    name: Annotated[str, Field(description="the variable, as read_variables takes it")],
    value: Annotated[str, Field(description="a number, a text or the name of an enumerator")],
    host: Host = None,
) -> str:
    """Change a variable of the running game at once, to try a value or reach a situation."""
    async with _game(host) as (probe, hello), turn(probe.connection):
        variables = await Variables.of(probe, hello.title_id)
        before = await variables.show(name)
        await variables.set(name, value)
        return f"{name} = {await variables.show(name)}, was {before}"


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
async def step_frames(
    action: Annotated[
        Literal["step", "pause", "resume"],
        Field(
            description="step runs the game frames frames then holds it, pausing it first if it "
            "runs; pause holds it at the start of its next frame; resume lets it run freely"
        ),
    ] = "step",
    frames: Annotated[
        int, Field(ge=1, le=MOST_FRAMES_A_STEP, description="frames to run, for step")
    ] = 1,
    host: Host = None,
) -> FrameStatus:
    """Hold the running game between frames and run it a number of frames at a time.

    While it holds it still serves screenshots, its state, its log and stop_game,
    and input played meanwhile lands on the frames it steps.
    """
    async with _probe(host) as (_, probe, _):
        if action == "pause":
            status = await probe.pause()
        elif action == "resume":
            status = await probe.resume()
        else:
            status = await probe.step(frames)
    return FrameStatus(frame=status.frame, held=action != "resume")


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
async def record_game(
    action: Annotated[
        Literal["start", "status", "stop"],
        Field(description="start forgets an earlier recording; stop forgets it and ends"),
    ] = "start",
    every: Annotated[
        int,
        Field(
            ge=1,
            description="for start: frames between the copies of the memory; fewer make going "
            "back faster, more leave the game more time",
        ),
    ] = DEFAULT_INTERVAL,
    room_mib: Annotated[
        int,
        Field(ge=1, description="for start: MiB of the game's free heap to use, at most half"),
    ] = DEFAULT_ROOM // MEBIBYTE,
    host: Host = None,
) -> str:
    """Record the running game from now on, so that rewind_game can take it back.

    The game goes on as before while it is recorded, and the oldest frames go when the room
    runs out. Video memory, files, the network and the game's own threads do not go back.
    """
    async with _game(host) as (probe, hello):
        if action == "stop":
            await probe.stop_recording()
            return "stopped recording"
        if action == "status":
            return recording.describe_status(await probe.recording_status())
        started = await recording.start(
            probe, hello.title_id, interval=every, room=room_mib * MEBIBYTE
        )
        return recording.describe_start(started)


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
async def rewind_game(
    frames: Annotated[int, Field(ge=0, description="how many frames to go back")] = 60,
    to_frame: Annotated[
        int | None, Field(ge=0, description="go to this frame instead, back or ahead")
    ] = None,
    to_change: Annotated[
        str | None,
        Field(
            description="go to the last frame that changed this variable instead, as "
            "read_variables takes it, and tell its value before and after"
        ),
    ] = None,
    host: Host = None,
) -> str:
    """Take the recorded game back to an earlier frame and hold it there, also out of a crash.

    Its memory is as it was then: look at it with read_variables and take_screenshot, and
    run the same frames again with step_frames or replay_game. step_frames with action
    resume goes on playing from there instead, and drops what was recorded after it.
    """
    async with _game(host) as (probe, hello):
        if to_change is None:
            return recording.describe_held(
                await recording.rewind(probe, frames=frames, to=to_frame)
            )
        variables = await Variables.of(probe, hello.title_id)
        return recording.describe_change(await recording.find_change(probe, variables, to_change))


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
async def replay_game(
    loop: Annotated[
        int | None,
        Field(
            ge=1,
            description="replay so many frames that lead to the one the game is in, again and "
            "again, while the code and the variables change; step_frames ends it",
        ),
    ] = None,
    host: Host = None,
) -> str:
    """Play the recorded frames after the one the game is held at again, with the time and
    input they had, and the code and variables changed since. Tells if it crashes again."""
    async with _game(host) as (probe, _):
        if loop is None:
            return recording.describe_replay(await recording.replay(probe))
        return recording.describe_loop(await recording.loop(probe, loop))


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True))
async def show_frames(
    count: Annotated[
        int, Field(ge=1, le=film.MOST_IN_A_STRIP, description="how many frames to show")
    ] = 8,
    every: Annotated[int, Field(ge=1, description="how many frames lie from each to the next")] = 4,
    from_frame: Annotated[
        int | None,
        Field(ge=0, description="the first to show; the last ones recorded when omitted"),
    ] = None,
    screen: Screen = "top",
    host: Host = None,
) -> list[TextContent | Image]:
    """See how the recorded game moved: several of its frames side by side in one image.

    A screenshot shows no motion. This shows jumps, flicker, animations and what led to a
    bug. After a reload_game the frames show how the new code plays the same input. The game
    is where it was afterwards.
    """
    async with _game(host) as (probe, _):
        shown = await film.strip(probe, screen=screen, count=count, every=every, first=from_frame)
        return [
            TextContent(type="text", text=film.describe_strip(shown)),
            Image(data=screens.png(shown.image), format="png"),
        ]


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True))
async def burst_frames(
    count: Annotated[
        int, Field(ge=1, le=burst.MOST_FRAMES, description="how many frames in a row")
    ] = burst.DEFAULT_FRAMES,
    quiet_seconds: Annotated[
        float,
        Field(ge=0, le=burst.MOST_QUIET, description="how long to leave the console alone before"),
    ] = burst.DEFAULT_QUIET,
    screen: burst.ScreenName = "top",
    host: Host = None,
) -> list[TextContent | Image]:
    """See frames in a row that the game presents while nobody talks to the console.

    For something that flickers or goes missing in some frames: a screenshot shows one frame, and
    what the host asks takes time from the game, which can change how often it happens. The game
    needs no recording. Bring it to the place first; nothing else may use the console meanwhile,
    such as the studio.
    """
    async with _game(host) as (probe, _):
        taken = await burst.take(probe, frames=count, quiet=quiet_seconds, screen=screen)
        return [
            TextContent(type="text", text=burst.describe(taken)),
            Image(data=screens.png(taken.image()), format="png"),
        ]


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True))
async def film_game(
    save_to: Annotated[
        str,
        Field(
            description="the video to write on this machine: .png for an animated PNG without "
            "loss, or .mp4, .webm or .gif, which need ffmpeg"
        ),
    ],
    frames: Annotated[int, Field(ge=1, description="how many frames")] = film.DEFAULT_FRAMES,
    from_frame: Annotated[
        int | None, Field(ge=0, description="the first; the last ones recorded when omitted")
    ] = None,
    screen: Screen = "both",
    host: Host = None,
) -> str:
    """Make a video of the recorded game, with every frame of it at full speed.

    The game goes back and runs the frames again, each held until its picture arrived, so a
    second takes several to film. Afterwards it is where it was.
    """
    async with _game(host) as (probe, _):
        done = await film.film(
            probe, Path(save_to).expanduser(), screen=screen, frames=frames, first=from_frame
        )
        return film.describe(done)


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
async def profile_game(
    frames: Annotated[
        int | None,
        Field(
            ge=1,
            le=MOST_FRAMES_A_STEP,
            description=f"how many frames; {profiler.DEFAULT_FRAMES} to come when omitted, or "
            f"{profiler.DEFAULT_RECORDED_FRAMES} of those recorded",
        ),
    ] = None,
    at: Annotated[
        int | Literal["slowest"] | None,
        Field(
            description="profile recorded frames from this one on instead, or from the one that "
            "kept the CPU busy for longest; needs record_game"
        ),
    ] = None,
    rows: Annotated[
        int, Field(ge=1, description="functions to list")
    ] = profile_report.DEFAULT_ROWS,
    trace: Annotated[
        str | None,
        Field(description="file on this machine for every call, which ui.perfetto.dev shows"),
    ] = None,
    host: Host = None,
) -> str:
    """Show which functions of the running game take its time, and who called them.

    Needs no other build: it hooks the functions of the game that runs, has it run the frames,
    and takes the hooks out. The game then goes on from where it was. The times leave out what
    the hooks cost, and waits are apart from work.
    """
    async with _game(host) as (probe, hello):
        first = await profiler.slowest_frame(probe) if at == "slowest" else at
        done = await profiler.profile(probe, hello.title_id, frames=frames, at=first)
    text = profile_report.describe(done, rows)
    if trace is None:
        return text
    file = Path(trace).expanduser()
    profile_report.save_trace(done, file)
    return f"{text}\n\nsaved {file}"


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
async def blame_variable(
    variable: Annotated[
        str,
        Field(description="as read_variables takes it, at most 256 bytes: player.position.x"),
    ],
    host: Host = None,
) -> str:
    """Tell which lines of the source last changed a variable of the recorded game, each from
    which value to which, and who had called them. Works after a crash too, and with a build
    made with -O2.

    Goes back to the frame that changed it, runs that frame twice more with its functions
    hooked, and takes the game back to the frame it was in. Needs record_game before.
    """
    async with _game(host) as (probe, hello):
        return blame.describe(await blame.blame(probe, hello.title_id, variable))


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
async def debug_game(
    commands: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=MOST_COMMANDS,
            description="GDB commands that look at the game or move it, such as bt, info locals, "
            "print player, break update, continue, next, step, finish, watch lives, and "
            "reverse-continue, reverse-next, reverse-step, reverse-finish",
        ),
    ],
    seconds: Annotated[
        float, Field(gt=0, le=MOST_DEBUG_SECONDS, description="for all the commands")
    ] = 60.0,
    host: Host = None,
) -> str:
    """Debug the running or crashed game with GDB, one command after another, and tell what each
    printed. The game can go backwards: from a crash, ["bt", "watch player.target",
    "reverse-continue", "bt", "info locals"] shows where the pointer behind it was set.

    Stops the game where it is, or before the instruction that crashed it. Needs record_game
    before the bug happens, to go back to it, and the arm-none-eabi-gdb of devkitARM. The game
    runs on afterwards, so a further call starts from where it is by then.
    """
    async with _game(host) as (probe, hello):
        gdb_script.check(commands)
        async with turn(probe.connection):
            stopped = await Debugger.attach(probe, hello.title_id)
            return await gdb_script.run(*stopped, commands, seconds=seconds)


@server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False))
async def run_test(
    paths: Annotated[
        list[str],
        Field(
            min_length=1,
            description="scenario .toml files on this machine, or directories of them; "
            "see docs/scenarios.md for the format",
        ),
    ],
    ctx: Context,
    update_goldens: Annotated[
        bool,
        Field(
            description="record the golden image of each screenshot step that is missing or "
            "does not match, instead of failing"
        ),
    ] = False,
    in_place: Annotated[
        bool,
        Field(
            description="where a scenario launches the game that runs already, have it start "
            "over in its process, which takes a fraction of the time"
        ),
    ] = False,
    artifacts: Annotated[
        str,
        Field(description="directory on this machine for the screenshot of a failed scenario"),
    ] = "rc3ds-results",
    host: Host = None,
) -> TestRun:
    """Run scenarios on the console: each launches, drives and checks the game with steps such
    as input, step, until, expect, log, metrics and screenshot, and stops at its first step
    that fails, with the reason, the game's crash report, a screenshot and its last output."""
    try:
        scenarios = scenario.load_all(Path(path).expanduser() for path in paths)
        console = await target.locate(host)
    except (scenario.ScenarioError, TargetError) as error:
        raise ToolError(str(error)) from error
    tests = runner.Runner(
        console.address,
        console.port,
        Path(artifacts).expanduser(),
        update_goldens=update_goldens,
        in_place=in_place,
    )
    started = time.monotonic()
    results = []
    try:
        for done, each in enumerate(scenarios):
            await ctx.report_progress(done, len(scenarios), each.name)
            results.append(await tests.run(each))
    except pairing.PairingError as error:
        raise ToolError(str(error)) from error
    return TestRun(
        passed=sum(result.passed for result in results),
        failed=sum(not result.passed for result in results),
        seconds=round(time.monotonic() - started, 3),
        scenarios=[_scenario_result(result) for result in results],
    )


def _scenario_result(result: runner.Result) -> ScenarioResult:
    failure = result.failure
    return ScenarioResult(
        name=result.scenario.name,
        file=str(result.scenario.path),
        passed=result.passed,
        seconds=round(result.seconds, 3),
        failed_step=None if failure is None else failure.step,
        failed_action=None if failure is None else failure.action,
        reason=None if failure is None else failure.reason,
        crash=None if failure is None else failure.crash,
        screenshot=None
        if failure is None or failure.screenshot is None
        else str(failure.screenshot),
        last_output="" if failure is None else failure.log,
        notes=list(result.notes),
    )


def main() -> None:
    server.run()

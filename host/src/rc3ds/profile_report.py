"""Shows a profile: as a table and a tree to read, and as a trace for a viewer."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterator, Sequence
from pathlib import Path

from rc3ds.calls import TICKS_PER_SECOND, Call, Frame, by_function, walk
from rc3ds.profiler import Name, Profile

DEFAULT_ROWS = 20
_TREE_DEPTH = 6
_LEAST_SHARE = 0.01
"""Of its frame, for a branch of the tree to show."""
_MOST_NAMES = 5
_THREAD = {"pid": 1, "tid": 1}


def describe(profile: Profile, rows: int = DEFAULT_ROWS) -> str:
    if not profile.frames:
        return "the game ran no frame"
    busiest = max(profile.frames, key=lambda frame: frame.work)
    parts = [_heading(profile, busiest), _table(profile, rows), _tree(profile, busiest)]
    notes = "\n".join(_notes(profile))
    return "\n\n".join([*parts, notes] if notes else parts)


def _heading(profile: Profile, busiest: Frame) -> str:
    frames = profile.frames
    work = sum(frame.work for frame in frames) / len(frames)
    waited = sum(frame.total for frame in frames) / len(frames) - work
    times = f"{_ms(work)} ms of work and {_ms(waited)} ms of waiting"
    if len(frames) == 1:
        return f"frame {busiest.number}: {times}"
    return (
        f"frames {frames[0].number} to {frames[-1].number}: {times} each; "
        f"the most work, {_ms(busiest.work)} ms, in frame {busiest.number}"
    )


def _table(profile: Profile, rows: int) -> str:
    count = len(profile.frames)
    times = by_function(profile.frames)
    lines = [f"{'own ms':>9} {'total ms':>9} {'calls':>8}  function, per frame"]
    lines += [
        f"{_ms(each.own / count):>9} {_ms(each.total / count):>9} {each.calls / count:>8.4g}  "
        f"{_place(profile.name(each.function))}"
        for each in times[:rows]
    ]
    if len(times) > rows:
        rest = sum(each.own for each in times[rows:]) / count
        lines.append(f"{_ms(rest):>9} {'':>9} {'':>8}  {len(times) - rows} more functions")
    unnamed = sum(frame.whole.own for frame in profile.frames) / count
    lines.append(f"{_ms(unnamed):>9} {'':>9} {'':>8}  outside them")
    return "\n".join(lines)


def _tree(profile: Profile, frame: Frame) -> str:
    lines = [f"frame {frame.number}, by who called whom:"]
    lines += _branches(profile, [frame.whole], frame.total * _LEAST_SHARE, 1)
    return "\n".join(lines)


def _branches(profile: Profile, callers: Sequence[Call], least: float, depth: int) -> Iterator[str]:
    """The calls that some calls of one function made, those of the same function together."""
    grouped: dict[int, list[Call]] = defaultdict(list)
    for caller in callers:
        for call in caller.calls:
            grouped[call.function].append(call)
    totals = {function: sum(call.total for call in made) for function, made in grouped.items()}
    for function in sorted(grouped, key=lambda each: -totals[each]):
        if totals[function] < least or depth > _TREE_DEPTH:
            continue
        times = f" x{len(grouped[function])}" if len(grouped[function]) > 1 else ""
        name = profile.name(function).function
        yield f"{_ms(totals[function]):>9}  {'  ' * (depth - 1)}{name}{times}"
        yield from _branches(profile, grouped[function], least, depth + 1)


def _notes(profile: Profile) -> Iterator[str]:
    if profile.crashed:
        inside = [profile.name(each).function for each in profile.frames[-1].unfinished]
        where = f", in {' > '.join(inside)}" if inside else ""
        yield f"the game crashed in frame {profile.frames[-1].number}{where}"
    if profile.lost:
        yield (
            f"the trace filled up: {profile.lost} events are missing from its end; "
            "profile fewer frames or give it more room"
        )
    if profile.left_out:
        shown = ", ".join(profile.left_out[:_MOST_NAMES])
        more = len(profile.left_out) - _MOST_NAMES
        yield (
            f"counted with their callers, as they cannot be hooked: {shown}"
            f"{f' and {more} more' if more > 0 else ''}"
        )
    if profile.came_from is not None:
        yield f"the game is back at frame {profile.came_from}"


def save_trace(profile: Profile, file: Path) -> None:
    """Writes every call for ui.perfetto.dev or chrome://tracing to show on a time line."""
    file.write_text(json.dumps({"traceEvents": list(_events(profile))}), encoding="utf-8")


def _events(profile: Profile) -> Iterator[dict[str, object]]:
    if not profile.frames:
        return
    start = profile.frames[0].whole.start
    for frame in profile.frames:
        for call, _ in walk(frame.whole):
            name = profile.name(call.function)
            is_the_frame = call is frame.whole
            yield {
                "name": f"frame {frame.number}" if is_the_frame else name.function,
                "cat": name.place,
                "ph": "X",
                "ts": _us(call.start - start),
                "dur": _us(call.total),
                **_THREAD,
            }


def _place(name: Name) -> str:
    return f"{name.function}  {name.place}" if name.place else name.function


def _ms(ticks: float) -> str:
    return f"{ticks / TICKS_PER_SECOND * 1000:.3f}"


def _us(ticks: int) -> float:
    return round(ticks / TICKS_PER_SECOND * 1_000_000, 3)

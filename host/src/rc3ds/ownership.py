"""Tells what is the game's own in a build from what its libraries and the probe bring.

A game that starts over gets its own variables back as they were at first. Those of the
libraries stay, since they describe what the process still has open.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from math import prod
from pathlib import PurePath
from typing import NamedTuple

from rc3ds.dwarf import Array, Dwarf, Record, Unit
from rc3ds.image import Image, Item, Key, Kind
from rc3ds.relink import Own, Shapes

_GUARD = re.compile(r"_ZGV(.+)")
_REGISTERS_A_DESTRUCTOR = {"__aeabi_atexit", "__cxa_atexit"}
_CONSTRUCTS = re.compile(r"_GLOBAL__sub_I_|__static_initialization_and_destruction_")
_PROBE_DIRECTORY = "/probe/ctr"
_FOLLOW_THE_GAME = {"sound_ctr.c", "traced_calls_ctr.c"}
"""The parts of the probe that keep what the game queued to play and where its calls return."""
_LIBCTRU = "/libctru/source/"
_FOLLOWS_THE_GAME = re.compile(
    r"allocator/(?!mappable)|gpu/(?!gxqueue)|util/|applets/|gfx\.c|console\.c|archive_dev\.c|romfs_dev\.c"
    r"|ndsp/ndsp-channel\.c"
)
"""The parts of libctru that describe the game's memory, screens, files and sounds."""
_HEAP_END = "fake_heap_end"
_SOUND_CHANNELS, _QUEUE_COUNT = "ndspChn", "syncCount"
"""By this count of each channel the DSP knows a new queue from the one it has."""


class Stretch(NamedTuple):
    """Memory of the game's process."""

    address: int
    size: int


def of(image: Image, dwarf: Dwarf) -> Own:
    """The game's own variables and constructors, and with them the constructors of the
    objects of libraries that are destroyed as the game ends."""
    units = [unit for unit in dwarf.units if unit.is_the_games]
    others = {PurePath(unit.file).name for unit in dwarf.units if not unit.is_the_games}
    files = {PurePath(unit.file).name for unit in units} - others
    variables = {variable.address for unit in units for variable in unit.variables()}
    functions = {address for unit in units for address in unit.functions()}
    named = {
        item.key
        for item in image.items
        if item.kind is Kind.VARIABLE and (item.address in variables or item.key.file in files)
    }
    return Own(
        variables=frozenset(named | set(_guards(image, named))),
        constructors=tuple(_constructors(image, functions, files)),
    )


def of_the_process(image: Image, dwarf: Dwarf) -> list[Stretch]:
    """The variables that tell what the process has open at the console, in order: those of
    libctru's services and of the probe. They stay as they are when the game goes back to an
    earlier frame, and everything else goes back with it."""
    units = [unit for unit in dwarf.units if _is_of_the_process(unit)]
    others = {PurePath(unit.file).name for unit in dwarf.units if not _is_of_the_process(unit)}
    files = {PurePath(unit.file).name for unit in units} - others
    variables = {variable.address for unit in units for variable in unit.variables()}
    stays = [
        Stretch(item.address, item.size)
        for item in image.items
        if item.kind is Kind.VARIABLE
        and (item.address in variables or item.key.file in files or item.key.name == _HEAP_END)
    ]
    return sorted([*stays, *_queue_counts(dwarf)])


def is_the_probes(dwarf: Dwarf) -> Callable[[int], bool]:
    """Tells whether the code at an address is the probe's."""

    def tells(address: int) -> bool:
        unit = dwarf.unit_of_code(address)
        return unit is not None and _is_of_the_probe(unit)

    return tells


def _is_of_the_probe(unit: Unit) -> bool:
    return unit.directory.endswith(_PROBE_DIRECTORY)


def _is_of_the_process(unit: Unit) -> bool:
    if _is_of_the_probe(unit):
        return PurePath(unit.file).name not in _FOLLOW_THE_GAME
    _, of_libctru, part = unit.file.partition(_LIBCTRU)
    return bool(of_libctru) and _FOLLOWS_THE_GAME.match(part) is None


def _queue_counts(dwarf: Dwarf) -> Iterator[Stretch]:
    for unit in dwarf.units:
        if _LIBCTRU not in unit.file:
            continue
        for variable in unit.variables():
            channels = dwarf.type_at(variable.type)
            if variable.name != _SOUND_CHANNELS or not isinstance(channels, Array):
                continue
            channel, stride = dwarf.type_at(channels.element), dwarf.size_of(channels.element)
            for member in channel.members if isinstance(channel, Record) else ():
                if member.name == _QUEUE_COUNT:
                    size = dwarf.size_of(member.type)
                    for index in range(prod(channels.counts)):
                        yield Stretch(variable.address + index * stride + member.offset, size)


def _guards(image: Image, own: set[Key]) -> Iterator[Key]:
    """The flags that tell whether a static local was constructed, which only the compiler
    knows of."""
    names = {key.name for key in own}
    for item in image.items:
        guard = _GUARD.fullmatch(item.key.name)
        if guard is not None and f"_Z{guard[1]}" in names:
            yield item.key


def _constructors(image: Image, functions: set[int], files: set[str]) -> Iterator[Item]:
    shapes = Shapes(image)
    for address in image.constructors:
        item = image.item_at(address)
        if item is not None and (
            item.address in functions
            or item.key.file in files
            or _registers_a_destructor(shapes, image, item)
        ):
            yield item


def _registers_a_destructor(shapes: Shapes, image: Image, item: Item) -> bool:
    called = set(shapes.keys(item))
    for key in list(called):
        if _CONSTRUCTS.search(key.name) and key != item.key:
            called |= set(shapes.keys(image.by_key[key]))
    return any(key.name in _REGISTERS_A_DESTRUCTOR for key in called)

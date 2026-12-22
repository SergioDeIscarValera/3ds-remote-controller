"""Tells what is the game's own in a build from what its libraries and the probe bring.

A game that starts over gets its own variables back as they were at first. Those of the
libraries stay, since they describe what the process still has open.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import PurePath

from rc3ds.dwarf import Dwarf
from rc3ds.image import Image, Item, Key, Kind
from rc3ds.relink import Own, Shapes

_GUARD = re.compile(r"_ZGV(.+)")
_REGISTERS_A_DESTRUCTOR = {"__aeabi_atexit", "__cxa_atexit"}
_CONSTRUCTS = re.compile(r"_GLOBAL__sub_I_|__static_initialization_and_destruction_")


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

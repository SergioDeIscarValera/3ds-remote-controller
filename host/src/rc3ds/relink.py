"""Works out what one build of a game changes in another that is running, and links
that much of it into the running one.

The build the game started from keeps its place, its variables and all that did not
change. A changed function is linked at a new address, against the addresses that build
uses, and its old first instruction becomes a jump to it. The jump goes through an
island beside the game's code, since a branch reaches 32 MiB and the memory that new
code goes to lies further away. A function's old address stays the one its pointers
hold, so callbacks and tables that the game already filled reach the new code too.

Every reload starts again from that first build: it links all that differs from it,
whichever reload brought it.
"""

from __future__ import annotations

import re
import struct
import zlib
from collections import defaultdict
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cached_property

from rc3ds.image import OFFSET_TABLE, Image, Item, Key, Kind, Mode, Relocation, branch_target

ISLAND_SIZE = 8
RESTART = "rc3ds run starts the new build instead"

_JUMP = 0xE51FF004
"""ldr pc, [pc, #-4]: jumps to the address in the word after it."""
_BRANCH = 0xEA000000
_BRANCH_REACH = 0x02000000
_MOST_ALIGNMENT = 128
_DEEPEST_DATA = 8
_WORD = struct.Struct("<I")
_REL32 = 3
_TLS_IE32 = 107
_TLS_OFFSETS = {106, 108}
"""R_ARM_TLS_LDO32 and R_ARM_TLS_LE32: places in a thread's block, whatever the code's."""
_CONSTRUCTORS = re.compile(r"_GLOBAL__sub_[ID]_|__static_initialization_and_destruction_")
"""The functions that construct a C++ file's globals, which only run as the game starts."""

Reference = tuple[object, ...]
"""What an address points to, in terms that two builds share."""
Shape = tuple[bytes, tuple[tuple[int, Reference], ...]]
"""The bytes of an item without its addresses, and what those point to."""


class RelinkError(Exception):
    """The new build cannot go into the running one; the message says what is in the way."""


@dataclass(frozen=True, slots=True)
class Placed:
    """A variable that a reload added to the running game."""

    address: int
    size: int

    @property
    def end(self) -> int:
        return self.address + self.size


@dataclass(frozen=True, slots=True)
class Running:
    """What reloads have left in the running game."""

    islands: Mapping[Key, int] = field(default_factory=dict)
    """The number of the island that each replaced or added function jumps through."""
    replaced: frozenset[Key] = frozenset()
    """The functions whose first instruction jumps to an island."""
    variables: Mapping[Key, Placed] = field(default_factory=dict)
    """The variables that the build the game started from does not have."""
    written: Mapping[Key, int] = field(default_factory=dict)
    """The CRC-32 of what reloads wrote over a constant or gave a variable to start with."""


@dataclass(frozen=True, slots=True)
class NewValue:
    """A variable that starts with another value than in the build loaded last."""

    key: Key
    address: int
    size: int
    initial: int
    """The CRC-32 of the value it started with: it still has it if the game never set it."""


@dataclass(frozen=True, slots=True)
class Linked:
    """A reload ready to go into memory."""

    blob: bytes
    writes: tuple[tuple[int, bytes], ...]
    """What to write where, all at once, after the blob is in place."""
    code: tuple[tuple[int, Item], ...]
    """Where each function of the new build that is in the blob stands."""
    running: Running
    constructors: tuple[int, ...] = ()
    """Where the running game has what must run before its main."""


@dataclass(frozen=True, slots=True)
class Own:
    """What starts over with a game: the rest stays, as it tells what the process has open."""

    variables: frozenset[Key]
    constructors: tuple[Item, ...]
    """What must run again before main, in order."""


class Shapes:
    """The shapes of an image's items, each worked out once."""

    def __init__(self, image: Image) -> None:
        self._image = image
        self._start = min(segment.address for segment in image.segments)
        self._known: dict[int, Shape] = {}
        self._labels: dict[int, str] = {}
        for name, address in sorted(image.labels.items()):
            self._labels.setdefault(address, name)

    def of(self, item: Item) -> Shape:
        shape = self._known.get(item.address)
        if shape is None:
            shape = self._known[item.address] = self._shape(item.address, item.size, item, 0)
        return shape

    def keys(self, item: Item) -> Iterator[Key]:
        """The items that an item points to, through constants without a name too."""
        return _keys(self.of(item))

    def label(self, address: int) -> str | None:
        """The symbol at address that names no item, such as one the linker defines."""
        return self._labels.get(address) if address >= self._start else None

    def _shape(self, address: int, size: int, owner: Item | None, depth: int) -> Shape:
        data = bytearray(self._image.read_bytes(address, size))
        references: list[tuple[int, Reference]] = []
        for at, kind, number in self._image.relocations_in(address, size):
            offset = at - address
            word: int = _WORD.unpack_from(data, offset)[0]
            reference: Reference
            if kind is Relocation.BRANCH:
                reference = self._reference(branch_target(at, word), owner, depth)
                data[offset : offset + 3] = bytes(3)
            else:
                if kind is Relocation.ADDRESS:
                    reference = self._reference(word, owner, depth)
                elif number == _REL32:
                    reference = self._reference(at + word & 0xFFFFFFFF, owner, depth)
                elif number == _TLS_IE32:
                    reference = (
                        "got",
                        at + word - self._image.labels.get(OFFSET_TABLE, 0) & 0xFFFFFFFF,
                    )
                else:
                    reference = ("type", number, word)
                data[offset : offset + 4] = bytes(4)
            references.append((offset, reference))
        return bytes(data), tuple(references)

    def _reference(self, target: int, owner: Item | None, depth: int) -> Reference:
        if owner is not None and owner.address <= target < owner.end:
            return ("self", target - owner.address)
        item = self._image.item_at(target)
        if item is not None:
            return (item.key, target - item.address)
        label = self.label(target)
        if label is not None:
            return ("label", label)
        segment = self._image.segment_at(target)
        if segment is None:
            return ("absolute", target)
        if segment.writable or segment.executable or depth == _DEEPEST_DATA:
            before = self._image.item_before(target)
            return ("after", before and before.key, before and target - before.address)
        end = self._image.unnamed_end(target)
        data, references = self._shape(target, end - target, None, depth + 1)
        return ("data", (data.rstrip(b"\0"), references))


def _keys(shape: Shape) -> Iterator[Key]:
    for _, reference in shape[1]:
        if isinstance(reference[0], Key):
            yield reference[0]
        elif reference[0] == "data":
            yield from _keys(reference[1])  # type: ignore[arg-type]


class Relink:
    """One new build of a game, against the one it started from and the one loaded last.

    With own, it is for a game that starts over: its own variables lose their values, so
    they may change size, and main and the constructors run again.

    The code that is_the_probes tells stays as the game started with it, and what only that
    code uses: it is what puts the rest in, and cannot replace itself meanwhile.
    """

    def __init__(
        self,
        started: Image,
        new: Image,
        loaded: Image | None = None,
        running: Running | None = None,
        own: Own | None = None,
        is_the_probes: Callable[[int], bool] = lambda address: False,
    ) -> None:
        self.own = own
        self._is_the_probes = is_the_probes
        self.started = started
        self.new = new
        self.running = running or Running()
        self.new_shapes = Shapes(new)
        self._started_shapes = Shapes(started)
        self._loaded = loaded or started
        self._loaded_shapes = Shapes(self._loaded) if loaded else self._started_shapes

    def started_item(self, item: Item) -> Item | None:
        """The same function, constant or variable in the build the game started from."""
        before = self.started.by_key.get(item.key)
        return before if before is not None and before.kind is item.kind else None

    def variable_home(self, item: Item) -> Placed | None:
        """Where the running game keeps a variable of the new build, if it has it. One that
        loses its value goes back to where the game started with it, if it fits there."""
        anew = self._loses_its_value(item.key)
        home = None if anew else self.running.variables.get(item.key)
        if home is None and (before := self.started_item(item)) is not None:
            home = Placed(before.address, before.size)
        outgrown = home is not None and home.size != item.size
        return None if outgrown and anew else home

    def kept_homes(self) -> dict[Key, Placed]:
        """Where earlier reloads put the variables that go on with their values."""
        homes = self.running.variables
        if self.own is None:
            return dict(homes)
        return {
            key: home
            for key, home in homes.items()
            if key in self.new.by_key and not self._loses_its_value(key)
        }

    def _loses_its_value(self, key: Key) -> bool:
        return self.own is not None and key in self.own.variables

    def _has_moved(self, item: Item) -> bool:
        """Whether a variable is not where the build the game started from has it."""
        before, home = self.started_item(item), self.variable_home(item)
        return before is not None and (home is None or home.address != before.address)

    def _stays(self, item: Item, above: frozenset[Key] = frozenset()) -> bool:
        if item.kind is Kind.FUNCTION:
            return self._is_the_probes(item.address)
        seen = above | {item.key}
        users = [self.new.by_key[key] for key in self._users[item.key] if key not in seen]
        return bool(users) and all(self._stays(user, seen) for user in users)

    @cached_property
    def edited(self) -> tuple[Key, ...]:
        """The functions and constants that this build has in another form than the one
        loaded last."""
        before = self._loaded.by_key
        return tuple(
            item.key
            for item in self.new.items
            if item.kind is not Kind.VARIABLE
            and item.key in before
            and self._loaded_shapes.of(before[item.key]) != self.new_shapes.of(item)
            and not self._stays(item)
        )

    @cached_property
    def added(self) -> tuple[Key, ...]:
        """The functions and constants that the build loaded last does not have."""
        before = self._loaded.by_key
        return tuple(
            item.key
            for item in self.new.items
            if item.kind is not Kind.VARIABLE and item.key not in before and not self._stays(item)
        )

    @cached_property
    def new_values(self) -> tuple[NewValue, ...]:
        """The variables the running game has that this build starts with another value."""
        values = []
        for item in self.new.items:
            before = self._loaded.by_key.get(item.key)
            home = self.variable_home(item) if item.kind is Kind.VARIABLE else None
            if before is None or home is None or home.size != item.size:
                continue
            if self._loaded_shapes.of(before) != self.new_shapes.of(item) and not self._stays(item):
                values.append(NewValue(item.key, home.address, home.size, self._initial(item)))
        return tuple(values)

    def _initial(self, item: Item) -> int:
        written = self.running.written.get(item.key)
        if written is not None:
            return written
        before = self.started.by_key[item.key]
        return zlib.crc32(self.started.read_bytes(before.address, before.size))

    def plan(self, reset: Collection[Key] = ()) -> Plan:
        """What to change and add; reset names the variables to give their new initial value."""
        items = self.new.by_key
        plan = Plan(self)
        for key in sorted({*self._changed, *reset, *self._starting_over}):
            plan.include(items[key])
        plan.settle()
        return plan

    @cached_property
    def _starting_over(self) -> set[Key]:
        if self.own is None:
            return set()
        items = self.new.by_key
        variables = {key for key in self.own.variables if self.variable_home(items[key])}
        added = {item.key for item in self.own.constructors if self.started_item(item) is None}
        return variables | added

    def _is_left_out(self, item: Item) -> bool:
        """Whether nothing calls it any more: constructors run once, before main."""
        return self.own is None and bool(_CONSTRUCTORS.search(item.key.name))

    @cached_property
    def _changed(self) -> set[Key]:
        """The functions and constants that differ from the build the game started from."""
        changed: set[Key] = set()
        moved: set[Key] = set()
        for item in self.new.items:
            before = self.started.by_key.get(item.key)
            if before is None:
                continue
            if before.kind is not item.kind:
                moved.add(item.key)
            elif item.kind is Kind.VARIABLE:
                if self._has_moved(item):
                    moved.add(item.key)
            elif self._is_left_out(item):
                continue
            elif self.new_shapes.of(item) != self._started_shapes.of(before) and not self._stays(
                item
            ):
                changed.add(item.key)
                if item.kind is Kind.CONSTANT and item.size > before.size:
                    moved.add(item.key)
        return changed | {
            user
            for key in moved
            for user in self._users[key]
            if user in self.started.by_key and not self._stays(self.new.by_key[user])
        }

    @cached_property
    def _users(self) -> dict[Key, set[Key]]:
        """The functions and constants of the new build that point to each of its items."""
        users: dict[Key, set[Key]] = defaultdict(set)
        for item in self.new.items:
            if item.kind is not Kind.VARIABLE and not self._is_left_out(item):
                for key in self.new_shapes.keys(item):
                    users[key].add(item.key)
        return users

    @cached_property
    def constructed(self) -> frozenset[Key]:
        """What the functions that construct C++ globals refer to, when they will not run."""
        return frozenset(
            key
            for item in self.new.items
            if item.kind is Kind.FUNCTION and self._is_left_out(item)
            for key in self.new_shapes.keys(item)
        )


class Plan:
    """The parts of the new build that go into the running one, and where in the blob."""

    def __init__(self, relink: Relink) -> None:
        self.relink = relink
        self.replaced: list[Item] = []
        """Functions the game has, in the form they get."""
        self.added: list[Item] = []
        """Functions the game does not have."""
        self.constants: list[Item] = []
        """Constants the game does not have, or that outgrew their place."""
        self.variables: list[Item] = []
        """Variables the game does not have, which start with their initial value."""
        self.in_place: list[Item] = []
        """Constants and variables that are written over."""
        self.unnamed: dict[int, int] = {}
        """Where constants without a name start, and where they end."""
        self.known_texts: dict[int, int] = {}
        """Where the running game has the texts without a name of the new build."""
        self.veneers: dict[int, int] = {}
        """Offsets of the jumps for calls that may not reach, by what is called."""
        self.offsets: dict[int, int] = {}
        """Offsets of the parts, by where the new build has them."""
        self.islands: dict[Key, int] = dict(relink.running.islands)
        self.size = 0
        self._included: set[Key] = set()

    def __bool__(self) -> bool:
        return bool(self._included or self.restored)

    @property
    def restored(self) -> list[Key]:
        """What earlier reloads changed and is now as the game started with it."""
        started = self.relink.started.by_key
        functions = self.relink.running.replaced - {item.key for item in self.replaced}
        kept = {item.key for item in self.in_place}
        constants = {
            key
            for key in self.relink.running.written
            if key not in kept and key in started and started[key].kind is Kind.CONSTANT
        }
        return sorted(functions | constants)

    def include(self, item: Item) -> None:
        """Takes in an item of the new build, and all it needs that the running game lacks."""
        waiting = [item]
        while waiting:
            each = waiting.pop()
            if each.key not in self._included:
                self._included.add(each.key)
                self._sort_in(each)
                for target in self._targets(each.address, each.size):
                    waiting += self._missing(target, each)
                if each.kind is Kind.FUNCTION:
                    for _, target in self.unrelocated_branches(each):
                        waiting += self._missing(target, each)
                    waiting += self._continuation(each)

    def _sort_in(self, item: Item) -> None:
        before = self.relink.started_item(item)
        if item.kind is Kind.FUNCTION:
            self._check_code(item, before)
            if before is None:
                self.added.append(item)
            else:
                self.replaced.append(item)
                self.island(item.key)
        elif item.kind is Kind.CONSTANT:
            fits = before is not None and item.size <= before.size
            (self.in_place if fits else self.constants).append(item)
        elif self.relink.variable_home(item) is not None:
            self.in_place.append(item)
        elif item.key in self.relink.constructed:
            raise RelinkError(
                f"{item.key} is a new global with a constructor, which only runs as the game "
                f"starts; {RESTART}"
            )
        else:
            self.variables.append(item)

    def _check_code(self, item: Item, before: Item | None) -> None:
        thumb = self.relink.new.mode_at(item.address) is Mode.THUMB
        if thumb or (
            before is not None and self.relink.started.mode_at(before.address) is Mode.THUMB
        ):
            raise RelinkError(f"{item.key} is Thumb code, and only ARM code can be replaced")
        if not self._same_threads and any(
            number == _TLS_IE32 or number in _TLS_OFFSETS
            for _, _, number in self.relink.new.relocations_in(item.address, item.size)
        ):
            raise RelinkError(
                f"{item.key} uses a thread-local variable, and those have moved; {RESTART}"
            )
        if before is not None and before.size < _WORD.size:
            raise RelinkError(f"{item.key} is too short to hold a jump; {RESTART}")

    @cached_property
    def _same_threads(self) -> bool:
        started, new = self.relink.started, self.relink.new
        return (
            started.thread_layout == new.thread_layout and started.offset_table == new.offset_table
        )

    def _targets(self, address: int, size: int) -> Iterator[int]:
        """The addresses outside a range of the new build that the range refers to."""
        new = self.relink.new
        for at, kind, number in new.relocations_in(address, size):
            word: int = _WORD.unpack(new.read_bytes(at, _WORD.size))[0]
            if kind is Relocation.ADDRESS:
                target = word
            elif kind is Relocation.BRANCH:
                target = branch_target(at, word)
            elif number == _REL32:
                target = at + word & 0xFFFFFFFF
            else:
                continue
            if not address <= target < address + size:
                yield target

    def _continuation(self, item: Item) -> list[Item]:
        """The function an assembly function runs on into, when it does not end by leaving."""
        new = self.relink.new
        last = item.end - _WORD.size
        if item.size < _WORD.size or new.mode_at(last) is not Mode.ARM:
            return []
        if _leaves(_WORD.unpack(new.read_bytes(last, _WORD.size))[0]):
            return []
        following = new.item_at(item.end)
        return [following] if following is not None and following.kind is Kind.FUNCTION else []

    def _missing(self, target: int, user: Item) -> list[Item]:
        item = self.relink.new.item_at(target)
        if item is None:
            return self._missing_unnamed(target, user)
        if item.kind is not Kind.VARIABLE:
            return [] if self.relink.started_item(item) is not None else [item]
        home = self.relink.variable_home(item)
        if home is None:
            return [item]
        if home.size != item.size:
            raise RelinkError(
                f"{item.key} takes {item.size} bytes now and {home.size} in the running game, "
                f"which cannot keep its value; {RESTART}"
            )
        return []

    def _missing_unnamed(self, target: int, user: Item) -> list[Item]:
        new = self.relink.new
        segment = new.segment_at(target)
        if self._label(target) is not None or segment is None:
            return []
        if segment.writable or segment.executable:
            raise RelinkError(f"{user.key} uses memory at {target:#010x} that has no name")
        end = new.unnamed_end(target)
        text = new.text_at(target, end)
        known = None if text is None else self.relink.started.find_text(text, _alignment(target))
        if known is not None:
            self.known_texts[target] = known
            return []
        self.unnamed[target] = max(end, self.unnamed.get(target, 0))
        return [
            missing
            for inner in self._targets(target, end - target)
            for missing in self._missing(inner, user)
        ]

    def _label(self, target: int) -> int | None:
        """Where the running game has the symbol that names no item at target."""
        label = self.relink.new_shapes.label(target)
        return None if label is None else self.relink.started.labels.get(label)

    def island(self, key: Key) -> int:
        return self.islands.setdefault(key, len(self.islands))

    def settle(self) -> None:
        """Gives each part its offset in the blob, the code first."""
        self._merge_unnamed()
        offset = 0
        functions = sorted([*self.replaced, *self.added], key=lambda item: item.address)
        for item in functions:
            self.offsets[item.address] = offset
            offset = _align(offset + item.size, _WORD.size)
        for item in functions:
            for target in self._calls(item):
                if target not in self.veneers:
                    self.veneers[target] = offset
                    offset += ISLAND_SIZE
        for address, size in [
            *((item.address, item.size) for item in [*self.constants, *self.variables]),
            *((start, end - start) for start, end in self.unnamed.items()),
        ]:
            offset = _align(offset, _alignment(address))
            self.offsets[address] = offset
            offset += size
        self.size = _align(offset, 4)

    def _merge_unnamed(self) -> None:
        """Joins constants without a name that touch: code may reach one from another."""
        merged: dict[int, int] = {}
        last = -1
        for start, end in sorted(self.unnamed.items()):
            if last >= 0 and start <= merged[last]:
                merged[last] = max(merged[last], end)
            else:
                merged[start] = end
                last = start
        self.unnamed = merged

    def _calls(self, item: Item) -> Iterator[int]:
        """What an item branches to outside itself and outside the blob."""
        new = self.relink.new
        for at, kind, _ in new.relocations_in(item.address, item.size):
            if kind is Relocation.BRANCH:
                target = branch_target(at, _WORD.unpack(new.read_bytes(at, 4))[0])
                other = new.item_at(target)
                if other is None or other.address not in self.offsets:
                    yield target
        for _, target in self.unrelocated_branches(item):
            other = new.item_at(target)
            if other is None or other.address not in self.offsets:
                yield target

    def unrelocated_branches(self, item: Item) -> Iterator[tuple[int, int]]:
        """The branches out of an item that the assembler settled within a section."""
        new = self.relink.new
        relocated = {at for at, _, _ in new.relocations_in(item.address, item.size)}
        for offset, (word,) in enumerate(
            _WORD.iter_unpack(new.read_bytes(item.address, item.size & ~3))
        ):
            at = item.address + offset * _WORD.size
            if word & 0x0E000000 != 0x0A000000 or at in relocated:
                continue
            target = branch_target(at, word)
            if not item.address <= target < item.end and new.mode_at(at) is Mode.ARM:
                yield at, target

    def link(self, address: int, islands: int, islands_size: int) -> Linked:
        """The blob as it must stand at address, and the writes that put it to use."""
        linking = _Linking(self, address, islands)
        linked = linking.run()
        if len(self.islands) * ISLAND_SIZE > islands_size:
            raise RelinkError(
                f"the running game has room to replace {islands_size // ISLAND_SIZE} functions "
                f"and this needs {len(self.islands)}; {RESTART}"
            )
        return linked


class _Linking:
    """One plan, at one address."""

    def __init__(self, plan: Plan, address: int, islands: int) -> None:
        self._plan = plan
        self._relink = plan.relink
        self._new = plan.relink.new
        self._started = plan.relink.started
        self._address = address
        self._islands_at = islands

    def run(self) -> Linked:
        plan = self._plan
        blob = bytearray(plan.size)
        for item in [*plan.replaced, *plan.added, *plan.constants, *plan.variables]:
            self._place(blob, item.address, item.size, item)
        for start, end in plan.unnamed.items():
            self._place(blob, start, end - start, None)
        for target, offset in plan.veneers.items():
            struct.pack_into("<II", blob, offset, _JUMP, self._running_address(target))
        in_place = [(item.key, *self._in_place(item)) for item in plan.in_place]
        writes = [
            *((address, data) for _, address, data in in_place),
            *self._islands(),
            *self._entries(),
        ]
        code = [(self._in_blob(item.address), item) for item in [*plan.replaced, *plan.added]]
        return Linked(
            blob=bytes(blob),
            writes=tuple(writes),
            code=tuple(code),
            running=self._running(bytes(blob), in_place),
            constructors=tuple(self._constructors()),
        )

    def _constructors(self) -> Iterator[int]:
        for item in self._relink.own.constructors if self._relink.own else ():
            before = self._relink.started_item(item)
            yield self._in_blob(item.address) if before is None else before.address

    def _running(self, blob: bytes, in_place: list[tuple[Key, int, bytes]]) -> Running:
        plan = self._plan
        written = {
            key: value
            for key, value in self._relink.running.written.items()
            if key not in plan.restored
        }
        variables = self._relink.kept_homes()
        for item in plan.variables:
            offset = plan.offsets[item.address]
            variables[item.key] = Placed(self._address + offset, item.size)
            written[item.key] = zlib.crc32(blob[offset : offset + item.size])
        written |= {key: zlib.crc32(data) for key, _, data in in_place}
        replaced = frozenset(item.key for item in plan.replaced)
        return Running(dict(plan.islands), replaced, variables, written)

    def _place(self, blob: bytearray, address: int, size: int, item: Item | None) -> None:
        offset = self._plan.offsets[address]
        blob[offset : offset + size] = self._linked(address, size, self._address + offset, item)

    def _linked(self, address: int, size: int, at: int, item: Item | None) -> bytes:
        """The bytes of a range of the new build as they must stand at another address."""
        data = bytearray(self._new.read_bytes(address, size))
        for place, kind, number in self._new.relocations_in(address, size):
            offset = place - address
            word: int = _WORD.unpack_from(data, offset)[0]
            here = at + offset
            if kind is Relocation.BRANCH:
                target = branch_target(place, word)
                if address <= target < address + size:
                    continue
                word = self._branch(word, here, target)
            elif kind is Relocation.ADDRESS:
                word = self._pointer(word, address, size, at)
            elif number == _REL32:
                word = self._pointer(place + word & 0xFFFFFFFF, address, size, at) - here
            elif number == _TLS_IE32:
                word += place - self._new.labels.get(OFFSET_TABLE, 0)
                word += self._started.labels.get(OFFSET_TABLE, 0) - here
            elif number not in _TLS_OFFSETS:
                raise RelinkError(
                    f"{item.key if item else 'a constant'} holds a relocation of type {number}, "
                    f"which cannot be moved; {RESTART}"
                )
            _WORD.pack_into(data, offset, word & 0xFFFFFFFF)
        if item is not None and item.kind is Kind.FUNCTION:
            for place, target in self._plan.unrelocated_branches(item):
                offset = place - address
                word = _WORD.unpack_from(data, offset)[0]
                _WORD.pack_into(data, offset, self._branch(word, at + offset, target))
        return bytes(data)

    def _branch(self, instruction: int, at: int, target: int) -> int:
        if instruction >> 28 == 0xF:
            raise RelinkError(f"a call at {at:#010x} goes to Thumb code, which cannot be moved")
        item = self._new.item_at(target)
        if item is not None and item.address in self._plan.offsets:
            goal = self._in_blob(item.address) + target - item.address
        else:
            goal = self._running_address(target)
            if not _reaches(at, goal):
                goal = self._address + self._plan.veneers[target]
        return instruction & 0xFF000000 | (goal - at - 8) >> 2 & 0x00FFFFFF

    def _in_blob(self, address: int) -> int:
        return self._address + self._plan.offsets[address]

    def _pointer(self, target: int, address: int, size: int, at: int) -> int:
        """What a pointer to target holds. A function keeps one address for good: its first
        in the game, or its island when no earlier build had it."""
        if address <= target < address + size:
            return at + target - address
        item = self._new.item_at(target)
        if item is None:
            return self._unnamed_pointer(target)
        if item.kind is Kind.FUNCTION:
            if self._relink.started_item(item) is None and target == item.address:
                return self._island(item.key)
        elif item.address in self._plan.offsets:
            return self._in_blob(item.address) + target - item.address
        return self._running_address(target)

    def _unnamed_pointer(self, target: int) -> int:
        if target in self._plan.known_texts:
            return self._plan.known_texts[target]
        for start, end in self._plan.unnamed.items():
            if start <= target < end:
                return self._in_blob(start) + target - start
        return self._running_address(target)

    def _running_address(self, target: int) -> int:
        """Where the running game has what the new build has at target."""
        item = self._new.item_at(target)
        if item is not None:
            home = self._relink.variable_home(item)
            if home is not None:
                return home.address + target - item.address
        label = self._plan._label(target)
        if label is not None:
            return label
        if self._new.segment_at(target) is None:
            return target
        raise RelinkError(f"the running game has nothing like {target:#010x}; {RESTART}")

    def _in_place(self, item: Item) -> tuple[int, bytes]:
        home = self._relink.variable_home(item)
        if home is None:
            raise AssertionError(f"{item.key} is written in place, and has none")
        return home.address, self._linked(item.address, item.size, home.address, item)

    def _island(self, key: Key) -> int:
        return self._islands_at + self._plan.island(key) * ISLAND_SIZE

    def _islands(self) -> Iterator[tuple[int, bytes]]:
        for item in [*self._plan.replaced, *self._plan.added]:
            if item.key in self._plan.islands:
                yield (
                    self._island(item.key),
                    struct.pack("<II", _JUMP, self._in_blob(item.address)),
                )

    def _entries(self) -> Iterator[tuple[int, bytes]]:
        """What goes over the build the game started from: jumps, and what is restored."""
        for item in self._plan.replaced:
            entry = self._started.by_key[item.key].address
            island = self._island(item.key)
            if not _reaches(entry, island):
                raise RelinkError(f"{item.key} is too far from the memory for jumps; {RESTART}")
            yield entry, _WORD.pack(_BRANCH | (island - entry - 8) >> 2 & 0x00FFFFFF)
        for key in self._plan.restored:
            before = self._started.by_key[key]
            size = _WORD.size if before.kind is Kind.FUNCTION else before.size
            yield before.address, self._started.read_bytes(before.address, size)


def _leaves(instruction: int) -> bool:
    """Whether the code after an instruction runs only if something branches to it.

    A call counts, as the last one of a compiled function is to one that never returns.
    """
    if instruction >> 28 != 0xE:
        return False
    branches = instruction & 0x0E000000 == 0x0A000000 or instruction & 0x0FFFFFD0 == 0x012FFF10
    loads_pc = instruction & 0x0E108000 == 0x08108000 or instruction & 0x0C10F000 == 0x0410F000
    moves_to_pc = instruction & 0x0DE0F000 == 0x01A0F000
    return branches or loads_pc or moves_to_pc


def _reaches(at: int, target: int) -> bool:
    return -_BRANCH_REACH <= target - (at + 8) < _BRANCH_REACH


def _align(value: int, alignment: int) -> int:
    return (value + alignment - 1) & -alignment


def _alignment(address: int) -> int:
    """The most that the new build's address shows a part may need."""
    return min(address & -address, _MOST_ALIGNMENT)

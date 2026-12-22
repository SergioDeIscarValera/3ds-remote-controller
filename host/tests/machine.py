"""A 3DS game's memory with an ARM processor, to run what a reload puts there."""

import struct
from collections.abc import Callable, Iterable
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, UC_PROT_ALL, Uc
from unicorn.arm_const import (
    UC_ARM_REG_C1_C0_2,
    UC_ARM_REG_FPEXC,
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_SP,
)

from rc3ds.image import Image

RELOAD_GAMES = Path(__file__).parent / "data" / "reload"

HEAP = 0x08000000
HEAP_SIZE = 0x100000
ISLANDS = 0x00180000
ISLANDS_SIZE = 0x1000
_STACK = HEAP + 0x8000
_RETURN = HEAP + HEAP_SIZE - 0x1000
_MOST_INSTRUCTIONS = 100_000


def game(name: str) -> Image:
    return Image.read(RELOAD_GAMES / f"{name}.elf")


class Machine:
    def __init__(self, image: Image) -> None:
        self.image = image
        self._cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self._cpu.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20)
        self._cpu.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        self._cpu.mem_map(0x00100000, 0x10000, UC_PROT_ALL)
        self._cpu.mem_map(HEAP, HEAP_SIZE, UC_PROT_ALL)
        self._cpu.mem_map(ISLANDS, ISLANDS_SIZE, UC_PROT_ALL)
        for segment in image.segments:
            self.write(segment.address, segment.data)

    def read(self, address: int, size: int) -> bytes:
        return bytes(self._cpu.mem_read(address, size))

    def write(self, address: int, data: bytes) -> None:
        self._cpu.mem_write(address, data)

    def apply(self, writes: Iterable[tuple[int, bytes]]) -> None:
        for address, data in writes:
            self.write(address, data)
        self._cpu.ctl_flush_tb()

    def call(self, name: str, *arguments: int) -> int:
        """Calls a function by the address it has in the build the game started from."""
        return self.call_at(self.address(name), *arguments)

    def call_at(self, address: int, *arguments: int) -> int:
        for index, value in enumerate(arguments):
            self._cpu.reg_write(UC_ARM_REG_R0 + index, value)
        self._cpu.reg_write(UC_ARM_REG_SP, _STACK)
        self._cpu.reg_write(UC_ARM_REG_LR, _RETURN)
        self._cpu.emu_start(address, _RETURN, count=_MOST_INSTRUCTIONS)
        result: int = self._cpu.reg_read(UC_ARM_REG_R0)
        return result

    def answer(self, address: int, act: Callable[[int, int, int, int], tuple[int, int]]) -> None:
        """Runs act for the code at address, with r0 to r2 and the stack pointer. It gives
        what r0 becomes, and the address to go on at: 0 to return."""

        def run(cpu: Uc, at: int, size: int, context: object) -> None:
            r0, r1, r2 = (cpu.reg_read(UC_ARM_REG_R0 + index) for index in range(3))
            result, following = act(r0, r1, r2, cpu.reg_read(UC_ARM_REG_SP))
            cpu.reg_write(UC_ARM_REG_R0, result)
            cpu.reg_write(UC_ARM_REG_PC, following or cpu.reg_read(UC_ARM_REG_LR))

        self._cpu.hook_add(UC_HOOK_CODE, run, None, address, address)

    def address(self, name: str) -> int:
        return next(item.address for item in self.image.items if str(item.key) == name)

    def word(self, name: str) -> int:
        return self.word_at(self.address(name))

    def word_at(self, address: int) -> int:
        value: int = struct.unpack("<I", self.read(address, 4))[0]
        return value

    def text_at(self, address: int) -> str:
        return self.read(address, 64).split(b"\0")[0].decode()

"""The code that a debugger puts in place of an instruction, against that instruction."""

import random
import struct

import pytest
from unicorn import UC_ARCH_ARM, UC_MODE_ARM, UC_PROT_ALL, Uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR,
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_SP,
)

from rc3ds.hooks import MOST_STOP_SIZE, Code, Place, stop_stub
from rc3ds.image import Key, Mode
from tests.machine import game

AT = 0x100100
STUB = 0x00140000
HERE = 0x00148000
DATA = 0x00160000
STACK = 0x00170000
SIZE = 0x200000
NUMBER = 7
ROUNDS = 40
REGISTERS = [*(UC_ARM_REG_R0 + index for index in range(13)), UC_ARM_REG_SP, UC_ARM_REG_LR]
COMES_BACK = 0xE12FFF1E  # bx lr
INSTRUCTIONS = (
    0xE3A01001,  # mov r1, #1
    0xE0903001,  # adds r3, r0, r1
    0x00411002,  # subeq r1, r1, r2
    0xE5941000,  # ldr r1, [r4]
    0xE5841000,  # str r1, [r4]
    0xE92D4010,  # push {r4, lr}
    0xE8BD0030,  # pop {r4, r5}
    0xEA000040,  # b
    0x0A000040,  # beq
    0xEB000040,  # bl
    0x1B000040,  # blne
    0xE12FFF33,  # blx r3
    0xE12FFF1E,  # bx lr
    0x112FFF1E,  # bxne lr
    0xE28F1010,  # add r1, pc, #16
    0xE59F1008,  # ldr r1, [pc, #8]
    0xE08FF103,  # add pc, pc, r3, lsl #2
    0x908FF103,  # addls pc, pc, r3, lsl #2
    0x908FF100,  # addls pc, pc, r0, lsl #2
    0xE79FF103,  # ldr pc, [pc, r3, lsl #2]
    0x979FF103,  # ldrls pc, [pc, r3, lsl #2]
    0x979FF100,  # ldrls pc, [pc, r0, lsl #2]
)


@pytest.fixture(scope="module")
def cpu() -> Uc:
    machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    machine.mem_map(0, SIZE, UC_PROT_ALL)
    return machine


def run(cpu: Uc, start: int, values: list[int], flags: int, ends: set[int]) -> list[int]:
    """Runs from an address up to one of those where it ends, and tells every register then."""
    for register, value in zip(REGISTERS, values, strict=True):
        cpu.reg_write(register, value)
    cpu.reg_write(UC_ARM_REG_CPSR, flags)
    cpu.reg_write(UC_ARM_REG_PC, start)
    for _ in range(40):
        cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0, count=1)
        if cpu.reg_read(UC_ARM_REG_PC) in ends or start == AT:
            break
    return [cpu.reg_read(each) for each in (*REGISTERS, UC_ARM_REG_PC, UC_ARM_REG_CPSR)]


@pytest.mark.parametrize("instruction", INSTRUCTIONS, ids=hex)
def test_the_game_goes_on_as_if_it_had_run_the_instruction_itself(
    cpu: Uc, instruction: int
) -> None:
    chance = random.Random(3)
    around = [AT + 4 * chance.randrange(4, 32) for _ in range(64)]
    code = struct.pack("<65I", instruction, *around)
    place = Place(Code(Key("function"), AT, code), 0)
    stub = stop_stub(place, NUMBER, HERE)
    assert stub is not None
    assert len(stub) <= MOST_STOP_SIZE
    cpu.mem_write(AT, code)
    cpu.mem_write(STUB, stub)
    cpu.mem_write(HERE, struct.pack("<I", COMES_BACK))
    cpu.mem_write(DATA, chance.randbytes(256))
    cpu.ctl_flush_tb()
    for _ in range(ROUNDS):
        values = [DATA + 4 * chance.randrange(8) for _ in REGISTERS]
        values[0], values[3] = (chance.randrange(12) for _ in range(2))
        if instruction == 0xE12FFF33:
            values[3] = AT + 0x80
        values[13], values[14] = STACK, AT + 0x90
        flags = chance.randrange(16) << 28 | 0x1D3
        expected = run(cpu, AT, values, flags, set())
        assert run(cpu, STUB, values, flags, {expected[15]}) == expected


@pytest.mark.parametrize("name", ["second", "objects"])
def test_no_stop_takes_more_room_than_is_set_apart_for_it(name: str) -> None:
    image = game(name)
    for item in image.items:
        if image.mode_at(item.address) is not Mode.ARM:
            continue
        code = Code(item.key, item.address, image.read_bytes(item.address, item.size & -4))
        for offset in range(0, len(code.data), 4):
            stub = stop_stub(Place(code, offset), NUMBER, HERE)
            assert stub is None or len(stub) <= MOST_STOP_SIZE

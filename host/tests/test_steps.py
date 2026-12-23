"""Where instructions lead, against an emulated ARM11."""

import random
import struct
from collections.abc import Iterator

import pytest
from unicorn import UC_ARCH_ARM, UC_MODE_ARM, UC_PROT_ALL, Uc, UcError
from unicorn.arm_const import (
    UC_ARM_REG_C1_C0_2,
    UC_ARM_REG_CPSR,
    UC_ARM_REG_FPEXC,
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_SP,
    UC_CPU_ARM_1176,
)

from rc3ds import arm, steps
from rc3ds.image import Mode
from tests.machine import game

AT = 0x100100
SIZE = 0x200000
ROUNDS = 6
SEVEN = 0x00100700
REGISTERS = [*(UC_ARM_REG_R0 + index for index in range(13)), UC_ARM_REG_SP, UC_ARM_REG_LR]
INSTRUCTIONS = (
    0xEA000040,  # b
    0x0A000040,  # beq
    0x9AFFFFC0,  # bls backwards
    0xEB000040,  # bl
    0xE12FFF33,  # blx r3
    0xE12FFF1E,  # bx lr
    0x112FFF1E,  # bxne lr
    0xE8BD8010,  # pop {r4, pc}
    0xC8BD8010,  # popgt {r4, pc}
    0xE8948001,  # ldm r4, {r0, pc}
    0xE9948001,  # ldmib r4, {r0, pc}
    0xE8148001,  # ldmda r4, {r0, pc}
    0xE9148001,  # ldmdb r4, {r0, pc}
    0xE59FF010,  # ldr pc, [pc, #16]
    0xE51FF004,  # ldr pc, [pc, #-4]
    0xE79FF103,  # ldr pc, [pc, r3, lsl #2]
    0x979FF103,  # ldrls pc, [pc, r3, lsl #2]
    0xE49DF004,  # ldr pc, [sp], #4
    0xE1A0F00E,  # mov pc, lr
    0xE08FF103,  # add pc, pc, r3, lsl #2
    0xE28FF010,  # add pc, pc, #16
    0xE24EF004,  # sub pc, lr, #4
    0xE5941000,  # ldr r1, [r4]
    0xE0811002,  # add r1, r1, r2
    0xE5841000,  # str r1, [r4]
    0xE320F000,  # nop
)


@pytest.fixture(scope="module")
def cpu() -> Uc:
    machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    machine.ctl_set_cpu_model(UC_CPU_ARM_1176)
    machine.mem_map(0, SIZE, UC_PROT_ALL)
    machine.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20)
    machine.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
    chance = random.Random(3)
    addresses = [AT + 4 * chance.randrange(0x1000) for _ in range(SIZE // 4)]
    machine.mem_write(0, struct.pack(f"<{len(addresses)}I", *addresses))
    return machine


def check(cpu: Uc, instruction: int, chance: random.Random) -> bool:
    """Compares where some rounds of an instruction lead; false when none ran."""
    cpu.mem_write(AT, struct.pack("<I", instruction))
    cpu.ctl_flush_tb()
    ran = False
    for _ in range(ROUNDS):
        values = [AT + 4 * chance.randrange(0x4000) for _ in REGISTERS]
        values[3] = chance.randrange(16)
        flags = chance.randrange(16) << 28 | 0x10
        for register, value in zip(REGISTERS, values, strict=True):
            cpu.reg_write(register, value)
        cpu.reg_write(UC_ARM_REG_CPSR, flags)
        target = steps.following(AT, instruction, [*values, AT, flags])
        address = target.address
        if target.is_in_memory:
            address = struct.unpack("<I", cpu.mem_read(address, 4))[0]
        try:
            cpu.emu_start(AT, SIZE, count=1)
        except UcError:
            continue
        assert address & ~1 == cpu.reg_read(UC_ARM_REG_PC) & ~1, hex(instruction)
        ran = True
    return ran


@pytest.mark.parametrize("instruction", INSTRUCTIONS, ids=hex)
def test_where_an_instruction_leads_is_told(cpu: Uc, instruction: int) -> None:
    assert check(cpu, instruction, random.Random(3))


def instructions_of(name: str) -> Iterator[int]:
    image = game(name)
    for offset in range(0, len(image.code.data) & ~3, 4):
        if image.mode_at(image.code.address + offset) is Mode.ARM:
            yield struct.unpack_from("<I", image.code.data, offset)[0]


@pytest.mark.parametrize("name", ["second", "objects"])
def test_every_instruction_of_a_game_leads_where_it_is_told(cpu: Uc, name: str) -> None:
    chance = random.Random(3)
    for instruction in instructions_of(name):
        check(cpu, instruction, chance)


@pytest.mark.parametrize(
    ("instruction", "goes_on", "goes_anywhere"),
    [
        pytest.param(0xEA000040, False, False, id="b"),
        pytest.param(0x0A000040, True, False, id="beq"),
        pytest.param(0xEB000040, True, False, id="bl"),
        pytest.param(0xE12FFF33, True, True, id="blx r3"),
        pytest.param(0xE12FFF1E, False, True, id="bx lr"),
        pytest.param(0xE8BD8010, False, True, id="pop {r4, pc}"),
        pytest.param(0x979FF103, True, True, id="ldrls pc, [pc, r3, lsl #2]"),
        pytest.param(0xE1A0F00E, False, True, id="mov pc, lr"),
        pytest.param(0xE8BD4010, True, False, id="pop {r4, lr}"),
        pytest.param(0xE15F000F, True, False, id="cmp pc, pc"),
        pytest.param(0xE5941000, True, False, id="ldr r1, [r4]"),
        pytest.param(0xF5D1F000, True, False, id="pld [r1]"),
    ],
)
def test_what_may_come_after_an_instruction_is_told(
    instruction: int, goes_on: bool, goes_anywhere: bool
) -> None:
    assert steps.goes_on(instruction) is goes_on
    assert steps.goes_anywhere(instruction) is goes_anywhere


def test_the_flags_tell_which_instructions_run() -> None:
    n, z, c, v = 1 << 31, 1 << 30, 1 << 29, 1 << 28

    def running(cpsr: int) -> set[int]:
        return {condition for condition in range(15) if steps.runs(condition, cpsr)}

    eq, ne, cs, cc, mi, pl, vs, vc, hi, ls, ge, lt, gt, le, al = range(15)
    assert running(0) == {ne, cc, pl, vc, ls, ge, gt, al}
    assert running(z | c) == {eq, cs, pl, vc, ls, ge, le, al}
    assert running(n | c) == {ne, cs, mi, vc, hi, lt, le, al}
    assert running(n | v) == {ne, cc, mi, vs, ls, ge, gt, al}
    assert arm.JUMP >> 28 in running(0)

"""Following a value back, and the registers that instructions change, against an emulated ARM11."""

import random
import struct
from collections.abc import Iterator

import pytest
from unicorn import UC_ARCH_ARM, UC_MODE_ARM, UC_PROT_ALL, Uc, UcError
from unicorn.arm_const import (
    UC_ARM_REG_C1_C0_2,
    UC_ARM_REG_FPEXC,
    UC_ARM_REG_LR,
    UC_ARM_REG_R0,
    UC_ARM_REG_S0,
    UC_ARM_REG_SP,
    UC_CPU_ARM_1176,
)

from rc3ds import arm, registers
from rc3ds.image import Mode
from tests.machine import game

AT = 0x100
DATA, DATA_SIZE = 0x100000, 0x100000
ROUNDS = 4
CORE = [*(UC_ARM_REG_R0 + index for index in range(13)), UC_ARM_REG_SP, UC_ARM_REG_LR]
SINGLES = [UC_ARM_REG_S0 + index for index in range(32)]
INSTRUCTIONS = (
    0xE0843005,  # add r3, r4, r5
    0xE1530004,  # cmp r3, r4
    0xE0030594,  # mul r3, r4, r5
    0xE0843596,  # umull r3, r4, r6, r5
    0xE1020187,  # smlabb r2, r7, r1, r0
    0xE1430584,  # smlalbb r0, r3, r4, r5
    0xE10F3000,  # mrs r3, cpsr
    0xE16F3F14,  # clz r3, r4
    0xE4943004,  # ldr r3, [r4], #4
    0xE5B43004,  # ldr r3, [r4, #4]!
    0xE5A43004,  # str r3, [r4, #4]!
    0xE1C420D8,  # ldrd r2, [r4, #8]
    0xE1D430B8,  # ldrh r3, [r4, #8]
    0xE1C430B8,  # strh r3, [r4, #8]
    0xE8B4000B,  # ldm r4!, {r0, r1, r3}
    0xE8A4000B,  # stm r4!, {r0, r1, r3}
    0xE6EF3074,  # uxtb r3, r4
    0xE753F514,  # smmul r3, r4, r5
    0xEE1D3F70,  # mrc p15, 0, r3, c13, c0, 3
    0xED947A02,  # vldr s14, [r4, #8]
    0xED947B02,  # vldr d7, [r4, #8]
    0xECB47A03,  # vldm r4!, {s14-s16}
    0xEE377A87,  # vadd.f32 s14, s15, s14
    0xEE377B06,  # vadd.f64 d7, d7, d6
    0xEEB47A67,  # vcmp.f32 s14, s15
    0xEEBD7AE7,  # vcvt.s32.f32 s14, s15
    0xEEFD7BC6,  # vcvt.s32.f64 s15, d6
    0xEEB77AE7,  # vcvt.f64.f32 d7, s15
    0xEEF77BC6,  # vcvt.f32.f64 s15, d6
    0xEE073A90,  # vmov s15, r3
    0xEE173A90,  # vmov r3, s15
    0xEC532B17,  # vmov r2, r3, d7
    0xEC432B17,  # vmov d7, r2, r3
)


@pytest.fixture(scope="module")
def cpu() -> Uc:
    machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    machine.ctl_set_cpu_model(UC_CPU_ARM_1176)
    machine.mem_map(0, DATA + 2 * DATA_SIZE, UC_PROT_ALL)
    machine.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20)
    machine.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
    return machine


def changed(cpu: Uc, instruction: int, chance: random.Random) -> set[int]:
    """The registers that differ after an instruction, over some rounds."""
    cpu.mem_write(AT, struct.pack("<I", instruction))
    cpu.ctl_flush_tb()
    known = [*CORE, *SINGLES]
    numbers = [*range(15), *range(registers.FIRST_SINGLE, registers.FIRST_SINGLE + 32)]
    found: set[int] = set()
    for _ in range(ROUNDS):
        values = [DATA + 8 * chance.randrange(DATA_SIZE // 8) for _ in CORE]
        values += [
            int.from_bytes(struct.pack("<f", chance.uniform(-50, 50)), "little") for _ in SINGLES
        ]
        for register, value in zip(known, values, strict=True):
            cpu.reg_write(register, value)
        try:
            cpu.emu_start(AT, AT + 4, count=1)
        except UcError:
            continue
        found |= {
            number
            for number, register, value in zip(numbers, known, values, strict=True)
            if cpu.reg_read(register) != value
        }
    return found


@pytest.mark.parametrize("instruction", INSTRUCTIONS, ids=hex)
def test_the_registers_that_an_instruction_changes_are_told(cpu: Uc, instruction: int) -> None:
    assert changed(cpu, instruction, random.Random(1)) == registers.written(instruction)


def instructions_of(name: str) -> Iterator[int]:
    image = game(name)
    for offset in range(0, len(image.code.data) & ~3, 4):
        if image.mode_at(image.code.address + offset) is Mode.ARM:
            yield struct.unpack_from("<I", image.code.data, offset)[0]


@pytest.mark.parametrize("name", ["second", "objects"])
def test_no_register_that_a_game_changes_is_missing(cpu: Uc, name: str) -> None:
    chance = random.Random(1)
    for instruction in instructions_of(name):
        if arm.is_a_branch(instruction) or arm.is_a_call(instruction):
            continue
        always = instruction & 0x0FFFFFFF | 0xE0000000
        missing = changed(cpu, always, chance) - registers.written(always)
        assert not missing, hex(instruction)


def test_a_value_is_followed_back_to_where_it_was_worked_out() -> None:
    code = (
        0xE5941004,  # ldr r1, [r4, #4]
        0xE3500000,  # cmp r0, #0
        0x12811001,  # addne r1, r1, #1
        0xE1A02003,  # mov r2, r3
        0xE5841004,  # str r1, [r4, #4]
        0xE12FFF1E,  # bx lr
    )

    assert registers.origins(code, 4) == {0, 2}


def test_a_value_is_followed_around_a_loop_and_not_through_what_replaces_it() -> None:
    code = (
        0xE3A01000,  # mov r1, #0
        0xE3A01001,  # mov r1, #1
        0xE5841004,  # str r1, [r4, #4]
        0xE2811001,  # add r1, r1, #1
        0xE3510008,  # cmp r1, #8
        0x1AFFFFFB,  # bne the store
        0xE12FFF1E,  # bx lr
    )

    assert registers.origins(code, 2) == {1, 3}


def test_a_double_comes_from_all_that_gave_its_halves() -> None:
    code = (
        0xEE073A10,  # vmov s14, r3
        0xEE074A90,  # vmov s15, r4
        0xED847B02,  # vstr d7, [r4, #8]
    )

    assert registers.origins(code, 2) == {0, 1}


def test_what_a_call_returned_comes_from_the_call() -> None:
    code = (
        0xE3A00007,  # mov r0, #7
        0xEB000100,  # bl a function
        0xE5840004,  # str r0, [r4, #4]
    )

    assert registers.origins(code, 2) == {1}

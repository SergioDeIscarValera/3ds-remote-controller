import struct

import pytest
from unicorn import UC_ARCH_ARM, UC_MODE_ARM, UC_PROT_ALL, Uc
from unicorn.arm_const import (
    UC_ARM_REG_C1_C0_2,
    UC_ARM_REG_D0,
    UC_ARM_REG_D1,
    UC_ARM_REG_FPEXC,
    UC_ARM_REG_LR,
    UC_ARM_REG_R0,
    UC_ARM_REG_SP,
)

from rc3ds import arm

CODE = 0x1000
ELSEWHERE = 0x2000
DATA = 0x3000
RETURN = 0x4000
LITERAL = 12
RETURNS = 0xE12FFF1E
AFTER = (
    0xE3A05007,  # mov r5, #7
    RETURNS,
    0xE3A05009,  # mov r5, #9, where the branches go
    RETURNS,
    0x11223344,
    0x55667788,
    0x99AABBCC,
)


def outcome(address: int, words: tuple[int, ...]) -> list[int]:
    """What the registers hold after code that runs from address."""
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0, 0x10000, UC_PROT_ALL)
    cpu.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20)
    cpu.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
    if address != CODE:
        cpu.mem_write(CODE + 4, struct.pack(f"<{len(AFTER)}I", *AFTER))
    cpu.mem_write(address, struct.pack(f"<{len(words)}I", *words))
    cpu.mem_write(DATA, bytes(range(64)))
    cpu.reg_write(UC_ARM_REG_R0 + 1, DATA)
    cpu.reg_write(UC_ARM_REG_R0 + 2, 5)
    cpu.reg_write(UC_ARM_REG_SP, DATA + 0x800)
    cpu.reg_write(UC_ARM_REG_LR, RETURN)
    cpu.emu_start(address, RETURN, count=20)
    registers = [UC_ARM_REG_R0 + index for index in range(8)]
    return [
        cpu.reg_read(each) for each in [*registers, UC_ARM_REG_SP, UC_ARM_REG_D0, UC_ARM_REG_D1]
    ]


@pytest.mark.parametrize(
    "instruction",
    [
        pytest.param(0xEA000001, id="b"),
        pytest.param(0x0A000001, id="beq"),
        pytest.param(0x1A000001, id="bne"),
        pytest.param(0xE59F300C, id="ldr r3, [pc, #12]"),
        pytest.param(0x159F300C, id="ldrne r3, [pc, #12]"),
        pytest.param(0x059F300C, id="ldreq r3, [pc, #12]"),
        pytest.param(0xED9F0A03, id="vldr s0, [pc, #12]"),
        pytest.param(0xED9F1B03, id="vldr d1, [pc, #12]"),
        pytest.param(0xE28F300C, id="add r3, pc, #12"),
        pytest.param(0xE24F3B01, id="sub r3, pc, #1024"),
        pytest.param(0xE92D4010, id="push {r4, lr}"),
        pytest.param(0xE1A0300D, id="mov r3, sp"),
        pytest.param(0xE1A03211, id="lsl r3, r1, r2"),
        pytest.param(0xE6EF3071, id="uxtb r3, r1"),
        pytest.param(0xE16F3F11, id="clz r3, r1"),
        pytest.param(0xE0030291, id="mul r3, r1, r2"),
        pytest.param(0xE1630281, id="smulbb r3, r1, r2"),
        pytest.param(0xE3510000, id="cmp r1, #0"),
        pytest.param(0xE3E03000, id="mvn r3, #0"),
        pytest.param(0xE320F000, id="nop"),
        pytest.param(0xE1D130B0, id="ldrh r3, [r1]"),
        pytest.param(0xE1C120F0, id="strd r2, [r1]"),
        pytest.param(0xF5D1F000, id="pld [r1]"),
        pytest.param(0xEE001A10, id="vmov s0, r1"),
        pytest.param(0xED2D8B02, id="vpush {d8}"),
        pytest.param(RETURNS, id="bx lr"),
    ],
)
def test_an_instruction_does_the_same_from_another_place(instruction: int) -> None:
    code = (instruction, *AFTER)

    moved = arm.moved(instruction, CODE, struct.pack(f"<{len(code)}I", *code), LITERAL)

    assert moved is not None
    there, loaded = moved
    words = struct.unpack(f"<{len(loaded) // 4}I", loaded)
    assert outcome(ELSEWHERE, (there, arm.JUMP, CODE + 4, *words)) == outcome(CODE, code)


@pytest.mark.parametrize(
    "instruction",
    [
        pytest.param(0xEF000028, id="svc 0x28"),
        pytest.param(0xEE1D3F70, id="mrc p15, 0, r3, c13, c0, 3"),
        pytest.param(0xE328F20F, id="msr cpsr_f, #0xf0000000"),
        pytest.param(0xE331000F, id="teq r1, #15"),
    ],
)
def test_what_does_not_look_at_its_place_moves_as_it_is(instruction: int) -> None:
    assert arm.moved(instruction, CODE, bytes(32), LITERAL) == (instruction, b"")


@pytest.mark.parametrize(
    "instruction",
    [
        pytest.param(0xEBFFFFE2, id="bl"),
        pytest.param(0xFAFFFFE2, id="blx"),
        pytest.param(0xE12FFF33, id="blx r3"),
        pytest.param(0xE1A0000F, id="mov r0, pc"),
        pytest.param(0xE08F0001, id="add r0, pc, r1"),
        pytest.param(0xE35F0000, id="cmp pc, #0"),
        pytest.param(0xE79F0001, id="ldr r0, [pc, r1]"),
        pytest.param(0xE5DF300C, id="ldrb r3, [pc, #12]"),
        pytest.param(0xE1DF00B4, id="ldrh r0, [pc, #4]"),
        pytest.param(0xE1CF00D4, id="ldrd r0, [pc, #4]"),
        pytest.param(0xE581F000, id="str pc, [r1]"),
        pytest.param(0xE92D8010, id="push {r4, pc}"),
        pytest.param(0xE59F3100, id="ldr r3, [pc, #256], which lies outside the code"),
    ],
)
def test_what_depends_on_its_place_stays(instruction: int) -> None:
    assert arm.moved(instruction, CODE, bytes(32), LITERAL) is None


def test_a_branch_goes_as_far_as_24_bits_of_words_do() -> None:
    assert arm.branch_target(0x100000, arm.branch(0x100000, 0x100100)) == 0x100100
    assert arm.branch_target(0x100100, arm.branch(0x100100, 0x100000)) == 0x100000
    assert arm.reaches(0x100000, 0x100000 + 8 + 0x01FFFFFC)
    assert not arm.reaches(0x100000, 0x100000 + 8 + 0x02000000)
    assert not arm.reaches(0x08000000, 0x00100000)


@pytest.mark.parametrize(
    ("instruction", "what"),
    [
        pytest.param(0xE5801004, "store", id="str r1, [r0, #4]"),
        pytest.param(0x15801004, "store", id="strne r1, [r0, #4]"),
        pytest.param(0xE7801002, "store", id="str r1, [r0, r2]"),
        pytest.param(0xE5C01000, "store", id="strb r1, [r0]"),
        pytest.param(0xE1C010B0, "store", id="strh r1, [r0]"),
        pytest.param(0xE1C020F0, "store", id="strd r2, [r0]"),
        pytest.param(0xE8A0000E, "store", id="stm r0!, {r1, r2, r3}"),
        pytest.param(0xED800A00, "store", id="vstr s0, [r0]"),
        pytest.param(0xECA00B04, "store", id="vstm r0!, {d0, d1}"),
        pytest.param(0xE1802F91, "store", id="strex r2, r1, [r0]"),
        pytest.param(0xE1012090, "store", id="swp r2, r0, [r1]"),
        pytest.param(0xE5901004, "load", id="ldr r1, [r0, #4]"),
        pytest.param(0xE1D010B0, "load", id="ldrh r1, [r0]"),
        pytest.param(0xE1C020D0, "load", id="ldrd r2, [r0]"),
        pytest.param(0xE890000E, "load", id="ldm r0, {r1, r2, r3}"),
        pytest.param(0xED900A00, "load", id="vldr s0, [r0]"),
        pytest.param(0xEB000010, "call", id="bl"),
        pytest.param(0x0B000010, "call", id="bleq"),
        pytest.param(0xFA000010, "call", id="blx to Thumb"),
        pytest.param(0xE12FFF33, "call", id="blx r3"),
        pytest.param(0xEA000010, None, id="b"),
        pytest.param(0xE12FFF13, None, id="bx r3"),
        pytest.param(0xE0030291, None, id="mul r3, r1, r2"),
        pytest.param(0xE0832491, None, id="umull r2, r3, r1, r4"),
        pytest.param(0xE6EF3071, None, id="uxtb r3, r1"),
        pytest.param(0xE0811002, None, id="add r1, r1, r2"),
        pytest.param(0xEC432B17, None, id="vmov d7, r2, r3"),
        pytest.param(0xEE377A87, None, id="vadd.f32 s14, s15, s14"),
        pytest.param(0xF5D1F000, None, id="pld [r1]"),
    ],
)
def test_what_an_instruction_does_with_memory_is_told(instruction: int, what: str | None) -> None:
    found = {
        "store": arm.is_a_store(instruction),
        "load": arm.is_a_load(instruction),
        "call": arm.is_a_call(instruction),
    }

    assert [name for name, does in found.items() if does] == ([what] if what else [])


@pytest.mark.parametrize("instruction", [0xEB000100, 0xE12FFF33], ids=["bl", "blx r3"])
def test_a_call_from_another_place_goes_and_returns_where_it_did(instruction: int) -> None:
    called = arm.branch_target(CODE, 0xEB000100)
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0, 0x10000, UC_PROT_ALL)
    moved = arm.moved_call(instruction, CODE, 3 * arm.WORD_SIZE, 5 * arm.WORD_SIZE)
    assert moved is not None
    first, second, literal = moved
    words = (first, second, arm.JUMP, CODE + 4, 0, 0)
    cpu.mem_write(ELSEWHERE, struct.pack("<6I", *words) + literal)
    cpu.reg_write(UC_ARM_REG_R0 + 3, called)

    cpu.emu_start(ELSEWHERE, called, count=5)

    assert cpu.reg_read(UC_ARM_REG_LR) == CODE + 4

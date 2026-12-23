#!/usr/bin/env bash
# Builds the ELFs the tests of source lines read, with devkitARM, and beside each what
# addr2line tells of every instruction.
set -euo pipefail

cd "$(dirname "$0")"

build() {
  local output="$1"
  shift
  "$DEVKITARM/bin/arm-none-eabi-g++" -O2 -march=armv6k -mtune=mpcore -mfloat-abi=hard \
    -mtp=soft -mword-relocations -fdebug-prefix-map="$PWD"=/game \
    -fno-exceptions -fno-rtti -fdata-sections -ffunction-sections \
    -specs=3dsx.specs -nostartfiles -nodefaultlibs \
    -Wl,-e,main,--no-gc-sections,--defsym=__sync_synchronize_dmb=0 "$@" game.cpp -o "$output.elf"
  "$DEVKITARM/bin/arm-none-eabi-objdump" -d "$output.elf" |
    sed -n 's/^ *\([0-9a-f]*\):.*/0x\1/p' |
    "$DEVKITARM/bin/arm-none-eabi-addr2line" -a -f -i -C -e "$output.elf" >"$output.lines"
}

build dwarf5 -gdwarf-5
build dwarf4 -gdwarf-4

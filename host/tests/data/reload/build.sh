#!/usr/bin/env bash
# Builds the ELFs the reload tests read, with devkitARM and the flags probe.mk gives games.
set -euo pipefail

cd "$(dirname "$0")"

build() {
  local output="$1"
  shift
  "$DEVKITARM/bin/arm-none-eabi-gcc" -O2 -march=armv6k -mtune=mpcore -mfloat-abi=hard -mtp=soft \
    -mword-relocations -flive-patching=inline-only-static -fno-inline-functions-called-once \
    -fno-section-anchors -ffunction-sections -fdata-sections \
    -specs=3dsx.specs -nostartfiles -nodefaultlibs \
    -Wl,--no-gc-sections,-e,main,--defsym=__rc3ds_reload__=1,--defsym=__sync_synchronize_dmb=0 "$@" game.c -o "$output"
}

build first.elf
build second.elf -DCHANGED
build wider.elf -DCHANGED -DWIDER
build loop.elf -DLOOPS_DIFFERENTLY

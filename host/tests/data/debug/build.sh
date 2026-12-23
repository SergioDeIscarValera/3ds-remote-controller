#!/usr/bin/env bash
# Builds the ELF the debugger tests run, with devkitARM and the flags probe.mk gives games.
set -euo pipefail

cd "$(dirname "$0")"

"$DEVKITARM/bin/arm-none-eabi-gcc" -g -fdebug-prefix-map="$PWD"=. -O2 -march=armv6k \
  -mtune=mpcore -mfloat-abi=hard -mtp=soft -mword-relocations \
  -flive-patching=inline-only-static -fno-inline-functions-called-once \
  -fno-section-anchors -ffunction-sections -fdata-sections \
  -specs=3dsx.specs -nostartfiles -nodefaultlibs \
  -Wl,--no-gc-sections,-e,main,--defsym=__sync_synchronize_dmb=0 \
  game.c -o game.elf

#!/usr/bin/env bash
# Builds the ELFs the reload tests read, with devkitARM and the flags probe.mk gives games.
set -euo pipefail

cd "$(dirname "$0")"

build() {
  local compiler="$1" source="$2" output="$3"
  shift 3
  "$DEVKITARM/bin/arm-none-eabi-$compiler" -g -fdebug-prefix-map="$PWD"=. -O2 -march=armv6k \
    -mtune=mpcore -mfloat-abi=hard -mtp=soft -mword-relocations \
    -flive-patching=inline-only-static -fno-inline-functions-called-once \
    -fno-section-anchors -ffunction-sections -fdata-sections \
    -specs=3dsx.specs -nostartfiles -nodefaultlibs \
    -Wl,--no-gc-sections,-e,main,--defsym=__rc3ds_reload__=1,--defsym=__sync_synchronize_dmb=0 \
    "$@" "$source" -o "$output"
}

build gcc game.c first.elf
build gcc game.c second.elf -DCHANGED
build gcc game.c wider.elf -DCHANGED -DWIDER
build gcc game.c loop.elf -DLOOPS_DIFFERENTLY
build g++ objects.cpp objects.elf -fuse-cxa-atexit -fno-exceptions -fno-rtti
build g++ objects.cpp objects_changed.elf -fuse-cxa-atexit -fno-exceptions -fno-rtti -DCHANGED

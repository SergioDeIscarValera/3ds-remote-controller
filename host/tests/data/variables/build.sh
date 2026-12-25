#!/usr/bin/env bash
# Builds the ELFs the tests of variables read, with devkitARM.
set -euo pipefail

cd "$(dirname "$0")"

build() {
  local output="$1"
  shift
  "$DEVKITARM/bin/arm-none-eabi-g++" -g -O2 -march=armv6k -mtune=mpcore -mfloat-abi=hard \
    -mtp=soft -mword-relocations -flive-patching=inline-only-static \
    -fdebug-prefix-map="$PWD"=. -fdebug-prefix-map="$DEVKITPRO"=/opt/devkitpro \
    -fno-exceptions -fno-rtti -fdata-sections -ffunction-sections \
    -specs=3dsx.specs -nostartfiles -nodefaultlibs \
    -Wl,-e,main,--defsym=__rc3ds_reload__=1,--no-gc-sections "$@" game.cpp -lgcc -o "$output"
}

build game.elf
build later.elf -DLATER
build twice.elf other.cpp

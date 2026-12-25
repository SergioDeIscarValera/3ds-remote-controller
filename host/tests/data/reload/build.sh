#!/usr/bin/env bash
# Builds the ELFs the reload tests read, with devkitARM and the flags probe.mk gives games.
set -euo pipefail

cd "$(dirname "$0")"

build() {
  local compiler="$1" source="$2" inlining="$3" output="$4"
  shift 4
  "$DEVKITARM/bin/arm-none-eabi-$compiler" -g -fdebug-prefix-map="$PWD"=. -O2 -march=armv6k \
    -mtune=mpcore -mfloat-abi=hard -mtp=soft -mword-relocations \
    -flive-patching="$inlining" -fno-inline-functions-called-once \
    -fno-section-anchors -ffunction-sections -fdata-sections \
    -specs=3dsx.specs -nostartfiles -nodefaultlibs \
    -Wl,--no-gc-sections,-e,main,--defsym=__rc3ds_reload__=1,--defsym=__sync_synchronize_dmb=0 \
    "$@" "$source" -o "$output"
}

build_c() {
  build gcc game.c inline-only-static "$@"
}

build_cpp() {
  build g++ objects.cpp inline-clone "$@" -fno-ipa-cp -fno-ipa-cp-clone -fno-ipa-sra \
    -fno-partial-inlining -fuse-cxa-atexit -fno-exceptions -fno-rtti
}

build_c first.elf
build_c second.elf -DCHANGED
build_c wider.elf -DCHANGED -DWIDER
build_c loop.elf -DLOOPS_DIFFERENTLY
build_c stamped.elf -Wl,--build-id=sha1
build_c stamped_second.elf -DCHANGED -Wl,--build-id=sha1
build_c stamped_again.elf -Wl,--build-id=0x0123456789abcdef0123456789abcdef01234567
build_cpp objects.elf
build_cpp objects_changed.elf -DCHANGED
build_cpp objects_edited.elf -DEDITED

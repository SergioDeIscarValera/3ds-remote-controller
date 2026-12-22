#!/usr/bin/env bash
# Builds the ELF the tests of ownership read, with devkitARM.
set -euo pipefail

cd "$(dirname "$0")"
here="$PWD"
objects="$(mktemp -d)"
trap 'rm -r "$objects"' EXIT

compile() {
  local directory="$1" source="$2"
  shift 2
  (cd "$directory" && "$DEVKITARM/bin/arm-none-eabi-gcc" -g -fdebug-prefix-map="$here"=/build \
    -O2 -march=armv6k -mtune=mpcore -mfloat-abi=hard -mtp=soft -fdata-sections \
    "$@" -c "$source" -o "$objects/$(basename "$source" .c).o")
}

compile . game.c -flive-patching=inline-only-static
for source in services/service console util/heap ndsp/ndsp ndsp/ndsp-channel; do
  compile . "$here/libctru/source/$source.c"
done
for source in serving sound_ctr traced_calls_ctr; do
  compile probe/ctr $source.c
done
"$DEVKITARM/bin/arm-none-eabi-gcc" -specs=3dsx.specs -nostartfiles -nodefaultlibs \
  -Wl,-e,main,--no-gc-sections,--defsym=__sync_synchronize_dmb=0 "$objects"/*.o -o game.elf

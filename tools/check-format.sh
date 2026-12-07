#!/usr/bin/env bash
# Fails when a C file of ours differs from what clang-format makes of it. The version is
# pinned, since clang-format releases format the same code differently.
set -euo pipefail

cd "$(dirname "$0")/.."

readonly CLANG_FORMAT=(uvx --quiet --from clang-format==21.1.8 clang-format)

git ls-files -z '*.c' '*.h' ':!:device/third_party/**' |
  xargs -0 "${CLANG_FORMAT[@]}" --dry-run --Werror

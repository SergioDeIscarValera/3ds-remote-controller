#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

readonly INCLUDES=(-Idevice/core/include -Idevice/agent/include -Idevice/simulator/src)
readonly SOURCES=(device/core/src device/agent/src device/simulator/src)

cppcheck --quiet --error-exitcode=1 --std=c11 \
  --enable=warning,style,performance,portability \
  --suppress=constParameterCallback \
  "${INCLUDES[@]}" "${SOURCES[@]}"

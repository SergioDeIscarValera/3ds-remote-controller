#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

readonly INCLUDES=(-Idevice/core/include -Idevice/agent/include -Idevice/agent/stdio -Idevice/simulator/src -Idevice/net/include -Idevice/probe/include -Idevice/screens/include -Idevice/third_party/lz4)
readonly SOURCES=(device/core/src device/agent/src device/agent/stdio device/simulator/src device/net/src device/probe/src device/screens/src)

# It cannot parse the variables that name their register, which only an ARM build has.
cppcheck --quiet --error-exitcode=1 --std=c11 -U__arm__ \
  --enable=warning,style,performance,portability \
  --suppress=constParameterCallback \
  "${INCLUDES[@]}" "${SOURCES[@]}"

(cd device/third_party && sha256sum --quiet --check SHA256SUMS)

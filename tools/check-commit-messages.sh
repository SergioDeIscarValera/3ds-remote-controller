#!/usr/bin/env bash
set -euo pipefail

readonly TYPES='build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test'
readonly SUBJECT_PATTERN="^(${TYPES})(\([a-z0-9-]+\))?!?: [^ ].{0,71}$"

usage() {
  echo "usage: $0 <base-rev> <head-rev>" >&2
  exit 2
}

[ "$#" -eq 2 ] || usage
base="$(git rev-parse --verify --quiet "$1^{commit}")" || usage
head="$(git rev-parse --verify --quiet "$2^{commit}")" || usage
readonly base head

failures=0
while IFS= read -r subject; do
  if [[ ! "$subject" =~ $SUBJECT_PATTERN ]]; then
    echo "not a conventional commit subject: $subject" >&2
    failures=$((failures + 1))
  fi
done < <(git log --no-merges --format=%s "${base}..${head}")

if [ "$failures" -gt 0 ]; then
  echo "expected: <type>(<scope>)?: <summary>, type one of ${TYPES//|/, }" >&2
  exit 1
fi

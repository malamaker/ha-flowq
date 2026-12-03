#!/usr/bin/env bash
# Refuse to let this repository carry anything specific to one site.
#
# Adapted from the FlowQ Connect sidecar's guard. This repository is public and
# installed by strangers through HACS; every site-specific value that reaches it
# is both a disclosure and a bug for them. It scans the working tree by default
# and every commit on every branch with --history, which is what a clone gets.
#
#   tools/leak-check.sh              # working tree
#   tools/leak-check.sh --history    # every commit (diffs and messages)
#
# The patterns here are generic on purpose: a guard that spelled out one site's
# addresses or device names would itself disclose them. A maintainer can add
# site-specific patterns in tools/leak-check.local (git-ignored), one
# "label|regex" per line; they are applied the same way.
set -uo pipefail

cd "$(dirname "$0")/.."
mode="${1:-tree}"
fail=0

# Deliberately NOT listed: FlowQ's public API hostname. It is documented
# publicly and is this integration's endpoint.
patterns=(
  'access code|(api_key|access_code|passwd|password)["'"'"']?[[:space:]]*[:=][[:space:]]*["'"'"']?[0-9a-fA-F]{8}\b'
  'FlowQ API key|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.[A-Za-z0-9_-]{20,}'
  'private key|BEGIN[ A-Z]*PRIVATE KEY'
  'private LAN address|\b192\.168\.[0-9]{1,3}\.[0-9]{1,3}\b'
)
if [ -f tools/leak-check.local ]; then
  n=0
  while IFS= read -r line || [ -n "$line" ]; do
    n=$((n + 1))
    line="${line%$'\r'}"
    [[ "$line" =~ ^[[:space:]]*(#|$) ]] && continue
    regex="${line#*|}"
    if [[ "$line" != *'|'* ]] || [ -z "$regex" ]; then
      echo "tools/leak-check.local:$n: expected 'label|regex'" >&2; exit 2
    fi
    grep -qE -- "$regex" </dev/null; if [ $? -eq 2 ]; then
      echo "tools/leak-check.local:$n: invalid regular expression" >&2; exit 2
    fi
    patterns+=("$line")
  done < tools/leak-check.local
fi

# Serials: fixtures are fine as long as they carry EXAMPLE; any other string of
# this shape is a real machine. Matched per serial, not per line, so an EXAMPLE
# on the same line cannot hide a real one.
serial_shape='\b(01P|039|093|094)[0-9A-Z]{11,12}\b'

matches() {
  if [ "$mode" = "--history" ]; then
    # Messages without a pathspec: a pathspec turns on history simplification,
    # which skips empty commits and merges, exactly where trailers land.
    git log --all --format='commit %H%n%B' | grep -InE "$1" || true
    git log -p --all --format= -- . ':!tools/leak-check.sh' | grep -InE "$1" || true
  else
    git grep -I --untracked --exclude-standard -nE "$1" -- . ':!tools/leak-check.sh' || true
  fi
}

check() {
  local label="${1%%|*}" regex="${1#*|}" hits
  hits="$(matches "$regex")"
  if [ -z "$hits" ]; then
    echo "  ok    $label"
  else
    echo "  FAIL  $label"
    printf '%s\n' "$hits" | head -5 | sed 's/^/        /'
    fail=1
  fi
}

echo "leak check (${mode})"
for p in "${patterns[@]}"; do check "$p"; done

# Report where each real serial is (file:line), never the serial itself.
serial_hits="$(matches "$serial_shape" | while IFS= read -r hit; do
  if printf '%s' "$hit" | grep -oE "$serial_shape" | grep -qv EXAMPLE; then
    printf '%s\n' "${hit%%:*}:$(printf '%s' "${hit#*:}" | cut -d: -f1)"
  fi
done)"
if [ -n "$serial_hits" ]; then
  echo "  FAIL  printer serial (non-fixture)"
  printf '%s\n' "$serial_hits" | head -5 | sed 's/^/        at /'
  fail=1
else
  echo "  ok    printer serial (non-fixture)"
fi

if [ "$fail" -ne 0 ]; then
  echo
  echo "Refusing. Use a documentation address range (192.0.2.0/24), an EXAMPLE"
  echo "serial, and a key that does not have a real key's shape."
  exit 1
fi
echo "clean"

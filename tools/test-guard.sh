#!/usr/bin/env bash
# Prove the guard can fail. A leak check that has never been seen to fail is
# indistinguishable from one that cannot.
#
# Copies the repository into a scratch directory, confirms the clean copy
# passes, then plants each thing the guard exists to stop and asserts that the
# expected rule refuses it, by name. Every planted value is assembled at
# runtime, so this file never contains one.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SCRATCH="$(mktemp -d)"
trap 'rm -rf -- "$SCRATCH"' EXIT

pass=0
failures=0
# expect <pass|fail> <label> <expected FAIL line or ""> <command...>
expect() {
  local want="$1" label="$2" rule="$3"; shift 3
  local out got
  if out="$("$@" 2>&1)"; then got=pass; else got=fail; fi
  if [ "$got" = "$want" ] && { [ -z "$rule" ] || grep -qF -- "$rule" <<<"$out"; }; then
    pass=$((pass + 1)); echo "  ok    $label"
  else
    failures=$((failures + 1)); echo "  FAIL  $label (wanted $want${rule:+ with '$rule'}, got $got)"
  fi
}

# A copy of everything git would see (git-ignored local patterns excluded, so
# only the published rules are tested), committed once as a clean baseline.
(cd "$ROOT" && git ls-files -co --exclude-standard -z) \
  | (cd "$ROOT" && xargs -0 cp --parents -t "$SCRATCH")
cd "$SCRATCH"
git init -q -b main
git config user.name "guard test"
git config user.email "guard-test@example.invalid"
git add -A
git commit -q -m "baseline"

lan_address="192.168.""77.7"
serial="01P""00A1B2C3D4E5"
site_pattern="site name|EXAMPLE-SITE-[0-9]+"
site_trailer="Reviewed-at: EXAMPLE-SITE-""42"

echo "guard self-test"
expect pass "clean copy passes the tree scan"    "" bash tools/leak-check.sh
expect pass "clean copy passes the history scan" "" bash tools/leak-check.sh --history

allow() { printf '%s\n' "$1" > fixture.txt; bash tools/leak-check.sh; local rc=$?; rm -f fixture.txt; return $rc; }
expect pass "EXAMPLE serial fixture is allowed"  "" allow "01P00EXAMPLE001"
expect pass "documentation address is allowed"   "" allow "host 192.0.2.10"

plant() { printf '%s\n' "$1" > planted.txt; bash tools/leak-check.sh; local rc=$?; rm -f planted.txt; return $rc; }
expect fail "private LAN address in a file"       "FAIL  private LAN address"      plant "printer at ${lan_address}"
expect fail "real-shaped serial in a file"        "FAIL  printer serial"           plant "serial ${serial}"
expect fail "real serial beside an EXAMPLE one"   "FAIL  printer serial"           plant "01P00EXAMPLE001 ${serial}"

# The commit-msg hook applies the maintainer's local patterns, and only those.
printf 'fix: something\n\n%s\n' "$site_trailer" > "$SCRATCH/msg.txt"
expect pass "commit-msg hook passes with no local file"   "" bash hooks/commit-msg "$SCRATCH/msg.txt"
printf '%s\n' "$site_pattern" > tools/leak-check.local
expect fail "commit-msg hook refuses a local pattern"     "COMMIT BLOCKED" bash hooks/commit-msg "$SCRATCH/msg.txt"
printf 'fix: something\n\nCo-Authored-By: A Person <person@example.invalid>\n' > "$SCRATCH/msg.txt"
expect pass "commit-msg hook allows a clean message"      "" bash hooks/commit-msg "$SCRATCH/msg.txt"
printf 'fix: something\n# %s\n' "$site_trailer" > "$SCRATCH/msg.txt"
expect fail "commit-msg hook checks '#' lines (kept by -m)" "COMMIT BLOCKED" bash hooks/commit-msg "$SCRATCH/msg.txt"
scissors="# ------------------------ >8 ------------------------"
printf 'fix: something\n%s\n# Do not modify or remove the line above.\n-%s\n' "$scissors" "$site_trailer" > "$SCRATCH/msg.txt"
expect pass "commit-msg hook ignores the diff below the scissors" "" bash hooks/commit-msg "$SCRATCH/msg.txt"
printf 'fix: something\n%s\n%s\n' "$scissors" "$site_trailer" > "$SCRATCH/msg.txt"
expect fail "commit-msg hook sees past a typed scissors line" "COMMIT BLOCKED" bash hooks/commit-msg "$SCRATCH/msg.txt"
{ printf '%s\n' "$site_trailer"; head -c 300000 /dev/zero | tr '\0' 'x'; printf '\n'; } > "$SCRATCH/msg.txt"
expect fail "commit-msg hook blocks a match in a large message" "COMMIT BLOCKED" bash hooks/commit-msg "$SCRATCH/msg.txt"
printf 'fix: something\n' > "$SCRATCH/msg.txt"
printf 'bad|(unclosed\n' > tools/leak-check.local
expect fail "commit-msg hook stops on an invalid local regex" "invalid regular expression" bash hooks/commit-msg "$SCRATCH/msg.txt"
printf 'no-separator\n' > tools/leak-check.local
expect fail "commit-msg hook stops on a line without a label" "expected 'label|regex'" bash hooks/commit-msg "$SCRATCH/msg.txt"
rm -f "$SCRATCH/msg.txt" tools/leak-check.local

printf 'serial %s\n' "$serial" > staged.txt && git add staged.txt
expect fail "pre-commit hook refuses a staged serial" "printer serial" bash hooks/pre-commit
git rm -q --cached staged.txt && rm -f staged.txt

# History: a message line in an ordinary commit, an empty commit and a merge
# commit. The last two are skipped by git's history simplification under a
# pathspec. The line matches a local pattern, so local patterns are in force.
history_case() {  # history_case <setup command...>; leaves the repo as it found it
  local base; base="$(git rev-parse HEAD)"
  "$@" >/dev/null 2>&1
  printf '%s\n' "$site_pattern" > tools/leak-check.local
  bash tools/leak-check.sh --history; local rc=$?
  rm -f tools/leak-check.local
  git merge --abort 2>/dev/null
  git checkout -qf main; git reset -q --hard "$base"; git branch -q -D side 2>/dev/null
  return $rc
}
ordinary() { echo note > note.txt && git add note.txt && git commit -q -m "docs: note" -m "$site_trailer"; }
empty() { git commit -q --allow-empty -m "chore: empty" -m "$site_trailer"; }
merge() {
  git checkout -q -b side && echo side > side.txt && git add side.txt && git commit -q -m side &&
    git checkout -q main && git merge -q --no-ff side -m "Merge side" -m "$site_trailer"
}
expect fail "history: message line in a commit"        "FAIL  site name" history_case ordinary
expect fail "history: message line in an empty commit" "FAIL  site name" history_case empty
expect fail "history: message line in a merge commit"  "FAIL  site name" history_case merge

# Site-specific patterns from tools/leak-check.local apply, and a broken file
# stops the check instead of being skipped.
local_case() {  # local_case <file contents> <planted text>
  printf '%s' "$1" > tools/leak-check.local; printf '%s\n' "$2" > planted.txt
  bash tools/leak-check.sh; local rc=$?
  rm -f tools/leak-check.local planted.txt; return $rc
}
expect fail "local pattern applies (no final newline)" "FAIL  site name" \
  local_case "# comment"$'\n'"  # indented comment"$'\n'"site name|EXAMPLE-SITE-[0-9]+" "EXAMPLE-SITE-42"
expect fail "local pattern with CRLF line endings applies" "FAIL  site name" \
  local_case "site name|EXAMPLE-SITE-[0-9]+"$'\r\n' "EXAMPLE-SITE-42"
expect fail "invalid local regex stops the check" "invalid regular expression" \
  local_case "bad|(unclosed"$'\n' "anything"
expect fail "local line without a label stops the check" "expected 'label|regex'" \
  local_case "no-separator"$'\n' "anything"

echo "guard self-test: ${pass} passed, ${failures} failed"
[ "$failures" -eq 0 ]

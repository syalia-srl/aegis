#!/usr/bin/env bash
# The canary: the latest stable release of every harness under a real aegis,
# against a fake model (tests/canary/). Installs the releases into a folder of
# its own, never over the ones on PATH, and passes its arguments to pytest:
#
#   scripts/canary.sh                       # every scenario, every setup
#   scripts/canary.sh -k "read_session and claude"
#   scripts/canary.sh 'tests/canary/test_harnesses.py::test_x[codex]'
#
# AEGIS_CANARY_HOME   where the releases go (default ~/.cache/aegis-canary)
# AEGIS_CANARY_REPORT where a failing test writes its report (default .canary)
# AEGIS_CANARY_NO_INSTALL=1 reuses what is installed there
# AEGIS_CANARY_VERSIONS latest (default), or min or max of the range this
#   release was tested with (src/aegis/data/tested-harnesses.toml): before a
#   release, the range moves only on a pass at both ends
set -euo pipefail

home="${AEGIS_CANARY_HOME:-$HOME/.cache/aegis-canary}"
mode="${AEGIS_CANARY_VERSIONS:-latest}"
cd "$(dirname "$0")/.."
mapfile -t specs < <(uv run python scripts/canary_versions.py specs "$mode")
npm="$home/npm"
[[ "$mode" == latest ]] || npm="$home/npm-$mode"

# Cursor's official distribution uses dated builds, outside npm.
cursor_build=$(uv run python scripts/canary_versions.py cursor-build "$mode")
[[ "$cursor_build" =~ ^[0-9]{4}\.[0-9]{2}\.[0-9]{2}-[a-f0-9]{7,40}$ ]]
cursor_folder="$home/cursor/$cursor_build"
export AEGIS_CANARY_CURSOR="$cursor_folder/cursor-agent"

# OpenCode 2 is @opencode/cli; opencode-ai is OpenCode 1, what opencode.ai/install
# installs, kept apart because both install a binary named opencode.
if [[ "${AEGIS_CANARY_NO_INSTALL:-}" != 1 ]]; then
  if [[ ! -x "$AEGIS_CANARY_CURSOR" ]]; then
    case "$(uname -s)" in Linux) os=linux ;; Darwin) os=darwin ;; *) exit 2 ;; esac
    case "$(uname -m)" in x86_64|amd64) arch=x64 ;; arm64|aarch64) arch=arm64 ;; *) exit 2 ;; esac
    mkdir -p "$home/cursor"
    staging=$(mktemp -d "$home/cursor/.install-XXXXXXXX")
    trap 'rm -rf "$staging"' EXIT
    curl -fsSL "https://downloads.cursor.com/lab/$cursor_build/$os/$arch/agent-cli-package.tar.gz" |
      tar --strip-components=1 -xz -C "$staging"
    [[ "$("$staging/cursor-agent" --version)" == "$cursor_build" ]]
    mv "$staging" "$cursor_folder"
  fi
  mkdir -p "$npm" "$home/oc1"
  npm install --prefix "$npm" --no-fund --no-audit --silent "${specs[@]}"
  npm install --prefix "$home/oc1" --no-fund --no-audit --silent opencode-ai@latest
fi

export AEGIS_CANARY_BIN="$npm/node_modules/.bin"
export AEGIS_CANARY_OPENCODE1="$home/oc1/node_modules/.bin"
export AEGIS_CANARY_REPORT="${AEGIS_CANARY_REPORT:-.canary}"
rm -rf "$AEGIS_CANARY_REPORT"
mkdir -p "$AEGIS_CANARY_REPORT"

# Each version with how it compares with the tested range: a pass on a newer
# one is the evidence for moving the range.
version() {
  local v
  v=$("$2" --version)
  echo "$1 $v ($(uv run python scripts/canary_versions.py judge "$1" "$v"))"
}
{
  echo "versions: $mode"
  version claude-code "$AEGIS_CANARY_BIN/claude"
  version codex "$AEGIS_CANARY_BIN/codex"
  version cursor "$AEGIS_CANARY_CURSOR"
  version pi "$AEGIS_CANARY_BIN/pi"
  version opencode "$AEGIS_CANARY_BIN/opencode"
  echo "opencode-1 $("$AEGIS_CANARY_OPENCODE1/opencode" --version)"
} | tee "$AEGIS_CANARY_REPORT/versions.txt"

# A test named on the command line runs alone; otherwise the whole folder.
where=(tests/canary
  tests/test_cursor_stream.py::test_the_recorded_turn_folds_back_into_entries
  tests/test_session_cursor.py::test_a_prompt_runs_a_turn_with_the_model_and_the_session)
for a in "$@"; do [[ "$a" == tests/* ]] && where=(); done

run() {
  uv run pytest -q --run-canary "${where[@]}" -p no:randomly \
    -n "${AEGIS_CANARY_WORKERS:-4}" -W ignore::DeprecationWarning "$@"
}

# A failure is run once more, alone, before anyone hears of it: a harness that
# was slow to start once on a loaded runner is not a break. The first pass's
# reports move to first-pass/; the issues come from the second.
rc=0
run --junitxml "$AEGIS_CANARY_REPORT/junit-1.xml" "$@" || rc=$?
if [[ $rc == 1 ]]; then
  mkdir -p "$AEGIS_CANARY_REPORT/first-pass"
  mv "$AEGIS_CANARY_REPORT"/*.json "$AEGIS_CANARY_REPORT/first-pass/" 2>/dev/null || true
  rc=0
  AEGIS_CANARY_WORKERS=1 run --lf --junitxml "$AEGIS_CANARY_REPORT/junit-2.xml" "$@" || rc=$?
fi
exit $rc

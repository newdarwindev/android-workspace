#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: scripts/test_xfce.sh <output-dir>" >&2
  exit 2
fi

repo=$(cd "$(dirname "$0")/.." && pwd)
out=$1
mkdir -p "$out"
out=$(cd "$out" && pwd)
if [[ "$out" == / || "$out" == "$HOME" ]]; then
  echo "Choose a dedicated output directory, not the filesystem root or home directory." >&2
  exit 2
fi

for command in xvfb-run dbus-run-session xfwm4 xfsettingsd xfconf-query wmctrl import tmux; do
  command -v "$command" >/dev/null || { echo "Missing required command: $command" >&2; exit 2; }
done
[[ -x /usr/bin/python3 ]] || { echo "Missing /usr/bin/python3" >&2; exit 2; }

run_profile() {
  local profile=$1 geometry=$2 root
  root=$(mktemp -d "${TMPDIR:-/tmp}/aw-xfce-test.XXXXXXXX")
  chmod 700 "$root"
  mkdir -m 0700 "$root/home"
  trap 'rm -rf "$root"' RETURN
  echo "Running isolated XFCE synthetic suite at $profile"
  HOME="$root/home" AW_TEST_ISOLATED=1 AW_TEST_ROOT="$root" AW_TEST_OUTPUT="$out" AW_TEST_PROFILE="$profile" \
    xvfb-run -a -s "-screen 0 ${geometry}x24 -nolisten tcp" \
    "$repo/tests/xfce/session.sh" 2>&1 | tee "$root/run.log"
  if grep -Eiq 'Traceback \(most recent call last\)|(^|[[:space:]])(TypeError|NameError|RuntimeError|AssertionError):|Unhandled exception' "$root/run.log"; then
    echo "Python or GTK fixture error detected; refusing a passing screenshot run." >&2
    return 1
  fi
  rm -rf "$root"
  trap - RETURN
}

run_profile 1920x1080 1920x1080
run_profile 3028x998 3028x998
echo "Synthetic XFCE screenshots written to $out"

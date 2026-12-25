#!/bin/bash
set -euo pipefail
test "${AW_TEST_ISOLATED:-}" = 1
: "${AW_TEST_ROOT:?}"
cd "$(cd "$(dirname "$0")/../.." && pwd)"
export HOME="$AW_TEST_ROOT/home" XDG_CONFIG_HOME="$AW_TEST_ROOT/home/.config" XDG_CACHE_HOME="$AW_TEST_ROOT/cache" XDG_DATA_HOME="$AW_TEST_ROOT/data" XDG_STATE_HOME="$AW_TEST_ROOT/state" XDG_RUNTIME_DIR="$AW_TEST_ROOT/runtime" XDG_CURRENT_DESKTOP=XFCE GDK_BACKEND=x11
export PYTHONPATH="$PWD/src/android_workspace:$PWD/tests:$PWD/tests/xfce" PYTHONDONTWRITEBYTECODE=1 NO_AT_BRIDGE=1
unset SESSION_MANAGER XDG_SESSION_ID DBUS_SESSION_BUS_ADDRESS DBUS_STARTER_ADDRESS ANDROID_SERIAL ADB_SERVER_SOCKET
mkdir -p -m 0700 "$HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR"
test -n "${AW_TEST_OUTPUT:-}"
test -n "${AW_TEST_PROFILE:-}"
case "$DISPLAY" in :0|:0.0|:10|:10.0) echo "Refusing a likely real display; use scripts/test_xfce.sh" >&2; exit 1;; esac
exec dbus-run-session -- bash -eu -c '
  xfconf-query -c xfwm4 -p /general/workspace_count --create -t int -s 4
  xfconf-query -c xfwm4 -p /general/workspace_names --create --force-array -t string -s "💻 Term" -t string -s "📈 Stats" -t string -s "➕ Spare" -t string -s "🎮 Other"

  children=()
  owned_live=()
  owned_live_jobs() {
    local snapshot pid child
    owned_live=()
    snapshot="$XDG_RUNTIME_DIR/.aw-xfce-jobs.$$"
    jobs -pr > "$snapshot"
    jobs -ps >> "$snapshot"
    while IFS= read -r pid; do
      for child in "${children[@]}"; do
        if test "$pid" = "$child"; then
          owned_live+=("$pid")
          break
        fi
      done
    done < "$snapshot"
    rm -f -- "$snapshot"
  }
  signal_owned_jobs() {
    local signal pid
    signal=$1
    owned_live_jobs
    for pid in "${owned_live[@]}"; do
      kill -"$signal" "$pid" 2>/dev/null || true
    done
  }
  cleanup_children() {
    trap - EXIT
    local attempt
    signal_owned_jobs TERM
    for ((attempt = 0; attempt < 30; attempt++)); do
      owned_live_jobs
      test "${#owned_live[@]}" -eq 0 && return 0
      sleep 0.05
    done
    signal_owned_jobs KILL
  }
  trap cleanup_children EXIT

  xfwm4 --sm-client-disable --compositor=off --vblank=off &
  children+=("$!")
  xfsettingsd --no-daemon --sm-client-disable &
  children+=("$!")
  for i in {1..40};do wmctrl -d 2>/dev/null | grep -q "Spare" && break; sleep .12;done
  wmctrl -d
  /usr/bin/python3 -Bu -m unittest -v \
    test_diagnostics test_events test_logic test_tmux test_wireless test_xfce_harness \
    test_layout test_mux_layout test_console test_screen test_legacy_install
  /usr/bin/python3 -Bu tests/xfce/display_scenario.py
'

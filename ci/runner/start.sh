#!/usr/bin/env bash
# JIT configuration arrives only over stdin. Never print it or pass it to Docker as an env var.
set -euo pipefail
test "$(id -u)" = 1001
test ! -S /var/run/docker.sock
test ! -e /dev/bus/usb
test ! -e "$HOME/.android"
test "$(ls /sys/class/net)" = lo
test -S /run/aw-egress/github.sock
python3 -B /opt/aw/relay.py &
proxy=$!
trap 'kill "$proxy" 2>/dev/null || true' EXIT
export https_proxy=http://127.0.0.1:3128 http_proxy=http://127.0.0.1:3128
export no_proxy=127.0.0.1,localhost
export HTTPS_PROXY=$https_proxy HTTP_PROXY=$http_proxy NO_PROXY=$no_proxy
for attempt in {1..40}; do
    (echo >/dev/tcp/127.0.0.1/3128) >/dev/null 2>&1 && break
    sleep 0.2
done
if [[ $# = 1 && $1 = check ]]; then
    curl --retry 2 --connect-timeout 35 --max-time 90 -fsSL -o /dev/null https://api.github.com/zen
    echo "Verified GitHub HTTPS from a network-isolated runner"
    exit
fi
IFS= read -r config
[[ -n "$config" ]]
cd /home/runner
./run.sh --jitconfig "$config"

#!/usr/bin/env bash
# Run on the trusted operator host. No host bind mounts, privileged mode or daemon socket.
# A one-use GitHub configuration, if required, arrives on stdin.
set -euo pipefail
umask 077
mode=$1
job=$2
image=$3
[[ $mode = check || $mode = candidate || $mode = publish || $mode = pages ]]
[[ $job =~ ^[1-9][0-9]{0,19}-[1-9][0-9]{0,5}$ ]]
[[ $image =~ ^sha256:[0-9a-f]{64}$ ]]
if [[ $mode = publish || $mode = pages ]]; then
    [[ $# = 4 && $4 =~ ^[0-9a-f]{40}$ ]]
else
    [[ $# = 3 ]]
fi
engine=(docker)
if [[ ! -w /var/run/docker.sock ]]; then
    engine=(sudo -n docker)
fi
docker_cmd() { "${engine[@]}" "$@"; }
[[ $(docker_cmd image inspect --format '{{.Id}}' "$image") = "$image" ]]
nonce=$(python3 -c 'import secrets;print(secrets.token_hex(8))')
relay=aw-relay-$job-$nonce
runner=aw-job-$job-$nonce
network=aw-channel-$job-$nonce
output=aw-results-$job
project=android-workspace
owner="aw.project=$project"
extra=()
start=()
keep=no
made_output=no
cleanup() {
    docker_cmd rm -f "$runner" "$relay" >/dev/null 2>&1 || true
    # An auto-removed worker can already be absent. Verify both exact names
    # before treating cleanup as successful or removing the input channel.
    local remaining
    if ! remaining=$(docker_cmd ps -aq --filter "name=^/($runner|$relay)$") || [[ -n $remaining ]]; then
        echo 'Could not confirm removal of the isolated job containers' >&2
        exit 1
    fi
    docker_cmd volume rm "$network" >/dev/null 2>&1 || true
    if [[ $made_output = yes && $keep != yes ]]; then
        docker_cmd volume rm "$output" >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

if [[ $mode = publish || $mode = pages ]]; then
    input=aw-approved-$4
    [[ $(docker_cmd volume inspect --format '{{index .Labels "aw.project"}}' "$input") = "$project" ]]
    extra+=(--mount "type=volume,src=$input,dst=/home/runner/import,readonly")
elif [[ $mode = check ]]; then
    start+=(check)
fi
if [[ $mode != check ]]; then
    if docker_cmd volume inspect "$output" >/dev/null 2>&1; then
        echo 'Refusing to reuse a previous handoff' >&2
        exit 1
    fi
    docker_cmd volume create --label "$owner" --label "aw.job=$job" "$output" >/dev/null
    made_output=yes
    extra+=(--mount "type=volume,src=$output,dst=/home/runner/export")
fi

# Only the relay has an interface on a bridge. It receives no checkout or job handoff.
docker_cmd volume create --label "$owner" --label "aw.job=$job" "$network" >/dev/null
isolate=(--user 1001:1001 --cap-drop ALL --security-opt no-new-privileges --label "$owner"
    --tmpfs /sys/devices:ro,nosuid,nodev,noexec,size=4k --tmpfs /sys/bus:ro,nosuid,nodev,noexec,size=4k --init)
docker_cmd run -d --rm --name "$relay" --read-only --network bridge \
    --memory=160m --memory-swap=160m --pids-limit=48 --cpus=1 "${isolate[@]}" \
    --mount "type=volume,source=$network,target=/run/aw-egress" \
    --entrypoint python3 "$image" -B /opt/aw/relay.py --relay >/dev/null
for attempt in {1..50}; do
    if docker_cmd exec "$relay" test -S /run/aw-egress/github.sock; then
        break
    fi
    sleep 0.2
done
docker_cmd exec "$relay" test -S /run/aw-egress/github.sock
# The host supervisor exits on memory pressure. The EXIT trap then removes
# this job's worker and relay before an incomplete export can be used.
python3 -B "$(dirname "$0")/capacity.py" "${engine[@]}" run -i --rm --name "$runner" --network none --log-driver none \
    --memory=1536m --memory-swap=1536m --pids-limit=512 --cpus=3 "${isolate[@]}" "${extra[@]}" \
    --mount "type=volume,source=$network,target=/run/aw-egress,readonly" \
    --entrypoint bash "$image" /opt/aw/start.sh "${start[@]}"
keep=yes

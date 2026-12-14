#!/usr/bin/env bash
# P4: start the DexBench container the harness `docker exec`s into, then check it as the harness will use it.
#   scripts/site/start_container.sh <image> <dexbench_checkout> [--name dexbench] [--gpus all] [--dry-run]
# Mounts follow DexBench's docker/README.md run command (home cache, assets read-only, outputs, frozen rows
# read-only). The entrypoint creates the host user and runs its argument with `bash -ic "$@"`, so the command is
# ONE string ("exec sleep infinity"): two words would make `infinity` bash's $0 and the container would exit.
# Set ACCEPT_EULA=Y in the environment only after accepting NVIDIA's terms.
set -euo pipefail

DOCKER=${DOCKER:-docker}
NAME=dexbench
GPUS=all
DRY=0
ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --name) NAME=$2; shift 2 ;;
    --gpus) GPUS=$2; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) sed -n 2,7p "$0"; exit 0 ;;
    *) ARGS+=("$1"); shift ;;
  esac
done
[ ${#ARGS[@]} -eq 2 ] || { echo "usage: $0 <image> <dexbench_checkout> [--name N] [--gpus G] [--dry-run]" >&2; exit 2; }
IMAGE=${ARGS[0]}
DEX=$(cd "${ARGS[1]}" && pwd)
WS=/workspaces/dexbench_arena
USER_NAME=$(id -un)
HOME_SRC="$HOME/.cache/dexbench_arena/external/home"
EXEC_AS=(-u "$(id -u):$(id -g)" -e "HOME=/home/$USER_NAME")

RUN=("$DOCKER" run -d --init --name "$NAME" --gpus "$GPUS" --network host --ipc host --shm-size=4g
  -e "ACCEPT_EULA=${ACCEPT_EULA:-}" -e NVIDIA_DRIVER_CAPABILITIES=all
  -e "DOCKER_RUN_USER_NAME=$USER_NAME" -e "DOCKER_RUN_USER_ID=$(id -u)"
  -e "DOCKER_RUN_GROUP_NAME=$(id -gn)" -e "DOCKER_RUN_GROUP_ID=$(id -g)"
  --mount "type=bind,src=$HOME_SRC,dst=/home/$USER_NAME"
  --mount "type=bind,src=$DEX/assets,dst=$WS/assets,readonly"
  --mount "type=bind,src=$DEX/outputs,dst=$WS/outputs"
  --mount "type=bind,src=$DEX/outputs/db_conditions,dst=$WS/outputs/db_conditions,readonly"
  "$IMAGE" "exec sleep infinity")

if [ "$DRY" = 1 ]; then
  printf '%q ' "${RUN[@]}"; echo
  exit 0
fi

[ "${ACCEPT_EULA:-}" = Y ] || { echo "P4 FAIL: export ACCEPT_EULA=Y after accepting the NVIDIA terms" >&2; exit 1; }
for d in "$DEX/assets" "$DEX/outputs/db_conditions"; do
  [ -d "$d" ] || { echo "P4 FAIL: $d missing (P2: download_assets.sh / download_datasets.sh --eval-conditions)" >&2; exit 1; }
done
mkdir -p "$HOME_SRC" "$DEX/outputs/ours"   # created by the host user, so they stay the host user's

if "$DOCKER" inspect "$NAME" >/dev/null 2>&1; then
  running=$("$DOCKER" inspect -f '{{.State.Running}}' "$NAME")
  image=$("$DOCKER" inspect -f '{{.Config.Image}}' "$NAME")
  mounts=$("$DOCKER" inspect -f '{{range .Mounts}}{{.Source}} {{end}}' "$NAME")
  if [ "$running" = true ] && [ "$image" = "$IMAGE" ] && [[ " $mounts" == *" $DEX/outputs "* ]] \
     && [[ " $mounts" == *" $DEX/assets "* ]] && [[ " $mounts" == *" $HOME_SRC "* ]]; then
    echo "P4 reuse: $NAME already runs $IMAGE with $DEX/outputs mounted"
  else
    echo "P4 FAIL: a container named $NAME exists (running=$running image=$image mounts=$mounts)." >&2
    [ "$running" = true ] || "$DOCKER" logs --tail 30 "$NAME" >&2 || true
    echo "         Check it is not someone else's, then: $DOCKER rm -f $NAME" >&2
    exit 1
  fi
else
  "${RUN[@]}" >/dev/null
fi

# The entrypoint creates the host user before it sleeps: wait until that user exists (a bare uid passes `id`).
for _ in $(seq 60); do
  [ "$("$DOCKER" inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" = true ] || break
  [ "$("$DOCKER" exec "${EXEC_AS[@]}" "$NAME" id -un 2>/dev/null)" = "$USER_NAME" ] && break
  sleep 1
done
if [ "$("$DOCKER" inspect -f '{{.State.Running}}' "$NAME")" != true ]; then
  echo "P4 FAIL: $NAME exited; its log:" >&2
  "$DOCKER" logs --tail 30 "$NAME" >&2 || true
  exit 1
fi
if [ "$("$DOCKER" exec "${EXEC_AS[@]}" "$NAME" id -un 2>/dev/null)" != "$USER_NAME" ]; then
  echo "P4 FAIL: uid $(id -u) is not user $USER_NAME in $NAME (the entrypoint did not create it, or another uid built it)" >&2
  exit 1
fi

# As the harness will exec: the entrypoint's user, its HOME, Kit's asset cache, the outputs mount both ways.
probe="p4-$(date +%s)"
"$DOCKER" exec "${EXEC_AS[@]}" "$NAME" sh -c "touch \"\$HOME/.$probe\" /tmp/Assets/.$probe && rm \"\$HOME/.$probe\" /tmp/Assets/.$probe" \
  || { echo "P4 FAIL: the exec user cannot write HOME or /tmp/Assets" >&2; exit 1; }
"$DOCKER" exec "${EXEC_AS[@]}" "$NAME" sh -c "echo in > $WS/outputs/ours/$probe"
[ "$(cat "$DEX/outputs/ours/$probe" 2>/dev/null)" = in ] \
  || { echo "P4 FAIL: a file written in the container is not at $DEX/outputs/ours on the host" >&2; exit 1; }
owner=$(stat -c %u "$DEX/outputs/ours/$probe" 2>/dev/null || stat -f %u "$DEX/outputs/ours/$probe")
[ "$owner" = "$(id -u)" ] || { echo "P4 FAIL: container files are owned by uid $owner, not $(id -u)" >&2; exit 1; }
rm -f "$DEX/outputs/ours/$probe"
echo "P4 PASS: $NAME ($IMAGE); harness.toml: container = \"$NAME\", repo_in_container = \"$WS\", host_out_root = \"$DEX/outputs/ours\", container_out_root = \"$WS/outputs/ours\""

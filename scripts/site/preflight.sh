#!/usr/bin/env bash
# Site bring-up steps before the gates (docs/superpowers/plans/2026-12-14-site-bringup.md, section 2).
#   scripts/site/preflight.sh P0|P2|P3|status|A0|P4|P5|P6     one step
#   scripts/site/preflight.sh --from P4                       P4, P5, P6 in order, stopping at the first failure
# Settings (environment): DEXBENCH_DIR (default ~/DexBench), DEXBENCH_REF (769724a), IMAGE (dexbench_arena:external),
# CONTAINER (dexbench), GPU_TEST_IMAGE (ubuntu:22.04). Logs: runs/onsite/preflight/<step>.log.
# P2 and P3 start in the background (they take minutes); `status` says whether they finished.
set -uo pipefail
cd "$(dirname "$0")/../.."
REPO=$PWD
DOCKER=${DOCKER:-docker}
DEX=${DEXBENCH_DIR:-$HOME/DexBench}
REF=${DEXBENCH_REF:-769724a}
IMAGE=${IMAGE:-dexbench_arena:external}
NAME=${CONTAINER:-dexbench}
WS=/workspaces/dexbench_arena
LOGS=${PREFLIGHT_LOGS:-$REPO/runs/onsite/preflight}
mkdir -p "$LOGS"
EXEC_AS=(-u "$(id -u):$(id -g)" -e "HOME=/home/$(id -un)")
FAILED=0

ok()   { echo "  PASS $*"; }
bad()  { echo "  FAIL $*"; FAILED=1; }
fix()  { echo "  -> $*"; }
dexec() { "$DOCKER" exec "${EXEC_AS[@]}" -w "$WS" "$NAME" "$@"; }
to() { if command -v timeout >/dev/null; then timeout "$@"; else shift; "$@"; fi; }  # macOS (tests) has none

p0() {  # the host: GPU, docker + GPU in containers, disk, tools, network
  local gpu root free
  gpu=$(nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader 2>/dev/null | head -1)
  if [[ "$gpu" == *RTX* || "$gpu" == *L40* ]]; then ok "GPU $gpu"; else bad "GPU '$gpu' (needs RT cores: RTX / L40)"; fix "ask the organizers"; fi
  local mem; mem=$(echo "$gpu" | grep -oE '[0-9]+ MiB' | grep -oE '[0-9]+')
  [ "${mem:-0}" -ge 16000 ] && ok "VRAM ${mem} MiB" || bad "VRAM ${mem:-?} MiB < 16 GB"
  [ "$(uname -m)" = x86_64 ] && ok "x86_64" || bad "CPU $(uname -m) (the Isaac Sim image is x86_64)"
  echo "  INFO RAM $(free -g 2>/dev/null | awk '/Mem:/{print $2" GB"}')"
  if "$DOCKER" info >/dev/null 2>&1; then ok "docker info"; else bad "docker info"; fix "docker group / sudo? ask the organizers"; fi
  root=$("$DOCKER" info -f '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)
  free=$(df -Pk "$root" 2>/dev/null | awk 'NR==2{print int($4/1048576)}')
  [ "${free:-0}" -ge 60 ] && ok "docker root $root: ${free} GB free" || bad "docker root $root: ${free:-?} GB free (< 60)"
  if to 300 "$DOCKER" run --rm --gpus all "${GPU_TEST_IMAGE:-ubuntu:22.04}" nvidia-smi -L >/dev/null 2>&1; then
    ok "GPU inside a container"; else bad "docker run --gpus all"; fix "NVIDIA container toolkit missing"; fi
  for t in git python3 uv tmux ffmpeg codex curl; do
    command -v "$t" >/dev/null && ok "tool $t" || { bad "tool $t"; fix "install $t (uv, codex: user-space installs)"; }
  done
  for u in https://nvcr.io/v2/ https://huggingface.co https://github.com https://api.openai.com/v1/models; do
    code=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "$u"); [ "$code" != 000 ] && ok "reach $u ($code)" || bad "reach $u"
  done
}

bg() {  # bg <step> <command...>: run in the background, exit code to <step>.rc
  local step=$1; shift
  rm -f "$LOGS/$step.rc"
  nohup bash -c '"$@"; echo $? > "'"$LOGS/$step.rc"'"' _ "$@" > "$LOGS/$step.log" 2>&1 &
  echo "  started $step in the background (pid $!): tail -f $LOGS/$step.log"
}

p2() {  # DexBench at the pinned commit, its two source checkouts, then assets + frozen rows in the background
  if [ ! -d "$DEX/.git" ]; then git clone -q https://github.com/RLWRLD/DexBench.git "$DEX" || { bad "clone"; return; }; fi
  git -C "$DEX" fetch -q origin 2>/dev/null; git -C "$DEX" checkout -q "$REF" || { bad "checkout $REF"; return; }
  ( cd "$DEX" && GIT_LFS_SKIP_SMUDGE=1 git submodule update --init submodule/isaaclab_arena \
    && GIT_LFS_SKIP_SMUDGE=1 git -C submodule/isaaclab_arena submodule update --init submodules/IsaacLab ) \
    && ok "DexBench @ $(git -C "$DEX" rev-parse --short HEAD) + submodules" || { bad "submodules"; return; }
  local base; base=$(sed -n 's/^ARG BASE_IMAGE=//p' "$DEX/docker/Dockerfile" | head -1)
  if to 60 "$DOCKER" manifest inspect "$base" >/dev/null 2>&1; then ok "base image pullable"; else
    bad "cannot read $base"; fix "nvcr.io login or an organizer image"; fi
  bg P2 bash -c "cd '$DEX' && ./scripts/download_assets.sh && ./scripts/download_datasets.sh --eval-conditions"
}

p3() {  # the image: skip if it exists, else build in the background
  if "$DOCKER" image inspect "$IMAGE" >/dev/null 2>&1; then ok "image $IMAGE exists"; return; fi
  bg P3 bash -c "cd '$DEX' && python3 docker/build.py --tag '$IMAGE' && python3 scripts/verify_reproducibility.py --check image --image '$IMAGE' || true"
}

status() {
  for s in P2 P3; do
    if [ -f "$LOGS/$s.rc" ]; then echo "  $s finished, exit $(cat "$LOGS/$s.rc")"; elif [ -f "$LOGS/$s.log" ]; then
      echo "  $s running: $(tail -c 300 "$LOGS/$s.log" | tr '\r' '\n' | tail -1)"; else echo "  $s not started"; fi
  done
  [ -d "$DEX/outputs/db_conditions" ] && ls -d "$DEX"/outputs/db_conditions/db_l2_* >/dev/null 2>&1 && ok "l2 frozen rows" || echo "  l2 frozen rows not yet"
  "$DOCKER" image inspect "$IMAGE" >/dev/null 2>&1 && ok "image $IMAGE" || echo "  image $IMAGE not yet"
}

a0() {  # the agent side: Codex logged in and answering with the conductor's model
  local model; model=$(sed -n 's/^model *= *"\(.*\)".*/\1/p' "$REPO/conductor.toml" 2>/dev/null | head -1)
  codex --version >/dev/null 2>&1 && ok "codex $(codex --version 2>/dev/null)" || { bad "codex"; return; }
  [ -n "$model" ] && ok "conductor.toml model $model" || { bad "no model in conductor.toml"; return; }
  if to 180 codex exec -m "$model" --skip-git-repo-check "Reply with the single word READY." 2>&1 | grep -q READY; then
    ok "codex exec with $model"; else bad "codex exec with $model"; fix "codex login / model name / usage limit"; fi
  [ -f "$HOME/.codex/goals_1.sqlite" ] && ok "goal store" || echo "  INFO no ~/.codex/goals_1.sqlite yet (created by the first /goal)"
}

p4() { bash "$REPO/scripts/site/start_container.sh" "$IMAGE" "$DEX" --name "$NAME" || FAILED=1; }

p5() {  # the package, then DexBench's GPU smoke with l2's physics backend (Newton)
  dexec /isaac-sim/python.sh -c "import dexbench_arena; dexbench_arena.register_components()" \
    && ok "dexbench_arena registers" || { bad "import dexbench_arena"; fix "image or PYTHONPATH"; return; }
  local out; out=$(to 1200 "$DOCKER" exec "${EXEC_AS[@]}" -w "$WS" "$NAME" /isaac-sim/python.sh \
    /opt/dexbench-smoke-simulation.py --viz none --enable_cameras --device cuda:0 --presets newton 2>&1)
  echo "$out" | tail -5
  echo "$out" | grep -q 'SIMULATION_GPU_SMOKE=' && ok "GPU smoke (newton)" || { bad "GPU smoke (newton)"; fix "driver / RTX: ask the organizers"; }
}

p6() {  # l2's cell without episodes, then one row with DexBench's own HoldPose (none of our policy code)
  dexec /isaac-sim/python.sh scripts/evaluation/run_benchmark_cell.py --task l2 --cell train --version v1 \
    --model ours-preflight --model-entry '{"key":"ours-preflight","label":"ours-preflight","note":"P6","policy":{"type":"dexbench_arena.policy.hold_pose_policy.HoldPosePolicy"}}' \
    --slices '{"train_0":[0,1]}' --checkpoint preflight --prepare_only --output "$WS/outputs/ours/preflight-$(date +%s)" \
    > "$LOGS/P6a.log" 2>&1 && ok "l2 train prepare_only" || { bad "prepare_only (see $LOGS/P6a.log)"; fix "frozen rows (P2)"; return; }
  uv run python -m harness.run --strategy s0-builtin --tier smoke --fresh && ok "s0-builtin: one l2 row" \
    || { bad "s0-builtin"; fix "scene/assets/cameras: runs/<run_id>/ and the benchmark log"; }
}

one() {
  echo "== $1 $(date +%H:%M:%S)"
  case "$1" in
    P0) p0 ;; P2) p2 ;; P3) p3 ;; status) status ;; A0) a0 ;; P4) p4 ;; P5) p5 ;; P6) p6 ;;
    *) echo "unknown step $1"; exit 2 ;;
  esac
}

case "${1:-}" in
  -h|--help|"") sed -n 2,8p "$0"; exit 0 ;;
esac
exec > >(tee -a "$LOGS/steps.log") 2>&1   # everything also goes to the log, as it happens
if [ "$1" = --from ]; then
  go=0
  for s in P4 P5 P6; do
    [ "$s" = "${2:?--from needs P4, P5 or P6}" ] && go=1
    [ $go = 1 ] || continue
    one "$s"
    [ $FAILED = 0 ] || { echo "stopped at $s"; exit 1; }
  done
else
  one "$1"
fi
exit $FAILED

# 현장 기동(bring-up) 순서와 단계별 스모크 계획

> 대상: 2026-12-15 08:30–10:45. 목표는 conductor 시작 전에 "어느 층이 고장 났는지"를 한 단계씩 좁혀 확인하는 것이다.
> 근거: DexBench @769724a의 `docker/README.md`, `docs/Getting_Started.md`, `scripts/evaluation/eval_launch/QUICKSTART.md`, `docker/setup/entrypoint.sh`, `experiment_configs/benchmark/db_l2_eval_train.yaml`.

## 0. 지금 모르는 것과 가정

| 모르는 것 | 가정 | 틀리면 |
|---|---|---|
| GPU 제공 방식 | R: SSH로 들어가는 원격 Linux 서버(docker 권한 있음). 노트북은 SSH·tmux 조종석 | M: 이미 Isaac Sim 컨테이너 안(docker 없음) → `docker_bin`을 로컬 shim으로(T3). L: 현장 워크스테이션 → R과 같음 |
| DexBench 이미지 사전 빌드 여부 | 없음. 우리가 `python3 docker/build.py` | 있으면 P3를 건너뛰고 태그만 harness에 적는다 |
| 회선 | nvcr.io·huggingface.co·github.com·api.openai.com 접근 가능 | 기반 이미지 pull이 막히면 운영진 이미지 요청(사람) |
| Codex 실행 위치 | GPU 서버에서 conductor와 같은 호스트(하네스가 `docker exec`를 쓰므로) | 노트북에서만 가능하면 SSH 래퍼 `docker_bin = "ssh gpu docker"`(T3 노트) |

확인된 사실(문서·공개 API):
- 자산 `RLWRLD/DexBench-assets`는 공개, 고정 리비전 전체 2.48 GB → 일부만 받지 않고 전체를 받는다. `DexBench-eval`도 공개. 학습 데이터셋(105 GB)은 필요 없다.
- 기반 이미지 `nvcr.io/nvidia/isaac-sim@sha256:af1d…` 위에 빌드. 첫 RTX 실행은 셰이더 컴파일로 수 분 걸린다.
- 이미지 엔트리포인트는 인자를 호스트 사용자로 `bash -ic`에 넘긴다. 반면 그냥 `docker exec`는 root로 돌아 `outputs/`·`/tmp/Assets`에 root 소유 파일을 남긴다(엔트리포인트 주석이 경고). 우리 하네스는 지금 `-u` 없이 exec한다 → **T1에서 고친다**.
- 이미지 안 소스 위치는 `/workspaces/dexbench_arena`, `outputs/`는 호스트에서 bind mount. `harness.example.toml`의 `/workspace/DexBench`는 추측값이었다 → T1에서 바로잡는다.
- `db_l2_eval_train.yaml`은 그대로 돌리면 시뮬레이터 안 `HoldPosePolicy` 기준선이다. 즉 우리 코드 없이 l2 장면·카메라·채점을 확인할 수 있다(단 120행이라 1행으로 잘라야 한다 → P6).

## 1. 오늘 사람이 할 일 (전날)

1. 운영진에게 묻기(가능하면 오늘): GPU 제공 방식(SSH/로컬/컨테이너), docker 권한, DexBench 이미지 사전 빌드 여부, Codex를 GPU 서버에서 돌려도 되는지, 08:30–10:30 사이 설치 작업 허용 여부.
2. GPU 서버에 넣을 것: 이 저장소 clone 권한(비공개 → deploy key 또는 `gh auth login`), Codex 로그인 수단(`codex login --device-auth` 또는 API 키), OpenAI 키.
3. PR 머지 순서는 RUNBOOK 0절 그대로.

## 2. 현장 순서와 스모크 사다리 (v2: 교차 검수 반영, `docs/reviews/2026-12-14-site-bringup-review.md`)

원칙: 아래층이 통과해야 위층을 돌린다. 각 단계는 다시 돌려도 안전하다. 무거운 것(기반 이미지 pull, 자산)은 맨 먼저 백그라운드로 시작하고, 기다리는 동안 컨테이너와 무관한 점검(G5, A0)을 한다. P 단계는 `scripts/site/preflight.sh`가 로그를 `runs/onsite/preflight/<단계>.log`에 남긴다. G 단계는 지금처럼 `runs/onsite/report.json`에 남긴다.

| 시각(목표) | 단계 | 내용 | 통과 기준 | 실패하면 |
|---|---|---|---|---|
| 08:30 | P0 호스트 | GPU 이름·드라이버·VRAM(≥ 16 GB), RAM, CPU 아키텍처(x86_64), Docker Root Dir 여유 ≥ 60 GB, `docker info`, `docker run --rm --gpus all ubuntu nvidia-smi`, `docker manifest inspect <기반 이미지>`, 도구(git, python3, uv, tmux, ffmpeg, codex), HTTPS 4곳 | 전부 참 | GPU·toolkit·pull 권한은 운영진. 도구는 사용자 공간에 설치 |
| 08:35 | P2·P3 시작 | DexBench clone @고정 커밋 + 서브모듈 2개 → 백그라운드로 `docker/build.py`(기반 이미지 pull 포함), 자산 2.5 GB, `--eval-conditions` | 각 로그의 종료 코드 0 | 09:20에 기반 이미지 pull이 끝나지 않았으면 운영진에게 이미지 요청 |
| 08:40 | P1 | 우리 저장소 clone, `uv sync`, `uv run pytest -q` | 통과 | — |
| 08:45 | G5 | Astra 도구 호출 1회 | ok | `astra_ok = false`(S3 건너뜀, G4 생략) |
| 08:50 | A0 에이전트 준비 | `codex --version`, 로그인 상태, conductor가 쓸 모델로 1문장 `codex exec`, `~/.codex/goals_1.sqlite` 존재 | 전부 참 | 로그인·모델은 사람. 이게 안 되면 conductor 자체가 안 됨 |
| ~09:30 | P3 끝 | `verify_reproducibility.py --check image` | 이미지 존재(검사 실패는 기록만) | — |
| 09:30 | P4 컨테이너 | `scripts/site/start_container.sh`: `-d --init --gpus all --network host --ipc host`, 공식과 같은 home 마운트, assets·`db_conditions` 읽기 전용, outputs 쓰기, 명령 `"exec sleep infinity"`(단일 문자열). 3초 뒤 Running·logs·`exec -u … id`. 실제 사용자로 HOME·`/tmp/Assets`·`outputs/ours`에 쓰기, 호스트↔컨테이너 같은 파일 왕복 | 전부 참, 파일 소유자 = 호스트 사용자 | 같은 이름의 다른 컨테이너가 있으면 멈추고 알림 |
| 09:40 | P5 시뮬레이터 | (a) `import dexbench_arena; dexbench_arena.register_components()` (b) **`/opt/dexbench-smoke-simulation.py … --presets newton`**(l2가 쓰는 백엔드). physx는 시간이 남을 때만 | (a) 0 (b) 0 + `SIMULATION_GPU_SMOKE=` | (a) 이미지·PYTHONPATH (b) 드라이버·RTX → 운영진 |
| 10:00 | P6 l2 셀 | (a) `run_benchmark_cell --task l2 --cell train --prepare_only` (b) `harness.run --strategy s0-builtin --tier smoke --fresh`: 내장 HoldPose(우리 정책 코드 없음)로 train_0 1행 | (a) 0 (b) 1행 완료, 프레임 있음 | (a) 고정 행 (b) 장면·자산·카메라. 둘 다 통과했는데 G2가 실패하면 우리 정책 경로 문제 |
| 10:10 | G1 | 기존 | | |
| 10:15 | G2 / G3 | 경로 B / 경로 A S0 2행(fresh). `sec_per_episode`는 G2, 없으면 G3 | 기존 + 프레임 안 픽셀 표준편차 ≥ 2 | 10:30이 넘으면 통과한 경로 하나로 출발 |
| 10:25 | G4 | G5가 통과했을 때만 | | 실패하면 `astra_ok = false` |
| 10:30 | G6 에이전트 고리 | `tmux -L dexbench kill-server` 후 conductor와 같은 방식으로 Codex를 띄워 `/goal`: "`harness.run --strategy s0-smoke --tier smoke --fresh` 1회, 결과 줄 보고, `strategies/s0-smoke/HANDOFF.md` 작성, 완료" | 장부 줄 +1, goal complete(또는 exec 드라이버에서 새 HANDOFF), 10분 이내 | 5분 안에 tmux가 안 되면 `driver = "exec"`로 한 번 더. 실패하면 `capture-pane`을 보고 사람이 판단 |
| 10:45 | conductor | RUNBOOK 5절 | | |

미리 정한 판단: (1) 08:30 운영진에게 사전 빌드 이미지 여부 확인, 09:20에 pull이 안 끝났으면 요청. (2) 정책 경로: G3 통과 → A, 아니면 G2 통과 → B. 10:30이 넘으면 남은 관문은 생략한다. (3) G6 tmux가 5분 안에 안 되면 exec 드라이버.

## 3. 구현 과제 (이슈 1개, 브랜치 `harness/site-bringup`, #28 위에 쌓음, 순서대로)

- **T1 exec 환경**: `HarnessConfig.exec_user`(기본 호스트 `uid:gid`, 빈 문자열이면 끔)·`exec_home`(기본 `/home/<user>`)·`server_bind_host`(기본 = `server_host`). `build_argv`와 G1의 exec에 `-u`·`-e HOME=`를 넣고, `_kill_in_container`는 root 그대로. `harness.example.toml`은 `/workspaces/dexbench_arena` 기준. `run_cell(fresh=)` + `harness.run --fresh`. `infra_rows`는 S1–S4 기록만 셈. onsite: 관문은 fresh, G4는 G5 통과 시에만, `sec_per_episode`는 G2 없으면 G3, 프레임 대비(픽셀 표준편차) 검사. 시험: argv, fresh, infra_rows, G4 생략, G3 대체.
- **T2 `scripts/site/start_container.sh <image> <dexbench_dir>`**: 위 P4. `--dry-run`은 docker 명령만 출력. 같은 이름의 컨테이너가 이미 돌면 이미지·마운트를 비교해, 같으면 그대로 두고 다르면 exit 1. 시험: `--dry-run` 출력, 가짜 docker로 재사용·불일치.
- **T5 `s0-builtin`과 경로 `builtin`**: `strategies/s0-builtin/strategy.toml`(`path = "builtin"`, smoke 1행). `model_entry`의 policy = `{"type": "dexbench_arena.policy.hold_pose_policy.HoldPosePolicy"}`. 시험: argv의 `--model-entry`.
- **T6 G6**: `harness/onsite.py`의 `g6(repo, plan_model, driver)`와 `prompts/goals/g6-smoke.md`. 장부 줄 증가 + complete를 기다림(제한 10분). 실패하면 `capture-pane` 꼬리를 결과에 넣음. 시험: 가짜 드라이버(성공·시간 초과).
- **T4' `scripts/site/preflight.sh [--from P2] [P0|P2|P3|P4|P5|P6]`**: P 단계를 셸 함수로. 로그·종료 코드를 남기고, 실패하면 고칠 곳 한 줄을 출력. P2·P3는 `nohup` 백그라운드와 `status` 하위 명령. 시험: `bash -n`, 가짜 docker로 P4 `--dry-run`.
- **T7 RUNBOOK**: 2–4절을 위 시간표로 바꾸고, 시나리오 R/L/M별 첫 명령, 미리 정한 판단, "정책 수정은 경로 A에서도 실행마다 `outputs/code/<sha>`로 복사된다"를 적음.
- (삭제) T3 docker shim: 두 검수가 모두 보류를 권함. M 환경이면 RUNBOOK의 수동 절차를 따른다.
- 11:17 이후: 실제 Codex + 가짜 docker로 G6과 conductor 1전략 리허설(Mac, exec 드라이버).

## 4. 하지 않는 것

- 리더보드 제출용 `/participant` 실행 방식은 쓰지 않는다(대회 제출 형식이 확인되면 그때).
- 다중 시뮬레이터 병렬은 넣지 않는다.

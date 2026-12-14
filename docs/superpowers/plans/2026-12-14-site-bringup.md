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

## 2. 현장 순서와 스모크 사다리

원칙: 아래층이 통과해야 위층을 돌린다. 각 단계는 다시 돌려도 안전하다(idempotent). 결과는 `runs/onsite/report.json`의 `prep`(P)·`gates`(G)에 쌓인다. 무거운 것(P2 자산, P3 이미지)은 맨 먼저 백그라운드로 시작한다.

| 단계 | 내용 | 통과 기준 | 예상 시간 | 실패하면 |
|---|---|---|---|---|
| P0 호스트 | `nvidia-smi`(RT 코어 계열 이름, 메모리 ≥ 16 GB), 디스크 여유 ≥ 80 GB, `docker info`, `docker run --rm --gpus all <기반 이미지 또는 ubuntu> nvidia-smi`(container toolkit), 도구(git, python3, uv, tmux, ffmpeg, codex), 회선 4곳 HTTPS | 전부 참 | 2분 | GPU·toolkit 문제는 운영진. 도구는 설치(uv·codex는 사용자 공간 설치) |
| P1 저장소 | 우리 저장소 clone + `uv sync` + `uv run pytest -q` | 통과 | 3분 | — |
| P2 DexBench·데이터 | DexBench clone @고정 커밋, 서브모듈 2개, `./scripts/download_assets.sh`(2.5 GB), `./scripts/download_datasets.sh --eval-conditions` | `outputs/db_conditions/db_l2_*` 존재, 스크립트 exit 0 | 5–15분 (백그라운드) | 회선 문제면 운영진 사본 요청 |
| P3 이미지 | `python3 docker/build.py` (또는 제공 이미지 태그 확인) + `verify_reproducibility.py --check image` | 이미지 존재, 검사 exit 0 | 15–40분 (백그라운드, P2와 병렬) | 검사 실패는 기록만 하고 진행(리더보드 제출이 아니면 필수 아님) |
| P4 컨테이너 | `scripts/site/start_container.sh`: 이름 `dexbench`, `-d`, `--gpus all --network host --ipc host`, 사용자 환경변수, assets 읽기 전용, outputs 쓰기, 명령 `sleep infinity` | `docker exec -u` 로 `outputs/ours`에 쓴 파일이 호스트 사용자 소유 | 1분 | 마운트 경로·사용자 매핑 확인 |
| P5 시뮬레이터 | (a) `import dexbench_arena; dexbench_arena.register_components()` (b) `/opt/dexbench-smoke-simulation.py --viz none --enable_cameras --device cuda:0 --presets physx` | (a) exit 0 (b) exit 0 + `SIMULATION_GPU_SMOKE=` JSON | (a) 1분 (b) 3–10분(첫 셰이더 컴파일) | (a) 실패 = 이미지/PYTHONPATH (b) 실패 = 드라이버·RTX. 운영진 |
| P6 l2 셀 | (a) `run_benchmark_cell.py --task l2 --cell train --prepare_only` (b) 내장 HoldPose(`s0-builtin`, 우리 코드 없음)로 l2 train_0 1행 | (a) exit 0 (b) 1행 완료, 영상 프레임 밝기 ≥ 2, 벽시계 기록 | (a) 1분 (b) 3–6분 | (a) = 고정 행·셀 문제 (b) = 장면·자산·카메라. 이 둘이 통과했는데 G2가 실패하면 우리 하네스 문제로 좁혀진다 |
| G1 | 기존: GPU 이름, 컨테이너 실행 중, `db_conditions` | | 즉시 | |
| G2 | 기존: 경로 B(호스트 키트 서버) S0 2행, `sec_per_episode` 실측 | | 5–8분 | P6(b)와 비교해 원인 분리 |
| G3 | 기존: 경로 A(벤치 프로세스 안) S0 2행 | | 5–8분 | 경로 B로 |
| G4 | 기존: 첫 응답 45 s 지연 | | 6분 | `astra_ok=false` |
| G5 | 기존: Astra 도구 호출 1회 | | 즉시 | S3 건너뜀 |
| G6 에이전트 고리 | Codex를 conductor와 같은 방식(같은 바이너리·모델·`--dangerously-bypass-approvals-and-sandbox`, tmux)으로 띄워 `/goal`로 "s0-smoke smoke 1회 실행 후 결과 줄 보고·완료"를 시킴 | 결과 장부에 새 줄 + goal 상태 complete(≤ 10분) | 5–10분 | Codex 샌드박스·docker 소켓 권한·로그인 문제. `driver = "exec"` 시도 |

G6을 넣는 이유: 지금까지 가짜 드라이버로만 시험했다. 실제 Codex가 GPU 호스트에서 `uv run python -m harness.run`을 끝까지 기다리는지, docker 소켓에 닿는지는 conductor를 띄운 뒤에야 드러난다. 그 시점은 이미 랍스터 룰 안이다.

시간 배치(목표): 08:30 P0 → P1 → P2·P3 백그라운드 시작 → (기다리는 동안 RUNBOOK 2절 운영진 질문, harness.toml·conductor.toml 작성) → P4 → P5 → P6 → 10:30 G1–G5 → G6 → 10:45 conductor. P3가 10:15까지 안 끝나면 운영진 이미지 요청과 함께 conductor 시작을 미루고 S1 상한이 줄어드는 것(자동)을 받아들인다.

## 3. 구현 과제 (이슈 1개, 브랜치 `harness/site-bringup`, #28 위에 쌓음)

- **T1 exec 사용자·실제 경로**: `HarnessConfig.exec_user`(기본 `"<uid>:<gid>"` 자동)·`exec_home`(기본 `/home/<user>`). `build_argv`·`_kill_in_container`·G1의 `docker exec`에 `-u`·`-e HOME=` 추가. `harness.example.toml`을 `/workspaces/dexbench_arena` 기준으로 고침. 시험: argv에 `-u`가 있고, 설정이 빈 문자열이면 빠진다.
- **T2 `scripts/site/start_container.sh`**: harness.toml이 아니라 인자(이미지 태그, DexBench 경로)를 받음. 이미 같은 이름이 돌고 있으면 그대로 둠. 시험: shellcheck 수준 + `--dry-run` 출력 비교.
- **T3 `scripts/site/docker_local.py`**: docker가 없는 환경용. `exec [-u U] [-e K[=V]] [-w D] NAME CMD…`를 로컬 실행으로(`-u`는 무시), `inspect -f {{.State.Running}} NAME` → `true`. `docker_bin = "python3 scripts/site/docker_local.py"`. 시험: env·cwd 전달, 종료 코드 전달.
- **T4 `harness/site.py` + `scripts/onsite_check.sh`**: P0–P6을 함수로(`sh` 주입, 기존 onsite 시험 방식), 결과를 `report.json`의 `prep`에. `onsite_check.sh`는 P0…P6, G1…G6 순서로 돌리되 이름을 주면 그것만, `--from P4`면 거기서부터. 실패하면 멈추고 고칠 곳 한 줄을 출력. 시험: 가짜 `sh`로 통과·실패·`--from`.
- **T5 `s0-builtin`과 경로 `builtin`**: `strategies/s0-builtin/strategy.toml`(`path = "builtin"`, l2 smoke 1행). `model_entry`가 `{"type": "dexbench_arena.policy.hold_pose_policy.HoldPosePolicy"}`를 냄. 시험: argv의 `--model-entry` JSON.
- **T6 G6 에이전트 고리**: `harness/onsite.py`에 `g6(repo, plan)`: `TmuxGoalDriver`(또는 exec 드라이버)로 `prompts/goals/g6-smoke.md`를 보내고 장부 줄 수 증가 + status complete를 10분 안에 기다림. 시험: 가짜 드라이버.
- **T7 RUNBOOK**: 2–4절을 위 사다리와 시간 배치로 바꾸고, 시나리오 R/L/M별 첫 명령을 적음.

## 4. 하지 않는 것

- 리더보드 제출용 `/participant` 실행 방식은 쓰지 않는다(대회 제출 형식이 확인되면 그때).
- 다중 시뮬레이터 병렬, newton 백엔드 스모크는 넣지 않는다(시간 대비 이득 없음).

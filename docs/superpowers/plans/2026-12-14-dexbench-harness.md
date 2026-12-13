# DexBench 랄프톤 트랙 2 — 자동 튜닝 하네스 구현 계획 (초안 v0)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 대회 당일 GPU 서버에서 Codex가 사람 개입 없이 "전략 코드 수정 → DexBench 평가 → 점수 기록"을 여러 전략에 대해 순차로 반복할 수 있게 하는 하네스를 미리 만들어 둔다.

**Architecture:** 정책은 DexBench 정책 서버 키트(`ServedPolicy.predict(images, state, prompt)`)로 컨테이너 밖에서 돈다. 하네스는 (1) 전략 하나를 서버로 띄우고 (2) 공식 실행기 `run_benchmark_cell.py`를 정해진 행(slice)에만 돌리고 (3) 성공 수를 장부(`results/ledger.jsonl`)에 쌓고 (4) 대기열의 다음 전략으로 넘어간다. Mac에서도 전 과정을 시험할 수 있게 가짜 시뮬레이터(`mock_sim`)를 둔다.

**Tech Stack:** Python 3.11, uv, numpy, Pillow, requests, scipy, pytest, `dexbench-policy-server` 0.1.0 (DexBench @ `769724a`), OpenAI Responses API(Astra), Codex CLI 0.162 (`codex exec`), GitHub(gh), tmux.

**Spec:** 이 문서 1–5절이 스펙이다. 근거 자료: `~/Downloads/dexbench_explainer.html`(2026-12-13 기준 설명서), DexBench 저장소 `769724a`(README, `CONNECT_YOUR_POLICY.md`, `QUICKSTART.md`, `run_benchmark_cell.py`, `score_benchmark_cells.py`, `task_recipes/db_l2.txt`, `benchmark/models.py`), Luma 행사 페이지.

## 검수 이력

| 판 | 누가 | 반영 내용 |
|---|---|---|
| v0 | Claude 초안 | — |
| v1 | Gemini 검수 | (채울 것) |
| v1 | ChatGPT Web 검수 | (채울 것) |
| v2 | 최종 | 두 검수 반영표 |

---

## 1. 대회 상세 (확인된 것 / 현장에서 확인할 것)

**확인된 것 (Luma, 설명서)**
- 행사: Ralphthon Physical with OpenAI @EO BOLD, **2026-12-15(화)**, GS타워 25층. 주최 Team Attention.
- 시간표: 08:30 체크인 · 09:00 오프닝 · **10:30 제작 시작** · **11:30 랍스터 룰·점심** · 12:30/13:00 패널 · **15:30 제출 마감** · 15:45 포스터 데모·심사 · 17:30 시상.
- 트랙 2(RLWRLD DexBench Challenge): "Codex와 GPT-6.2 Astra로 15개 과제 중 하나를 시뮬레이션에서 푼다. 하드웨어 필요 없음." 참가자당 Codex 크레딧 $300.
- 랄프톤 취지: "코딩 에이전트가 구현을 맡고, 사람은 무엇을 만들지 정한다." 심사는 위임 정도와 검증 방식을 본다(트랙 1 문구: "무엇이 안 됐고, Codex와 무엇을 바꿨고, 어떻게 확인했는지").
- 실제 제작 시간: 10:30–15:30, **5시간**. 그중 11:30–12:30은 랍스터 룰(사람이 자리를 비워도 에이전트가 계속 도는 시간으로 추정).

**현장에서 확인할 것 (첫 30분 안에)**
1. GPU 환경 제공 방식(SSH? 어떤 GPU? Docker 이미지 빌드돼 있나? 에셋·평가 행 받아져 있나?).
2. 랍스터 룰의 정확한 내용(노트북 덮개? 키보드 금지? 몇 분?).
3. **대회 전에 작성한 코드의 허용 범위** — 하네스(인프라)는 괜찮은가, 정책 코드는?
4. VLA(GR00T) 사용 허용 여부.
5. 모델 이름: Luma는 "GPT-6.2 Astra", ralphthon.org는 "GPT-6.3 Astra". 저장소 기본값은 `gpt-6-astra`. API 모델 ID를 받는다.
6. 제출 형식(`/physical/submit`), 점수 기준(어느 셀, 몇 행).

## 2. DexBench 요약 (하네스가 지켜야 할 계약)

- **입력:** 카메라 최대 4대(`camera_ego_left/right`, `camera_wrist_left/right`, 640×360 uint8 RGB), 관절 62개(rad), 영어 지시문. 물체 위치·depth는 주지 않는다.
- **출력:** `(action_horizon ≥ 16, 62)` 절대 관절 목표(rad). 30 Hz, 16스텝 실행 후 다시 묻는다(약 0.53 s).
- **관절 순서:** 키트의 `rby1_wuji2_joint_names.json`. 0–6 왼팔, 7–13 오른팔, 14–15 머리, 16–55 양손(20+20), 56–61 몸통.
- **요청에 에피소드 ID가 없다.** HTTP 클라이언트는 reset을 서버에 알리지 않는다. 상태 기계를 쓰는 정책은 에피소드 경계를 스스로 알아내야 한다.
- **서버 계약:** `GET /info`, `POST /predict`, `GET /health`, Bearer 토큰(`--token-file`), 준비되면 `Server ready on ...` 한 줄.
- **점수:** 셀 = 시험 조건(l2: `train`, `ga_o`, `ga_s`, `ga_os`), 행 = 고정 시작 상태. l2 `train` 셀에는 Run `train_0`, `train_1`이 있다. 행 선택은 `--slices '{"train_0": [0, 20]}'`. 공식 점수는 `run_benchmark_cell.py` + `score_benchmark_cells.py`로만 낸다. `env_server.py`, `policy_runner.py` 결과는 점수가 아니다.
- **우리 서버 등록:** `--model ourkey --model-entry '{"key","label","policy":{"type":"dexbench_arena.policy.cosmos3_joint_policy.Cosmos3JointPolicy","remote_url":"http://127.0.0.1:<port>","remote_api_token":"${oc.env:DEXBENCH_POLICY_API_TOKEN,null}","policy_device":"cpu"}}'`. 결과는 `community` 그룹으로 따로 집계된다.
- **공식 Astra 기준:** `models.py`의 `astra_l0`, `astra_l1_generic`, `astra_l1_shapes`(trial 그룹). l2에서 0/10, 0/20, 0/20.
- **금지:** 환경 설정 변경(제한 시간·물리·렌더 변수), 시뮬레이터 내부 상태를 정책 입력으로 쓰기.

## 3. 전략

**한 줄:** RLWRLD의 Astra가 l2(케이지 상자 → 컨베이어, 25 s)에서 진 두 이유 — *느림*과 *잡았는지 모름* — 를 고친다. Astra는 "다음에 어떤 도구를 쓸지"만 고르고, 움직임은 IK 스킬이, 판정은 검증기가 맡는다.

**과제 선택:** 1순위 l2(v1 최고 72.9%, 판정 관대, 손 놓기 불필요). 플랜 B h1(접시 쌓기, Astra가 카트 위까지 9/10). 12:30까지 l2 dev 행에서 0건이면 h1로 바꾼다.

**전략 목록 (전략 1개 = 이슈 1개 = 브랜치 1개)**

| ID | 브랜치 | 내용 | 가설 / 보여줄 것 | 당일 의존 |
|---|---|---|---|---|
| S0 | `strategy/s0-hold` | 키트 `HoldPose` + 응답 지연 시험용 `SlowHold(sec)` | 파이프라인이 끝까지 돈다; 서버가 30–60 s 늦게 답해도 시뮬레이터가 기다린다 | 없음 |
| S1 | `strategy/s1-official-astra` | 공식 `astra_l1_shapes` 그대로 (서버 없음, 등록 모델 실행) | RLWRLD의 0건 재현, 호출당 시간·비용 실측 | Astra 키 |
| S2 | `strategy/s2-scripted-l2` | Astra 없이 고정 순서 스크립트 + IK (잡기→들기→빼기→몸통 회전→내리기→정지) | 스크립트만으로 어디까지 가나 (기여도 표의 "Astra 없음" 줄) | URDF·IK |
| S3 | `strategy/s3-astra-tools-l2` | Astra가 도구(JSON) 선택, S2의 스킬이 실행, 단계가 바뀔 때만 호출 | 주 전략. 공식 Astra 0 → ? | S2, Astra |
| S4 | `strategy/s4-grasp-verifier` | S3 + 검증기(손가락 명령−실측 차, 들림 판정)를 Astra에 숫자로 보고 | "잡았는지 모름" 해결 효과 | S3 |
| S5 | `strategy/s5-stereo-perception` | S4 + `perceive_box`(ZED Mini 스테레오 SGBM 깊이 → 상자 중심·폭) | 사진 짐작 → cm 숫자 | S4 |
| S6 | `strategy/s6-h1-plan-b` | S5 구조를 h1에 이식 | 플랜 B | S5 |
| S7 | `strategy/s7-groot-astra` | GR00T가 잡기 제안, Astra가 실패 시 개입 | **이슈만 만들고 보류**: VLA 허용 + 서빙 GPU 확인 뒤 | 규칙 확인 |

**기여도 표 (발표용):** S1(공식 Astra) → S2(스크립트만) → S3(+Astra 도구 선택) → S4(+검증기) → S5(+스테레오). 모두 **같은 발표 행**에서 잰다.

**개발 행과 발표 행을 나눈다.** 튜닝은 `train_1` 행 `[0, 10)`(dev), 발표 숫자는 `train_0` 행 `[0, 20)`(score)와 `ga_s` `[0, 20)`. 공식 Astra 실험이 "Train 앞 20행"을 썼으므로 score 행이 그와 겹치는지 현장에서 확인한다. 두 집합이 겹치면 하네스가 거부한다.

## 4. 하네스 설계

### 4-1. 무엇이 어디서 도나

```
노트북(조종석) ──SSH──▶ GPU 서버
                         tmux: codex(autotune) ─ 전략 코드 수정, harness 실행
                         harness.run ─ 정책 서버(subprocess, 컨테이너 밖) ◀─HTTP─ docker: Isaac Sim + run_benchmark_cell.py
                                                         └─ Astra(OpenAI API), 예산 상한
```

### 4-2. 파일 구조

```
AGENTS.md                 전역 규칙(Karpathy 4원칙) + 프로젝트 규칙(아래 4-5)
CLAUDE.md, GEMINI.md      @AGENTS.md
pyproject.toml            uv 프로젝트, dexbench-policy-server를 git+subdirectory로 고정
harness/
  joints.py               관절 이름·구역 슬라이스, hold(), validate_chunk()
  episode.py              EpisodeTracker: 에피소드 ID 없이 경계 판정
  astra.py                AstraClient + Budget(호출 수·달러 상한), 모든 호출 로그
  sim.py                  build_sim_command(): docker/mock 실행 명령 만들기
  mock_sim.py             가짜 시뮬레이터 클라이언트(Mac 시험용, 같은 결과 파일 형식)
  run.py                  run_cell(RunSpec) -> RunRecord, 서버 수명 관리, 장부 기록
  queue.py                queue.toml 순차 실행, 재개, 인프라 실패 1회 재시도
  report.py               장부 → results/LEADERBOARD.md (k/n, Beta 95% 구간)
  autotune.py             전략마다 worktree + codex exec 반복(시간 상자) → score 실행
strategies/<id>/
  strategy.toml           task, cells, 설명, needs_astra
  policy.py               class Policy(ServedPolicy)
  GOAL.md                 Codex에게 주는 목표·완료 조건·금지 사항
  test_policy.py          mock_sim 기준 수용 시험
queue.toml                당일 대기열
scripts/onsite_check.sh   현장 첫 30분 점검(GPU, docker, 에셋, S0 1에피소드, SlowHold 지연 내성)
results/ledger.jsonl      커밋함(작음). runs/ 는 gitignore(영상·로그)
```

### 4-3. 핵심 인터페이스 (태스크들이 공유)

```python
# harness/run.py
@dataclass(frozen=True)
class RunSpec:
    strategy: str                 # "s0-hold" 또는 등록 모델이면 "model:astra_l1_shapes"
    task: str                     # "l2"
    cell: str                     # "train"
    slices: dict[str, tuple[int, int]]   # {"train_1": (0, 10)}
    mode: Literal["dev", "score"]
    sim: Literal["docker", "mock"]
    timeout_s: int                # 실행 전체 벽시계 상한

@dataclass
class RunRecord:
    run_id: str; spec: RunSpec; git_sha: str; started: str; wall_s: float
    status: Literal["ok", "infra_fail", "policy_fail", "timeout"]
    k: int | None; n: int | None
    astra_calls: int; astra_usd: float
    out_dir: str; note: str

def run_cell(spec: RunSpec, cfg: HarnessConfig) -> RunRecord
```

- `status` 규칙: 서버가 준비 줄을 못 냄·docker 오류·검은 화면 → `infra_fail`(재실행 대상, 시도 수 기록). 정책이 예외·잘못된 모양 → `policy_fail`(실패로 센다). 벽시계 초과 → `timeout`.
- 점수 파싱: dev 모드는 `arena_experiment_result.json`의 에피소드 `success`를 센다(채점기가 읽는 필드). score 모드는 컨테이너 안에서 공식 `score_benchmark_cells.py score`를 돌리고 그 JSON을 저장한다. **실제 결과 파일 구조는 현장 S0 실행으로 확인**하고 파서 시험의 고정 입력을 그 파일로 바꾼다.

### 4-4. 순차 실행과 Codex 자동 튜닝

- `python -m harness.queue queue.toml`: 항목을 위에서부터 하나씩. 같은 (전략, git sha, task, cell, slices)가 장부에 `ok`로 있으면 건너뛴다(재개). `infra_fail`은 1회 재실행. 끝나면 `report.py`.
- `python -m harness.autotune --strategies s3,s4,s5 --minutes 40 --iters 6`: 전략마다
  1. `git worktree add ../wt/<id> strategy/<id>`
  2. 반복: `codex exec -C ../wt/<id> -s danger-full-access -o runs/<id>/codex_<i>.md "<GOAL.md + 최근 장부 5줄 + 실패 영상 경로>"` → Codex가 `policy.py`를 고치고 dev 실행 → 하네스가 커밋(`autotune: <id> iter <i> dev k/n`)
  3. 시간 상자나 반복 상한이 차면 score 행으로 1회 실행, 다음 전략으로.
- 한 번에 GPU 1장·시뮬레이터 1개 기준이라 전략은 **순차**로만 돈다.
- 모든 프로세스는 GPU 서버의 tmux 안에서 돈다. 노트북을 닫아도 계속된다(랍스터 룰).

### 4-5. AGENTS.md에 덧붙일 프로젝트 규칙

1. 정책 입력은 `images`, `state`, `prompt`뿐이다. 시뮬레이터 내부 상태·물체 위치는 정책 코드에서 읽지 않는다(개발 중 오차 측정은 `runs/` 분석 스크립트에서만).
2. DexBench 저장소·환경 설정·제한 시간은 바꾸지 않는다.
3. 점수는 `harness.run`이 쓴 장부의 숫자만 보고한다. score 행으로 튜닝하지 않는다.
4. 무인 실행 중(autotune)에는 질문하려고 멈추지 않는다. 모호하면 더 보수적인 쪽을 택하고 `runs/<id>/QUESTIONS.md`에 적는다. (Karpathy 1원칙 "물어라"의 무인 모드 예외)
5. 한 브랜치는 한 전략만 바꾼다. `harness/`를 고쳐야 하면 별도 이슈로 낸다.

### 4-6. 작업 흐름과 검토

- **이슈 1개 = 전략 1개 = 브랜치 1개.** 하네스 작업(T1–T9)은 `harness/*` 브랜치·이슈로 따로 둔다.
- **이슈 단위 검토(구현 전):** 이슈 본문(가설, 완료 조건, 시험)을 Gemini에 보내 검토 → 반영 후 구현.
- **PR 단위 검토(머지 전):** 새 Claude 검토 에이전트 1회 + Gemini 1회. 두 검토 결과와 반영 여부를 PR 본문 표로 남긴다.
- **계획 전체 검토:** 이 문서를 ChatGPT Web과 Gemini가 각각 검토 → v2에 반영표.

## 5. 결정이 필요한 것 (사용자)

1. **정책 본문을 오늘 미리 쓸지.** 설명서는 "환경 준비와 측정은 미리, 정책 코드는 당일 Codex가 쓰는 것이 안전"이라고 판단했다. 추천: **하네스와 S0·S1은 오늘 완성.** S2–S6 브랜치에는 `strategy.toml`, `GOAL.md`, 수용 시험, `NotImplementedError` 뼈대만 두고 본문은 당일 Codex가 채운다. 현장에서 사전 코드가 허용되면 그때 본문 작성을 앞당길 수 있다.
2. GitHub 레포 공개 범위: 추천 **비공개** `choco9966/dexbench-ralphthon`.

---

## Global Constraints

- DexBench 고정 커밋 `769724a`; `dexbench-policy-server==0.1.0` (`git+https://github.com/RLWRLD/DexBench@769724a#subdirectory=source/dexbench_policy_server`).
- 행동 청크 `(≥16, 62)`, 유한한 절대 rad. 프레임 640×360 이하, 16:9.
- 제어 30 Hz, 16스텝 실행. l2 제한 25 s(시뮬레이션 시간).
- Astra 모델 ID는 설정값(`ASTRA_MODEL`, 기본 `gpt-6-astra`). 키는 `OPENAI_API_KEY` 환경변수에서만.
- Astra 예산 기본값: 실행당 호출 200회, 실행당 $5, 전체 $50(장부 누적). 초과하면 즉시 hold 동작으로 전환하고 기록.
- 토큰·키는 파일·장부·로그에 쓰지 않는다.
- Python 3.11, 시험은 `uv run pytest`가 Mac에서 GPU 없이 통과해야 한다.

## Review Focus

1. **느린 정책 응답:** Astra 호출이 30–60 s 걸릴 때 시뮬레이터 HTTP 클라이언트가 끊는가. → T10 `SlowHold`와 `onsite_check.sh`가 실측, 끊기면 Astra 호출을 백그라운드로 돌리고 그동안 hold를 답하는 방식으로 전환(T5 `AstraClient.choose_async`).
2. **에피소드 경계 놓침:** 다음 에피소드에 이전 상태 기계가 이어진다. → T3 시험(점프 리셋, 같은 프롬프트 연속 에피소드).
3. **무인 시간 중 중단:** 서버 프로세스가 남아 포트 충돌, 큐가 죽음. → T6 포트 정리 시험, T7 재개 시험.
4. **Astra 비용 폭주:** 반복 루프에서 무제한 호출. → T5 예산 시험.
5. **dev/score 행 겹침:** 발표 숫자가 튜닝 행에서 나온다. → T6 겹침 거부 시험.

---

## Tasks

### Task 1: 레포 뼈대와 규칙

**Files:** Create `pyproject.toml`, `.gitignore`, `harness/__init__.py`, `tests/test_smoke.py`; Modify `AGENTS.md`(4-5 규칙 추가)

- [ ] Step 1: `tests/test_smoke.py::test_kit_importable` — `from dexbench_policy_server import ServedPolicy` 가 되고 `HoldPose`가 있다.
- [ ] Step 2: `uv run pytest` → FAIL(패키지 없음)
- [ ] Step 3: `pyproject.toml`(Global Constraints의 의존성), `.gitignore`(`runs/`, `.venv/`, `*.mp4`), AGENTS.md에 4-5절 5개 규칙 추가
- [ ] Step 4: `uv sync && uv run pytest` → PASS
- [ ] Step 5: 커밋, GitHub 비공개 레포 생성·push

### Task 2: `harness/joints.py`

**Interfaces — Produces:** `JOINT_NAMES: list[str]`(62, 키트 JSON), `LEFT_ARM=slice(0,7)`, `RIGHT_ARM=slice(7,14)`, `HEAD=slice(14,16)`, `LEFT_HAND=` 키트 표 기준 인덱스 배열, `RIGHT_HAND`, `TORSO=slice(56,62)`; `hold(state: np.ndarray, horizon: int = 16) -> np.ndarray`; `validate_chunk(chunk: np.ndarray) -> None`(모양 `(≥16,62)`, 유한값 아니면 `ValueError`).

- [ ] Step 1: 시험 — `len(JOINT_NAMES)==62`; `JOINT_NAMES[0]=="left_arm_0"`, `[14]=="head_0"`, `[56]=="torso_0"`; 모든 구역 인덱스 합집합이 0..61을 정확히 한 번씩 덮음; `hold(zeros(62)).shape==(16,62)`; `validate_chunk(zeros((15,62)))`·NaN 포함 → `ValueError`.
- [ ] Step 2: FAIL 확인 → Step 3: 구현(손 인덱스는 CONNECT_YOUR_POLICY 표: 16–25 굽힘, 26–35 벌림, 36–45 중간, 46–55 끝; 각 블록 앞 5개 왼손) → Step 4: PASS → Step 5: 커밋

### Task 3: `harness/episode.py` EpisodeTracker

**Interfaces — Produces:** `class EpisodeTracker(jump_rad: float = 0.35)`, `.observe(state: np.ndarray, prompt: str) -> bool`(새 에피소드면 True), `.remember(chunk: np.ndarray) -> None`(마지막 실행될 16번째 행 저장), `.episode_index: int`.

판정: 첫 요청, 프롬프트 변경, 또는 팔·몸통 관절에서 `max|state - last_chunk[15]| > jump_rad`.

- [ ] Step 1: 시험 — 첫 호출 True; 명령대로 따라온 상태(오차 0.01) False; 시작 자세로 순간 복귀(팔 0.8 rad 점프) True; 같은 프롬프트로 두 에피소드 연속(mock 리셋)도 True; 손가락만 크게 벌어진 경우(접촉으로 덜 닫힘) False.
- [ ] Step 2–5: FAIL → 구현 → PASS → 커밋

### Task 4: `harness/mock_sim.py`

**Interfaces — Produces:** `run_mock(url: str, token: str, task: str, episodes: int, steps_per_episode: int, out_dir: Path, start_state: np.ndarray | None = None) -> MockReport`; `MockReport(requests: int, max_latency_s: float, errors: list[str])`. 매 요청에 4대 카메라 무작위 PNG(base64), 상태, 프롬프트를 보내고, 응답 청크의 16번째 행을 다음 상태로 삼는다. 에피소드 끝에 시작 자세로 리셋. `out_dir/arena/arena_experiment_result.json`에 에피소드별 `{"success": false}`를 실제와 같은 위치에 쓴다(구조는 현장에서 확인 후 고정).

- [ ] Step 1: 시험 — 키트 `HoldPose` 서버를 subprocess로 띄우고 `run_mock(episodes=2, steps=3)` → `requests==6`, `errors==[]`; 잘못된 토큰 → errors에 401.
- [ ] Step 2–5

### Task 5: `harness/astra.py`

**Interfaces — Produces:** `class Budget(max_calls: int, max_usd: float)`, `.charge(usd: float) -> None`(넘으면 `BudgetExceeded`); `class AstraClient(model: str, budget: Budget, timeout_s: float, log_path: Path, transport: Callable | None = None)`; `.choose(system: str, user: str, images: dict[str, np.ndarray], tools: list[dict]) -> dict | None` — Responses API 호출, 응답 JSON이 `tools` 중 하나의 이름·인자 스키마에 맞으면 dict, 아니면 None. 타임아웃·예산 초과도 None. 모든 호출은 `log_path`에 한 줄 JSON(지연, 토큰, 비용, 고른 도구; 키·이미지 원본 없음). `.choose_async(...) -> Future`.

- [ ] Step 1: 가짜 transport로 시험 — 정상 JSON → dict; 스키마 밖 도구 → None; 예산 2회에서 3번째 호출 → None이고 로그에 `budget_exceeded`; 타임아웃 → None; 로그 파일에 `OPENAI_API_KEY` 값이 없음.
- [ ] Step 2–5

### Task 6: `harness/sim.py` + `harness/run.py`

**Interfaces — Consumes:** T4 `run_mock`. **Produces:** 4-3절 `RunSpec`, `RunRecord`, `run_cell`; `HarnessConfig(dexbench_dir: Path, docker_container: str, port: int = 5811, ledger: Path)`; `build_sim_command(spec, cfg, out_dir) -> list[str]`; `parse_dev_result(out_dir) -> tuple[int, int]`; `DEV_SLICES`, `SCORE_SLICES` 상수.

- [ ] Step 1: 시험
  - `build_sim_command`(docker, `s0-hold`, l2 train `{"train_1":(0,10)}`)가 `docker exec <c> /isaac-sim/python.sh scripts/evaluation/run_benchmark_cell.py --task l2 --cell train --model s0-hold --model-entry <JSON> --slices '{"train_1": [0, 10]}' --output <dir> -- --viz none`과 같고, model-entry JSON에 토큰 값이 아닌 `${oc.env:DEXBENCH_POLICY_API_TOKEN,null}`이 들어 있다.
  - 등록 모델(`model:astra_l1_shapes`)이면 `--model-entry` 없이 `--model astra_l1_shapes`, 정책 서버를 띄우지 않는다.
  - mock 실행 `run_cell(s0-hold, sim="mock")` → `status=="ok"`, `k==0`, `n==2`, 장부에 한 줄.
  - 준비 줄이 안 나오는 정책 → `infra_fail`; `predict`가 예외 → `policy_fail`; `timeout_s=2`에 느린 정책 → `timeout`, 끝난 뒤 포트가 비어 있다.
  - `mode="score"`인데 slices가 `DEV_SLICES`와 겹침 → `ValueError`.
- [ ] Step 2–5

### Task 7: `harness/queue.py`

**Interfaces — Produces:** `load_queue(path: Path) -> list[RunSpec]`, `run_queue(specs, cfg, retries: int = 1) -> list[RunRecord]`, CLI `python -m harness.queue queue.toml`.

- [ ] Step 1: 시험 — 3항목 mock 대기열 순서대로 실행; 두 번째 실행 시 이미 `ok`인 항목 건너뜀; `infra_fail` 1회 재시도 후 기록에 `attempts=2`; 한 항목 실패해도 다음 항목 진행.
- [ ] Step 2–5

### Task 8: `harness/report.py`

**Interfaces — Produces:** `beta_interval(k: int, n: int) -> tuple[float, float]`(공식과 같은 Beta(k+1, n−k+1) 등꼬리 95%), `write_leaderboard(ledger: Path, out: Path) -> None`.

- [ ] Step 1: 시험 — `beta_interval(0, 20)`의 하한 0.0, 상한 ≈ 0.161; 장부 3줄 → 표에 전략×셀 `k/n (구간)`, score 모드만 "발표" 열, dev는 따로; `infra_fail`은 표에 안 들어가고 "재실행 필요" 목록으로.
- [ ] Step 2–5

### Task 9: `harness/autotune.py`

**Interfaces — Consumes:** T6 `run_cell`, T7. **Produces:** `autotune(strategies: list[str], minutes: int, iters: int, codex_bin: str = "codex") -> list[RunRecord]`, `build_codex_prompt(strategy_dir: Path, ledger_tail: list[RunRecord]) -> str`.

- [ ] Step 1: 시험 — `codex_bin`에 가짜 스크립트(파일 한 줄 고치고 종료)를 넣어 2전략 × 2반복 → 각 worktree 브랜치에 반복 커밋 2개, 전략마다 마지막에 score 실행 1회; 시간 상자 1분 초과 시 다음 전략으로; 프롬프트에 GOAL.md 전문과 장부 마지막 5줄 포함.
- [ ] Step 2: `codex exec --help`로 플래그(`-C`, `-s`, `-o`)를 확인해 명령을 고정
- [ ] Step 3–5

### Task 10: 전략 S0, S1 (완성)

**Files:** `strategies/s0-hold/{strategy.toml,policy.py,test_policy.py}`(HoldPose 재노출 + `SlowHold(delay_s)`), `strategies/s1-official-astra/strategy.toml`(registered model `astra_l1_shapes`), `queue.toml`, `scripts/onsite_check.sh`.

- [ ] Step 1: 시험 — S0 mock 2에피소드 OK; `SlowHold(delay_s=3)` mock 요청 지연 ≥3 s; `queue.toml` 로드 성공.
- [ ] Step 2–5; `onsite_check.sh`: `nvidia-smi`, docker 이미지, 에셋·평가 행 존재, S0 1에피소드(docker), `SlowHold(45)` 1에피소드로 지연 내성 확인, 결과 파일 구조를 `runs/onsite/result_schema.json`으로 저장.

### Task 11: 전략 이슈·브랜치 S2–S7

각 전략마다: GitHub 이슈(가설, 완료 조건, dev/score 행, 금지 사항) → Gemini 이슈 검토 반영 → 브랜치 `strategy/<id>`에 `strategy.toml`, `GOAL.md`, `policy.py` 뼈대, `test_policy.py`(mock: 모양·유한값·`predict` 1회 ≤ 0.2 s(Astra 호출 제외)·에피소드 리셋 시 상태 기계 초기화) → PR(초안).
완료 조건 예: S3 `GOAL.md` = "l2 train dev 행(train_1 0–10)에서 ≥3/10, Astra 호출 ≤ 8회/에피소드, 시험 통과". 본문 구현 범위는 5절 결정 1을 따른다.

### Task 12: 당일 운영 문서

`docs/RUNBOOK.md`: 시간표별 할 일(4-4, 설명서 13-7 기준), 플랜 B 전환 조건, 제출 전 점수 재계산 명령, 포스터용 표 생성(`report.py`).

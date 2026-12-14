# DexBench 랄프톤 트랙 2 — 자동 튜닝 하네스 구현 계획 (v1.1, 교차 검수 + /goal 운영 반영)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 대회 당일 GPU 서버에서 Codex가 사람 없이 "정책 수정 → DexBench 평가 → 실패 분석 → 재수정"을 돌리고, 여러 전략을 하나씩 순서대로 같은 행에서 평가할 수 있게 하는 **과제 독립적** 하네스를 오늘 만든다. l2 전용 정책 코드는 당일 Codex가 쓴다.

**Architecture:** 실행기 하나(`harness/run.py`)가 전략 하나를 정해진 행에서 공식 `run_benchmark_cell.py`로 돌리고 결과를 장부에 쌓는다. 대기열(`harness/queue.py`)은 절대 마감 시각을 지키며 전략을 순서대로 돌린다. 지휘자(`harness/conductor.py`)는 전략마다 Codex를 **`/goal` 목표 모드**로 띄우고(tmux), 목표 상태를 `~/.codex/goals_1.sqlite`에서 읽고, 장부를 보고 steer를 넣고, 전환 규칙(`prompts/STRATEGY_TRANSITION.md`)으로 다음 전략으로 넘긴다. 실험 루프 자체는 Codex가 `python -m harness.run`을 불러 돈다. 정책은 두 경로 중 현장 점검(G3)으로 고른다: **A. 컨테이너 안 정책**(공식 Astra 하네스의 팔 IK를 재사용) 또는 **B. 컨테이너 밖 정책 서버**(키트, 자체 IK).

**Tech Stack:** Python 3.11, uv(+`uv.lock`), numpy, Pillow, requests, scipy, pytest, ffmpeg, `dexbench-policy-server` (DexBench `769724af8cbf24691aa0623af542e6aeb606af68` subdirectory), OpenAI Responses API, Codex CLI 0.162, gh, tmux.

**Spec:** 이 문서 1–5절. 근거: `~/Downloads/dexbench_explainer.html`, DexBench `769724a` 원문, Luma 행사 페이지, 검수 기록 `docs/reviews/`.

## 검수 이력

| 판 | 검수 | 기록 |
|---|---|---|
| v0 | Claude 초안 | 커밋 `d5b6646` |
| v0 → v1 | Gemini (agy, plan 모드) 26항목 | `docs/reviews/2026-12-14-plan-v0-gemini.md` |
| v0 → v1 | ChatGPT Web (GPT, High) 67항목 | 대화: chatgpt.com/c/6b1f28b6-d6d8-83e8-8496-4f5b1b1ca97c, 반영표 6절 |
| v1 | Claude가 주요 주장을 DexBench 코드로 재확인 | 6절 "확인" 열 |
| v1 → v1.1 | ChatGPT Web (GPT-6.2 High): /goal 목표문·운영 규칙·steer·전환 규칙 설계 | `docs/reviews/2026-12-14-goal-prompts-gpt62.md` |
| v1.1 | Gemini /goal 묶음 검수 반영 | `docs/reviews/2026-12-14-goal-prompts-gemini.md` |
| v1.2 | T3 코드 검수(Claude 검토 에이전트 12건 + Gemini 12건) 반영: 가드 HEAD 기준·이름 바꾸기·심볼릭 링크, 시도마다 새 출력 폴더, 서버 로그 파일, S6를 /goal에서 제외 | `docs/reviews/2026-12-14-t3-code-review.md` |
| v1.3 | 전략별 Gemini 검토(S1–S6, S2 재실행) 반영: 목표문·상한·진입 조건 | `docs/reviews/strategies/` |
| v1.3 | T4–T7 코드 검수(Claude 15건 + Gemini 15건) 반영: 전략 시작 직후 유휴 판정, 이전 전략 끝 커밋에서 시작, 동결·전환 때 평가 미중지, KST, steer 값, HANDOFF 파싱, 재시작, 장부 flush. T8 경로 A = 키트 `ServedPolicy`를 벤치 클라이언트 코덱으로 프로세스 안에서 호출(`policy/inproc.py`) | `docs/reviews/2026-12-14-t4-t7-code-review.md` |
| v1.2 → | Astra(`gpt-6-astra`, codex exec) 실행자 관점 검토 — 11:16 이후 | `docs/reviews/2026-12-14-goal-prompts-gpt62.md` "남은 것" |

---

## 1. 대회 상세

**확인된 것 (Luma, 설명서)**
- Ralphthon Physical with OpenAI @EO BOLD, **2026-12-15(화)**, GS타워 25층, 주최 Team Attention.
- 08:30 체크인 · 09:00 오프닝 · **10:30 제작 시작** · **11:30 랍스터 룰·점심** · **15:30 제출 마감** · 15:45 포스터 데모·심사.
- 트랙 2: "Codex와 GPT-6.2 Astra로 15개 과제 중 하나를 시뮬레이션에서 푼다. 하드웨어 필요 없음." 참가자당 Codex 크레딧 $300.
- 취지: "코딩 에이전트가 구현을 맡고, 사람은 무엇을 만들지 정한다." → 사람의 몫은 **무엇을 만들지(이슈·GOAL·완료 조건)**, 에이전트의 몫은 **구현**. 오늘 준비물도 이 선을 따른다.

**현장 첫 30분에 확인할 것 (RUNBOOK 체크리스트)**
1. GPU·실행 환경(SSH? GPU 종류=RT 코어 필요, A100/H100 불가; 이미지·에셋·평가 행 준비 여부).
2. 랍스터 룰 정확한 내용(시간대 11:30–?, 노트북 조작 금지/가면 규칙, 원격 SSH 허용 여부).
3. 사전 작성 코드 허용 범위(과제 독립 하네스는? l2 전용 코드는?).
4. VLA 사용 허용 여부(우리 계획은 VLA 없이 간다).
5. Astra API 모델 ID·키·한도(Luma "GPT-6.2", ralphthon.org "GPT-6.3", 저장소 `gpt-6-astra`). Codex 크레딧과 Astra API 비용이 같은 지갑인지.
6. 심사 기준과 제출 형식(성공률만인가, 몇 행, 어느 셀, `/physical/submit`).
7. 개발 중 시뮬레이터 내부 상태(물체 위치) 열람 허용 여부.

## 2. DexBench 계약 (코드로 확인한 것)

- 입력: 카메라 최대 4대(640×360 RGB), 관절 62개(rad), 지시문. 출력: `(16, 62)` 절대 rad(하네스는 정확히 16을 쓴다). 정책 30 Hz, 물리 60 Hz(사이 보간), 16스텝 실행 후 재질의.
- 관절 순서: 키트 `rby1_wuji2_joint_names.json`이 유일한 기준. 손 관절은 5개씩 **왼손·오른손이 번갈아** 배치된다(16–20 왼손 굽힘, 21–25 오른손 굽힘, …). 인덱스는 이름에서 계산한다.
- HTTP 클라이언트 `dexbench_arena_cosmos.policy.cosmos3_joint_policy.Cosmos3JointPolicy`: `request_timeout_s=600`, `urlopen` 동기 호출 → 정책이 생각하는 동안 시뮬레이션 시간은 멈춘다. 서버에 reset을 보내지 않는다(에피소드 ID 없음).
- 컨테이너 안 정책(경로 A)은 Arena가 `reset()`을 불러 주므로 에피소드 경계 문제가 없다. 공식 Astra L1은 `eef_arm_ik_controller.py`(Pink IK, 팔만 풀고 나머지 통과)를 쓴다.
- 행 선택: `--slices '{"train_0":[a,b]}'`의 인덱스는 **v1이 고른 행 목록 안의 위치**다(원본 줄 번호 아님). l2 `train`·`ga_s` 셀 모두 Run 이름은 `train_0`, `train_1`이고 둘은 상자 종류(`object_box`)가 다르다. v1에서 Run당 30행, 셀당 60행.
- 공식 Astra(`astra_l1_shapes` 등)는 `rows=20` pilot이라 `--slices`와 함께 쓰면 `ValueError`, 셀은 `train`만, 모델 ID `gpt-6-astra` 고정(배포 필드 아님), `cost_budget_usd`·`cost_ledger_path`만 `--set` 가능.
- 공식 채점기는 그 모델이 돌아야 할 행이 하나라도 빠지면 거부한다. 부분 행 비교는 우리 집계기로, 공식 점수는 셀 전체(v1 60행) + `--checkpoint <git sha>`로만 낸다.
- 공식 `docker run`은 `--network host`. 컨테이너는 `outputs/`를 호스트에서 마운트한다.

## 3. 전략

**목표 순서:** 실제 성공 1건 확보 → 반복 성공 → Astra의 추가 기여 입증. 대회의 진짜 병목은 하네스가 아니라 **IK·양손 파지**다(두 검수 공통 지적).

**과제:** l2(케이지 상자 → 컨베이어, 25 s). 성공 = 상자 중심이 컨베이어 위, 가장 낮은 모서리가 면에 닿고, 20° 이내로 평평, 0.5 s 정지(손 놓기 불필요). 실패 = z 0.45 m 아래로 떨어짐·자유낙하·작업 영역 이탈.

**전략 = 공유 정책 코드 위의 기능 묶음.** 스킬·검증기·Astra는 `policy/` 공용 코드로 쌓고, 전략은 그 기능을 켜고 끄는 설정 + 그 기능을 개발하는 브랜치다. 마지막 비교(기여도 표)는 **동결된 같은 커밋**에서 설정만 바꿔 같은 행으로 잰다.

| ID | 이슈·브랜치 | 내용 | 켜는 기능 | 언제 |
|---|---|---|---|---|
| S0 | `strategy/s0-smoke` | HoldPose + `SlowFirst`(첫 요청만 45 s 지연). 파이프라인·지연·시간 실측 | — | 오늘 구현 |
| S1 | `strategy/s1-skills` | 작업 단위 스킬(접근→양옆 잡기→들기→빼기→몸통 회전→내리기→정지), Astra 없음 | skills | 당일 Codex |
| S2 | `strategy/s2-verifier` | 관측 기반 검증·복구(들어 올렸을 때 상자가 따라오는지 카메라로 확인, 손가락 오차는 보조) | skills+verifier | 당일 Codex |
| S3 | `strategy/s3-astra-recovery` | Astra는 실패 진단·복구 선택·스킬 인자만 결정(불확실·실패 시에만 호출) | skills+verifier+astra | 당일 Codex (주 전략) |
| S4 | `strategy/s4-perception` | 위치 오차가 실패의 주원인일 때만: 손바닥 카메라 서보 → 필요 시 스테레오 | +perception | 실패 유형이 가리킬 때 |
| S5 | `strategy/s5-h1-planb` | h1 독립 정책. l2 환경 자체가 막혔을 때만 | — | 조건부 |
| S6 | `strategy/s6-official-astra-diag` | 공식 `astra_l1_shapes` 진단. pilot 20행 고정(slices·shard 불가)이고 그 행이 우리 holdout이라 **/goal 전략이 아니다**: 최종 평가 때 사람이 holdout 항목으로 시간 상자 안에서만 돌림(비용 상한 `--set cost_budget_usd`) | — | 최종 평가 때 여유 있으면 |
| — | (보류, 이슈만) GR00T | VLA 허용·서빙 GPU·체크포인트 모두 확인돼야 함 | — | 기본 계획에서 제외 |

**튜닝 입력은 전략 번호가 아니라 실패 유형이다.** 정책은 에피소드마다 도달한 단계(접근/파지/들기/빼기/이동/배치)를 자기 로그(`policy_trace.jsonl`)에 남기고, 하네스가 이것을 실패 유형 표로 요약해 Codex에 준다.

**행 계획 (v1 기준, 두 Run 모두에서 뽑아 상자 두 종류를 함께 본다)**

| 단계 | slices | 에피소드 | Codex에 보이나 |
|---|---|---|---|
| smoke | `{"train_0":[10,11],"train_1":[10,11]}` | 2 | 예 |
| dev | `{"train_0":[10,15],"train_1":[10,15]}` | 10 | 예 |
| dev-ext | `{"train_0":[15,20],"train_1":[15,20]}` | 10 | 예 |
| holdout | `{"train_0":[0,10],"train_1":[0,10]}` | 20 | **아니오** (따로 장부) |
| full | 셀 전체(slices 없음) + `--checkpoint` → 공식 채점기 | 60 | 아니오 |

holdout은 공식 Astra pilot 20행과 같은 행을 노린 것이다. 현장에서 S6 또는 `--prepare_only`의 `run_manifest.json` 행 목록으로 일치 여부를 확인한다. 발표 비교 표에는 "RLWRLD 공개 결과"와 "당일 직접 측정"을 구분해 적는다. 같은 행에서 전략 간 성공/실패가 뒤바뀐 사례를 함께 보고한다.

**시간 상자 (GPT-6.2 제안, strategy.toml `time_box_min`)**: 10:30–10:45 관문 · S1 40분 · S2 35분 · S3 70분 · S4/S5 조건부 30분 · 정리 20분. 랍스터 룰(11:30–12:30 무렵)에는 S2→S3가 conductor로 자동으로 이어진다. 현장 실행이 느리면 S1·S2 dev 횟수를 줄여서라도 S3에 smoke 1 + dev 1을 남긴다.

**최종 평가 시간 (v1.1 추가):** 에피소드 2분이면 full 60행 = 120분, holdout 20행 = 40분 → 14:00–15:05 최종 평가 창(65분)에 둘 다 못 들어간다. 그래서 최종 평가는 **holdout 20행이 기본**, full은 `60 × sec_per_episode × 1.2 + holdout 시간`이 남은 시간에 들어갈 때만. 동결 시각은 고정 14:00이 아니라 `min(14:00, 15:05 − final_rows × sec_per_episode × 1.2 − 10분)`으로 G2 실측 뒤 계산한다.

**플랜 B 판단(12:30):** 점수 0인지가 아니라 단계별 도달로 본다. 파지·들기까지 가면 l2 유지. IK 경로 자체가 안 되면 경로 A↔B 전환. h1은 l2 환경이 막혔을 때만.

## 4. 하네스 설계

### 4-1. 정책 경로 (현장 G3에서 결정)

| | A. 컨테이너 안 정책 (추천) | B. 컨테이너 밖 서버 |
|---|---|---|
| 형태 | `--model-entry`의 `policy.type`이 우리 클래스, `PYTHONPATH`로 마운트된 `outputs/ours/`에서 import | 키트 `ServedPolicy`, 호스트 프로세스 |
| IK | 공식 `eef_arm_ik_controller`(Pink) 재사용 | 직접 구현(Pink + 에셋 안 로봇 모델 파일) |
| 에피소드 경계 | Arena가 `reset()` 호출 | 휴리스틱(관측 기반으로 상태를 다시 판단하는 재진입 가능한 상태 기계) |
| 재빌드 | 마운트 경로면 불필요 | 불필요 |
| 확인할 것 | config 모델의 `action_chunk_length=16` 강제와 계획형 정책의 충돌 여부, 마운트 경로 import | 로봇 모델 파일 위치 |

### 4-2. 파일 구조 (오늘 만드는 것만)

```
AGENTS.md                 Karpathy 4원칙 + 프로젝트 규칙(4-4)
CLAUDE.md, GEMINI.md      @AGENTS.md
pyproject.toml, uv.lock
harness/contract.py       관절 이름·인덱스(이름에서 계산), validate_chunk
harness/run.py            RunSpec, build_argv, run_cell, 장부, 정리(kill), 결과 집계
harness/queue.py          절대 마감 시각 기반 순차 실행, 재개
harness/budget.py         지속 비용 장부: 호출 전 예약, 호출 수 상한
harness/astra.py          Responses API 동기 호출 → AstraResult(실패 사유 포함)
harness/frames.py         mp4 → 핵심 프레임 PNG (ffmpeg)
harness/conductor.py      전략 순서대로 /goal 띄우기·상태 감시·steer·전환·마감 kill (대체: codex exec resume 루프)
harness/guard.py          경로 가드(허용 밖 변경 되돌림) + best 태그
prompts/                  /goal 목표문 템플릿·steer·전환 규칙 (오늘 작성 완료)
strategies/s0-smoke/      HoldPose 재노출 + SlowFirst
strategies/<id>/          strategy.toml(flags, max_smoke, max_dev, time_box_min, target 식), GOAL.md(템플릿 사본)
scripts/onsite_check.sh   현장 관문 G1–G5
docs/RUNBOOK.md           당일 시간표·체크리스트·제출 절차
results/dev.jsonl         Codex에 보이는 장부 (커밋)
results/holdout.jsonl     Codex에 안 보이는 장부 (conductor 프롬프트·steer에서 제외)
runs/                     실행 산출물 (gitignore)
```

### 4-3. 공유 인터페이스

```python
# harness/run.py
Tier = Literal["smoke", "dev", "dev-ext", "holdout", "full"]

@dataclass(frozen=True)
class RunSpec:
    strategy: str                     # "s0-smoke", 또는 등록 모델 "model:astra_l1_shapes"
    task: str                         # "l2"
    cell: str                         # "train"
    tier: Tier
    path: Literal["inproc", "server"] # 4-1 경로
    flags: Mapping[str, bool]         # {"skills": True, "verifier": False, "astra": False}
    timeout_s: int

@dataclass
class RunRecord:
    run_key: str          # sha256(정규화된 spec + git sha + 모델 ID + version)
    run_id: str; spec: RunSpec; git_sha: str; started: str; wall_s: float
    status: Literal["ok", "infra_fail", "policy_error", "timeout", "budget_exhausted"]
    attempts: int
    planned: int; completed: int; successes: int    # 행 단위, 미실행 행을 성공률에서 숨기지 않음
    rows: list[dict]      # [{"run": "train_0", "row": 10, "success": bool|None, "stage": str|None}]
    astra_calls: int; astra_usd: float
    out_dir: str; note: str

SLICES: dict[Tier, dict[str, list[int]] | None]   # 3절 표 그대로, full은 None
def build_argv(spec: RunSpec, cfg: HarnessConfig, run_id: str, out_dir: str) -> list[str]
def run_cell(spec: RunSpec, cfg: HarnessConfig) -> RunRecord
def parse_rows(arena_dir: Path) -> list[dict]     # runs → rebuilds → episodes 구조, 현장 fixture로 고정
```

- `build_argv` 규칙: `docker exec -e DEXBENCH_POLICY_API_TOKEN -e OPENAI_API_KEY -e PYTHONPATH=<마운트된 ours> -w <컨테이너 저장소 루트> <c> /isaac-sim/python.sh scripts/evaluation/run_benchmark_cell.py --task .. --cell .. --model <key> [--model-entry <json>] [--slices <json>] --checkpoint <git sha> --output <out_dir(run_id 포함)> -- --viz none`. 등록 모델이면 `--slices` 없음 + `--set cost_budget_usd=..` `--set cost_ledger_path=..`. 토큰·키 값은 argv에 넣지 않고 환경변수 이름만 넘긴다.
- 정리: 실행 경로에 `run_id`를 넣고, 시간 초과·예외 시 `docker exec <c> pkill -f <run_id>` 후 GPU 메모리 반환을 확인한다.
- `infra_fail` 판정 근거: 준비 줄 없음, docker 오류, 검은 프레임(영상 평균 밝기 < 2), 크래시 덤프. 이것만 재시도 1회. `policy_error`(정책 예외로 실행 중단)는 재시도하지 않고 남은 행은 `success=None`(미실행)으로 기록한다.

### 4-4. AGENTS.md 프로젝트 규칙

1. 정책 입력은 카메라·관절·지시문뿐이다. 시뮬레이터 내부 상태·물체 위치·평가 행 파일(`outputs/db_conditions/`)을 정책 코드에서 읽지 않는다. 경로 A에서도 `env` 객체의 장면 상태에 손대지 않는다(리뷰에서 grep으로 확인).
2. DexBench 저장소·환경 설정·제한 시간·물리·렌더 변수를 바꾸지 않는다.
3. `results/holdout.jsonl`과 holdout·full 산출물은 열지 않는다. 튜닝은 smoke/dev/dev-ext 행으로만.
4. 무인 실행 중 구현 문제는 스스로 판단해 진행하고 `runs/<id>/QUESTIONS.md`에 남긴다. **규칙·비용·권한·제출**에 관한 불확실성이 생기면 그 작업을 멈추고 다른 허용된 작업만 한다.
5. 한 브랜치는 한 전략의 기능만 바꾼다. `harness/` 수정은 별도 이슈로.
6. 개선이 확인된 버전은 `best/<strategy>` 태그로 고정하고 그 실행 명령·장부 줄을 함께 남긴다.

### 4-5. 작업 흐름과 검토

- **이슈 1개 = 전략 1개 = 브랜치 1개.** 하네스 태스크는 `harness/t<N>-...` 이슈·브랜치.
- **오늘:** 전략 이슈마다 Gemini 검토 1회 → 반영. 하네스 PR마다 새 Claude 검토 에이전트 1회 + Gemini 1회 → 반영표를 PR 본문에. 승인되면 main에 머지.
- **당일:** 외부 검토 없음(시간). Codex가 시험·실행 결과로 스스로 검증. 정책 동결(14:00) 직후 Gemini에 무결성 점검 1회(특권 정보 사용 여부 grep 결과 + diff).

## 5. 결정이 필요한 것 (사용자)

1. **오늘 범위:** 과제 독립 하네스 + S0만 구현, S1–S6은 이슈·GOAL·완료 조건(=사람이 "무엇을 만들지")까지. l2 전용 코드는 당일 Codex. (두 검수 모두 사전 정책 코드의 규칙 위험을 지적)
2. **GitHub 레포:** 비공개 `choco9966/dexbench-ralphthon`.

---

## Global Constraints

- DexBench 전체 SHA `769724af8cbf24691aa0623af542e6aeb606af68`, 키트는 그 SHA의 git subdirectory 의존성 + `uv.lock`.
- 행동 청크 정확히 `(16, 62)`, 유한값. 프레임 360×640. 30 Hz 정책, 16스텝 실행. l2 제한 25 s.
- Astra 모델 ID는 `ASTRA_MODEL`(기본 `gpt-6-astra`), 키는 `OPENAI_API_KEY` 환경변수에서만. 응답 최대 토큰·타임아웃(120 s) 고정.
- 비용: 지속 장부(`results/astra_ledger.jsonl`) 기준 전체 $50, 실행당 호출 200회. 호출 전 최대 비용 예약, 초과면 호출 거부 → 그 실행은 `budget_exhausted`로 끝내고 새 실행을 시작하지 않는다.
- 시간: 모든 실행은 하나의 절대 마감(기본 14:30 정책 동결, 15:05 최종 평가 종료)을 공유. 새 실행은 예상 종료가 마감 전일 때만 시작.
- 토큰·키는 argv·파일·장부·로그에 쓰지 않는다.
- `uv run pytest`가 Mac에서 GPU 없이 통과. GPU 경로는 현장 관문으로 검증.

## Review Focus

1. **컨테이너 안 프로세스가 남음** (`docker exec`를 끊어도 Isaac Sim 생존 → 다음 실행 OOM) → T3 정리 시험(가짜 docker 스크립트로 `pkill -f run_id` 호출 확인).
2. **slices 인덱스 오해·dev/holdout 겹침** → T3: 3절 표의 집합이 서로 겹치지 않음, holdout 장부 분리, 등록 모델에 slices 미전달.
3. **비용 상한이 사후에만 작동** → T5 예약 시험(예약이 남은 예산을 넘으면 호출 자체를 안 함).
4. **마감 초과** (튜닝 시간 + 최종 평가가 15:30을 넘김) → T4 마감 시험.
5. **Codex가 허용 경로 밖을 수정** (`harness/`, `results/holdout.jsonl`) → T7 경로 가드 시험(밖을 바꾸면 되돌리고 기록).

---

## Tasks

각 태스크: 실패 시험 → 실패 확인 → 구현 → 통과 확인 → 커밋. 이슈 `harness/tN` 하나, 브랜치 하나, PR 하나.

### Task 1: 레포 뼈대와 규칙

**Files:** `pyproject.toml`, `uv.lock`, `.gitignore`, `harness/__init__.py`, `tests/test_smoke.py`, `AGENTS.md`(4-4 추가)
- [ ] 시험 `test_kit_importable`: `from dexbench_policy_server import ServedPolicy`; `from dexbench_policy_server.example import HoldPose`.
- [ ] `uv sync && uv run pytest` 통과. 커밋. `gh repo create choco9966/dexbench-ralphthon --private --source . --push`.

### Task 2: `harness/contract.py`

**Produces:** `JOINT_NAMES: list[str]`; `idx(name: str) -> int`; `group(prefix: str) -> list[int]`(이름 접두로 모음); `LEFT_HAND`, `RIGHT_HAND: list[int]`(각 20개, 키트 JSON 이름 규칙에서 계산); `validate_chunk(chunk: np.ndarray) -> None`(정확히 `(16,62)`, 유한값, 아니면 `ValueError`); `hold(state) -> np.ndarray`.
- [ ] 시험: 62개; `idx("left_arm_0")==0`, `idx("head_0")==14`, `idx("torso_0")==56`; `LEFT_HAND`와 `RIGHT_HAND`가 서로소이고 각 20개이며 둘의 합집합이 16..55; `LEFT_HAND`의 모든 이름이 왼손 규칙에 맞음(규칙은 Step 1에서 JSON을 읽어 확정해 시험에 적는다); `(17,62)`·`(15,62)`·NaN → `ValueError`.
- [ ] 키트 CLI 통합 시험 `test_kit_server_roundtrip`: `python -m dexbench_policy_server --policy strategies.s0_smoke.policy:HoldPose16 --port <free> --token-file <tmp>`를 띄워 준비 줄 대기 → `/health` 200, 토큰 없는 `/info` 401, `/info`의 `action_horizon==16`, `/predict`(카메라 4대 PNG) 응답 `(16,62)`. (mock 시뮬레이터 대신 이것 하나)

### Task 3: `harness/run.py`

**Consumes:** T2. **Produces:** 4-3절 전부, `HarnessConfig(container: str, repo_in_container: str, ours_in_container: str, results_dir: Path, runs_dir: Path, docker_bin: str = "docker")`.
- [ ] 시험 (가짜 `docker_bin` 스크립트가 argv를 파일에 기록하고 준비된 fixture 결과를 out_dir에 복사):
  - `build_argv`: 등록 모델이면 `--slices` 없고 `--set cost_budget_usd=` 있음; config 모델이면 `--model-entry` JSON의 토큰 필드가 `${oc.env:DEXBENCH_POLICY_API_TOKEN,null}`; 모든 경우 `--checkpoint <git sha>`, `-e DEXBENCH_POLICY_API_TOKEN`(값 없이), out_dir에 run_id 포함; argv 어디에도 실제 토큰 값 없음.
  - `SLICES`의 smoke/dev/dev-ext/holdout 행 집합이 서로 겹치지 않음.
  - holdout/full 결과는 `results/holdout.jsonl`에만, 나머지는 `results/dev.jsonl`에만 기록.
  - 같은 `run_key`가 `ok`로 있으면 실행하지 않음. git sha·모델 ID·flags 중 하나만 달라도 다른 키.
  - `timeout_s=1`에 가짜 docker가 멈추면 `status=="timeout"`이고 `pkill -f <run_id>` 호출이 기록됨.
  - fixture에서 성공 1·실패 1·미실행 1 → `planned=3, completed=2, successes=1`.
  - CLI `python -m harness.run --strategy <id> --tier <t> [--task l2]`: `strategies/<id>/strategy.toml`에서 flags·path를 읽어 RunSpec을 만든다. holdout/full tier는 CLI에서 `--i-am-human` 없이는 거부(Codex가 못 돌리게).
  - 실행 뒤 `runs/<run_id>/failures.md`: 행별 `success`, `policy_trace.jsonl`의 마지막 단계(APPROACH/GRASP/LIFT_VERIFY/EXTRACT/TRANSFER/LOWER/SETTLE)를 모아 "가장 먼저 실패한 단계별 건수" 표. trace가 없으면 단계는 UNKNOWN.
  - 실행 직전: `guard.revert_outside` → 허용 경로(`policy/`, `tests/policy/`, `strategies/<id>/`) 변경이 있으면 자동 커밋 `run <run_id>`(Codex는 커밋하지 않음) → 그 sha를 `--checkpoint`와 RunRecord.git_sha로.
  - 컨테이너에 `-e DEXBENCH_TRACE_PATH=<out_dir>/policy_trace.jsonl`; 행별 `stage`·`failure_type`(AGENTS.md 4절 열거형, 없으면 `unknown`)을 RunRecord.rows에 넣는다.
  - `--task h1` 허용(S5), 장부 줄에 `task` 필드.
  - 크래시·infra_fail·시간 초과도 장부에 한 줄(실행 상한 계산용).
  - 실행 중 60초마다 진행 한 줄을 stdout에 찍는다(Codex 셸 도구가 출력 없는 긴 명령을 끊는 경우 대비; 11:16 이후 실제 한도 확인).
- [ ] `parse_rows` fixture는 현장 S0 결과로 교체(RUNBOOK 항목). 오늘은 저장소 코드에서 읽은 구조(`runs → rebuilds → episodes`, `success`, 행 식별 필드)로 만든다.

### Task 4: `harness/queue.py`

**Produces:** `load_queue(path: Path) -> list[RunSpec]`(TOML); `run_queue(specs, cfg, deadline: datetime, sec_per_episode: float, now=datetime.now) -> list[RunRecord]`; CLI `python -m harness.queue queue.toml --deadline 14:30`.
- [ ] 시험: 3항목 순서대로; 예상 종료(`에피소드 수 × sec_per_episode`)가 마감을 넘는 항목은 건너뛰고 `note="skipped: deadline"`; `infra_fail`만 1회 재시도(`attempts==2`); 한 항목 실패해도 다음 진행; 끝나면 `results/SUMMARY.md`에 전략×tier `successes/completed (planned)` 표와 Beta(k+1,n−k+1) 95% 구간(`beta_interval(0,20)` 상한 ≈ 0.161).

### Task 5: `harness/budget.py` + `harness/astra.py`

**Produces:** `Ledger(path: Path, max_usd: float, max_calls_per_run: int)`, `.reserve(run_id: str, est_usd: float) -> str | None`(예약 id, 넘으면 None), `.settle(res_id: str, usd: float) -> None`, `.spent() -> float`(파일 기준, 재시작 후에도 유지); `AstraResult(ok: bool, tool: str|None, args: dict|None, reason: Literal["ok","schema","timeout","budget","refused","http"], usage: dict, latency_s: float)`; `call_astra(system: str, user: str, images: dict[str, np.ndarray], tools: list[dict], *, run_id: str, ledger: Ledger, model: str, timeout_s: float = 120, transport=None) -> AstraResult`(동기).
- [ ] 시험(가짜 transport): 정상 → ok; 스키마 밖 도구 → `reason=="schema"`; 예약 초과 → transport가 호출되지 않고 `reason=="budget"`; 타임아웃 → `"timeout"`; 장부를 새 객체로 다시 열어도 `spent()` 유지; 로그·장부에 키 값 없음.
- [ ] 현장 확인(RUNBOOK G5): 실제 키로 이미지 1장 + 도구 1개 호출 성공, 모델 ID 확정.

### Task 6: `harness/frames.py`

**Produces:** `key_frames(mp4: Path, out_dir: Path, n: int = 4) -> list[Path]`(시작·25%·50%·마지막, ffmpeg).
- [ ] 시험: ffmpeg로 만든 2초 합성 mp4 → PNG 4장, 각 640×360 이하.

### Task 7: `harness/guard.py` + `harness/conductor.py` (/goal 운영)

**Consumes:** T3, T4, T6, `prompts/`. **Produces:**
- `guard.py`: `revert_outside(repo: Path, allowed: tuple[str, ...]) -> list[str]`(허용 밖 변경·새 파일을 되돌리고 경로 목록 반환, `runs/guard.log`에 기록); `maybe_tag_best(repo, strategy, record: RunRecord, ledger_path) -> bool`(유효 dev이고 successes가 그 전략 기존 최고보다 크면 커밋 후 `best/<strategy>` 태그 생성, 기존 태그는 `best/<strategy>@<n>`으로 보존). `harness.run`이 실행 전 `revert_outside`, dev 실행 뒤 `maybe_tag_best`를 부른다.
- `conductor.py`: `render(template: str, values: dict) -> str`(`{{key}}` 치환, 빠진 키면 `KeyError`); `freeze_at(sec_ep: float, final_rows: int) -> datetime`(STRATEGY_TRANSITION 정의); `time_box(strategy, sec_ep) -> timedelta`(P5); `target_for(strategy: str, B: int | None) -> int | None`(`prompts/STRATEGY_TRANSITION.md` 정의: S1 4, S2 `min(10,max(3,B+1,min(8,B+2)))`, S3 `min(10,max(4,B+1,min(9,B+2)))`, S4 `min(10,B+2)`, S5 3; B가 None이면 0으로 계산); `GoalStore(db: Path).status(thread_id) -> str | None`(읽기 전용 sqlite, `thread_goals`); `decide(ctx: Ctx) -> Action`(`prompts/STRATEGY_TRANSITION.md` P0–P7을 그대로, 순수 함수); `Driver` 인터페이스 두 구현 — `TmuxGoalDriver`(tmux 세션에 `codex -m $ASTRA_CODEX_MODEL` 실행 → `/goal <한 줄>` + Enter 전송, steer는 `codex queue --thread <id> --message`), `ExecResumeDriver`(대체: `codex exec` 첫 회 + `codex exec resume --last` 반복); CLI `python -m harness.conductor --plan conductor.toml`(전략 순서, 마감).
- 전송 문자열: GOAL 템플릿 → `render` → 줄바꿈을 공백으로 합친 한 줄. 같은 steer는 `(strategy, event, run_id)` 키로 1회만(`runs/conductor_state.json`).
- 전환 전: `pkill -f <run_id>`로 평가 프로세스 정리 확인, HANDOFF.md 없으면 장부·태그로 최소 HANDOFF.md 생성.
- [ ] 시험(가짜 codex·tmux·sqlite):
  - `render`: 모든 키 치환, 빠진 키 `KeyError`; 결과에 `{{` 없음; `prompts/goals/*.md` 렌더 결과가 1,200자 이하이고 금지 표현(`GOAL_WRITING_RULES.md` 9항) 없음.
  - `target_for`: S1 → 4; B=4 → S2 6, S3 6; B=8 → S2 9, S3 9; B=None → S2 3, S3 4; B=9 → S4 10. B=10이면 `decide`가 S2–S4를 SKIPPED.
  - `decide` 표 시험: now≥hard_stop → STOP_ALL; now≥freeze_at → FREEZE; status=complete → NEXT; usage_limited → HALT(`runs/ALERT` 기록); dev 상한 도달 → HANDOFF(EXHAUSTED); 두 실행 연속 최다 실패 같고 성공 그대로 → REPEATED_FAILURE 1회만(두 번째 폴링에선 안 보냄); planned=10/completed=9는 목표 달성으로 안 침; S4 진입은 위치 오차 실패 ≥3일 때만.
  - `revert_outside`: 가짜 Codex가 `harness/run.py`·`results/dev.jsonl`·`prompts/x.md`를 고치면 되돌려지고, `policy/a.py`·`strategies/<id>/EXPERIMENTS.md`는 남음.
  - `maybe_tag_best`: 5→6이면 태그, 6→6·6→5면 그대로, planned=10/completed=8이면 그대로.
  - 프롬프트·steer 어디에도 `results/holdout.jsonl` 내용이 없음.
- [ ] Step (11:16 이후, Mac 실제 Codex): `codex exec -m gpt-6-astra "/goal hello.txt에 hi를 쓰고 끝내라"`가 `thread_goals`에 행을 만드는지, `codex queue`가 실행 중 세션에 들어가는지, 10분짜리 `sleep` 명령을 셸 도구가 끝까지 기다리는지 확인 → 되는 쪽으로 Driver 기본값 고정, 결과를 이 절에 적는다.

### Task 8: S0 + 현장 관문 스크립트

**Files:** `strategies/s0_smoke/policy.py`(`HoldPose16`, `SlowFirst(delay_s)` — 첫 `predict`만 지연), `strategies/s0_smoke/strategy.toml`, `queue.toml`(S0 smoke만), `scripts/onsite_check.sh`.
- [ ] 시험: `SlowFirst(delay_s=2)` 첫 호출 ≥2 s, 두 번째 < 0.2 s.
- [ ] `onsite_check.sh` 관문(각 PASS/FAIL 출력, 결과를 `runs/onsite/report.json`에):
  - G1 `nvidia-smi` + GPU 이름에 RTX/L40 포함, 컨테이너 실행 중, 에셋·`outputs/db_conditions/` 존재.
  - G2 경로 B: S0 smoke(2행) docker 실행 → 영상 밝기 정상, `parse_rows` 통과, **에피소드당 벽시계 초**를 `sec_per_episode`로 저장.
  - G3 경로 A: 마운트된 `ours/probe.py`(HoldPose 정책을 상속만 한 클래스)를 `--model-entry`로 1행 실행 → import·실행 가능 여부.
  - G4 `SlowFirst(45)` 1행 → 끊기지 않음.
  - G5 Astra 최소 호출(T5).

### Task 9: 전략 이슈·브랜치 S1–S6 (+ GR00T 보류 이슈)

각 전략: GitHub 이슈 본문 = 가설, 켜는 기능, 완료 조건, 사용하는 행 tier, 금지 사항(4-4) → Gemini 검토 1회 → 반영 → 브랜치 `strategy/<id>`에 `strategies/<id>/GOAL.md`(`prompts/goals/<id>.md` 사본)와 `strategy.toml`(flags, `max_smoke`, `max_dev`, `time_box_min`, 진입 조건)만 커밋 → 초안 PR.
완료 조건과 상한은 `prompts/goals/`·`prompts/STRATEGY_TRANSITION.md`가 기준(예: S3 smoke≤3·dev≤3, 에피소드당 Astra≤2회, target=`min(10,max(B+1,min(9,B+2)))`).

### Task 11: Astra 실행자 검토 (11:16 이후)

- [ ] `codex exec -m gpt-6-astra -s read-only -C <repo>`로 `AGENTS.md`, `prompts/` 전체, 계획 3·4절을 읽게 하고 "네가 이 /goal을 받아 무인으로 돈다면 헷갈리거나 멈출 지점 5개, 고칠 문장(원문→수정문), 빠진 정보"를 묻는다. 답을 `docs/reviews/2026-12-14-goal-prompts-astra.md`에 저장, 반영표 작성 → `prompts/` 수정 → T7 렌더 시험 재통과.

### Task 10: `docs/RUNBOOK.md`

시간표(08:30–15:30, 정책 동결 14:00–14:30, 최종 평가 14:30–15:05, 제출 15:05–15:30), 1절 확인 목록, 관문 실행 순서, 경로 A/B 결정 기준, 12:30 판단 기준(3절), 최종 평가 명령(holdout 20행 기본 → 실측 `sec_per_episode`로 들어갈 때만 full + 공식 채점기), 동결 시각 계산식(3절), best 태그로 제출하는 절차, 포스터 표 만드는 명령.

---

## 6. 검수 반영표

G=Gemini 항목 번호, C=ChatGPT 항목 번호. 확인 = Claude가 DexBench 코드로 재확인한 결과.

| 지적 | 결정 | 확인 | 반영 위치 |
|---|---|---|---|
| 공식 채점기는 행이 빠지면 거부 (G1, C1, C9) | 수용: 부분 행은 자체 집계, 공식 점수는 full만 | `score_benchmark_cells.py:379` 누락 행 거부 | 2절, 3절 행 표, T3 |
| 공식 Astra는 pilot 20행, slices 불가, 셀 train만 (G2, C6) | 수용 | `model_run.py` `_selection`, `models.py:_astra` | 2절, S6, T3 |
| 공식 Astra 모델 ID 고정 (G3) | 수용: S6은 선택, 우리 정책은 `ASTRA_MODEL` | `models.py:236` | 2절, Global |
| Docker 네트워크·환경변수·작업 경로 (G4, C3) | 부분 수용: 공식 `docker run`이 `--network host`라 연결은 가능, `-e`·`-w` 추가와 G2 관문으로 확인 | `docker/README.md:62` | 4-3, T8 G2 |
| `ga_s`는 Run 이름이 아님 (G5) | 수용 | `db_l2_eval_ga_s.yaml` runs = train_0/1 | 2절 |
| 원인 재정의: 지연이 아니라 스킬·판정 부재 (G6, C34) | 수용: 실패 유형 표로 진단부터 | `urlopen` 동기 | 3절 |
| 손 관절 교차 배치·이름 기준 (G7, C12) | 수용 | CONNECT 표 16–55 | 2절, T2 |
| SlowHold(45) 매 호출이면 35분 (G9, C17) | 수용: 첫 호출만 | — | T8 |
| 벽시계 예산 없음 (G10, C16, C45, C65) | 수용: G2에서 실측, 절대 마감 대기열 | — | Global, T4 |
| 컨테이너 안 프로세스 잔존 (G11, C21) | 수용 | — | 4-3, T3, Review Focus 1 |
| S1 공식 Astra 비용 (G12, C18) | 수용: 필수 큐에서 제외, `--set cost_budget_usd` | `DEPLOYMENT_FIELDS` | S6, T3 |
| 에피소드 경계 휴리스틱 한계 (G13, C19, C57) | 수용: 경로 A면 불필요, B면 재진입 가능 상태 기계 | `remote_joint_policy.py` reset 미전달 | 4-1 |
| 영상 경로만 넘기면 Codex가 못 봄 (G14, C64) | 수용: 핵심 프레임 PNG `-i` | `codex exec -i` | T6, T7 |
| 전략별 브랜치·worktree 과설계 (G15, C28) | 부분 수용: worktree 제거, 공유 `policy/` + flags. **이슈=전략=브랜치는 사용자 요구라 유지** | — | 3절, 4-5 |
| autotune 별도 루프 불필요 (G16, C31) | v1.1: Codex /goal 목표 모드가 루프를 돌고, conductor는 감시·steer·전환만. 대체로 `codex exec resume` 루프 유지 | — | T7 |
| mock_sim·queue·report·choose_async 과설계 (G17, C27, C30) | mock_sim·choose_async 삭제, 실제 키트 서버 통합 시험으로 대체. 대기열은 사용자 요구(순차 다전략)라 유지하되 요약 표를 합침 | — | T2, T4 |
| 내장 IK 재사용 (G18, C35) | 수용: 경로 A 추천, 현장 G3로 확정 | `eef_arm_ik_controller.py` Pink IK | 4-1 |
| 스테레오 S5 (G19, C38) | 수용(후순위, 실패 유형이 가리킬 때만). 단 "내부 파라미터 없음"은 사실 아님: `camera_catalog.py`에 있음 | `camera_catalog.py` | S4 |
| train_0/train_1 상자 종류 다름 (G20, C5) | 수용: 두 Run 모두에서 행 범위로 분리 | yaml `object_box` | 3절 행 표 |
| 12:30 h1 전환 기준 (G21, C41) | 수용: 단계별 도달로 판단 | — | 3절 |
| 사전 코드 규칙 위험 (G22, C48) | 수용: 오늘은 과제 독립 하네스만, l2 코드는 당일 | — | 5절 |
| 제출용 `--submission`·`--checkpoint-sha256` (G23, C2) | 부분 수용: `--checkpoint`는 항상, `--submission`은 대회 제출이 리더보드 제출일 때만(현장 확인) | `run_benchmark_cell.py` | T3, RUNBOOK |
| `--checkpoint` 없으면 채점 거부 (C10) | 수용 | 채점기 체크포인트 검사 | T3 |
| S2 스크립트에 시간 과다 (G24) | 수용: 스킬은 공유, Astra 단계로 빨리 | — | 3절 |
| worktree면 run_cell이 옛 코드 실행 (G25) | 해소: worktree 제거 | — | T7 |
| attempts·통계 채널 누락 (G26, C61, C62, C63) | 수용: RunRecord에 attempts·planned/completed, run_key 해시 | — | 4-3 |
| 공식 Astra 20행 = 각 Run 10행 (C7) | 수용, 현장 확인 | `protocol.py:cell_rows` PILOT_VERSION | 3절 |
| slices는 버전 행 목록의 위치 (C8) | 수용 | `model_run.py` `rows[name][start:end]` | 2절 |
| 60 Hz 물리/30 Hz 정책 (C11) | 수용 | — | 2절 |
| 키트 load/info 계약 시험 (C4, C13) | 수용: 실제 CLI 통합 시험 | — | T2 |
| GPU RT 코어·에셋 실패 대비 (C14, C15) | 수용: 1절 확인 목록, G1 | — | 1절, T8 |
| 비용 예약·지속 장부 (C23, C24) | 수용 | — | T5 |
| 디스크·영상량 (C25) | 부분 수용: dev는 영상 유지(진단 필요), 크기 G2에서 측정 | — | RUNBOOK |
| 구현 우선순위가 위험과 반대 (C26) | 수용: 하네스 축소, 당일 첫 1시간에 실제 조작 우선 | — | 3절, RUNBOOK |
| 검토 절차 과다 (C29) | 부분 수용: 이슈·PR 검토는 오늘만(사용자 요구), 당일은 동결 시 1회 | — | 4-5 |
| 성공 조건 단순화 (C33) | 수용: 정지 유지까지 스킬에 포함 | `db_l2.txt` | 3절 |
| S3가 공식 L1과 무엇이 다른가 (C36) | 수용: Astra는 작업 단위 스킬의 진단·복구·인자 선택 | — | S3 |
| 손가락 오차는 파지 충분조건 아님 (C37) | 수용: 들어 올려 카메라로 확인 | — | S2 |
| 실패 유형 기반 튜닝 (C39) | 수용 | — | 3절, T7 |
| S7 GR00T 삭제 (C42) | 수용(보류 이슈만) | — | 3절 |
| Astra 순수 기여 분리 (C43) | 수용: 동결 커밋에서 flags만 바꿔 비교 | — | 3절 |
| holdout이 Codex에 노출 (C44) | 수용: 장부 분리 + 프롬프트 제외 시험 | — | T3, T7 |
| 표본이 작음 (C46) | 수용: 행별 뒤바뀜 사례 보고 | — | 3절 |
| 랍스터 룰 해석 미확인 (C47) | 수용: 1절 확인 목록 | — | 1절 |
| 특권 정보 금지가 문장뿐 (C49, C50) | 부분 수용: 규칙 + 동결 시 grep 점검. 파일 권한 분리까지는 안 함 | — | 4-4, 4-5 |
| Codex 크레딧과 API 비용 (C51, C52) | 수용: 1절, G5 | — | 1절, T5 |
| 무인 실행 지침이 멈출 상황까지 무시 (C54) | 수용 | — | 4-4 규칙 4 |
| 전체 SHA·uv.lock (C55) | 수용 | — | Global, T1 |
| best 버전 보존 (C67) | 수용 | — | 4-4 규칙 6, T7 |
| 관절 한계·속도 검사 (C56) | 기각(오늘): 한계값이 정책 계약에 없음. 당일 Codex가 공식 IK의 클램프를 쓰면 해소 | — | — |

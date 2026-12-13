# Gemini 검수 — 계획 v0 (2026-12-14)

도구: Antigravity CLI(agy 1.5.30) `--mode plan --effort high`. 계획 v0 전문 + DexBench 769724a 원문 발췌를 프롬프트로 주고 도구 없이 검수. 원문 그대로.

### 1. 사실 오류 (DexBench 계약 · CLI · 채점 · 규칙)

1. [심각도: 높음] `score_benchmark_cells.py score`는 전체 셀(`v1` 60행)만 허용하고 누락 행을 거부하는데, `score` 모드가 `train_0 [0, 20)` 부분 slice만 실행한 뒤 공식 채점기를 호출하게 설계돼 실패함 (3절, 4-3절, Task 6) → 공식 채점용 `score` 모드는 `--slices` 없이 `v1` 전체 셀(60행)을 실행하고, 부분 slice 비교는 `arena_experiment_result.json` 집계로 분리한다.
2. [심각도: 높음] 공식 `astra_l1_shapes`(S1)는 `models.py`에 `rows=20`(pilot)이 고정돼 있어 `model_run.py:_selection`에서 `--slices`를 함께 넘기면 즉시 `ValueError`가 나고, `cells`도 `("train",)`뿐이라 `ga_s` 실행이 불가능함 (3절, Task 6, Task 10) → S1은 `--slices` 없이 기본 pilot 20행만 `train`에서 실행하고, S2–S5와 동일 행 비교가 필요하면 S1의 `run_manifest.json`에 기록된 실제 행 집합에 맞춘다.
3. [심각도: 높음] `astra_l1_shapes`는 `"model": "gpt-6-astra"`가 하드코딩돼 있고 `model` 필드는 `DEPLOYMENT_FIELDS` 밖이라 `--set`으로 현장 모델 ID(`gpt-6.2/6.3-astra`)로 바꿀 수 없음 (1절, 3절, Task 6, Task 10) → 현장 API 모델 ID가 `gpt-6-astra`와 다르면 `VlmGoalPolicy`에 새 모델 ID를 넣은 `--model-entry`로 S1을 대체 실행하는 경로를 Task 6에 추가한다.
4. [심각도: 높음] 정책 서버를 컨테이너 밖에서 띄우고 컨테이너 안 `run_benchmark_cell.py`가 `127.0.0.1:<port>`로 접속하면 기본 Docker bridge 네트워크에서는 연결이 거부되며, `docker exec`에 `-e DEXBENCH_POLICY_API_TOKEN`·`-e OPENAI_API_KEY`·`-w` 및 호스트↔컨테이너 경로 매핑도 누락됨 (`--network=host` 여부는 확인 불가) (4-1절, Task 6) → `CONNECT_YOUR_POLICY.md` 3절처럼 정책 서버를 컨테이너 내부에서 띄우거나 `--network=host`를 현장 확인하고, `build_sim_command`에 `-e` 환경변수·`-w` 작업 경로·출력 경로 매핑을 추가한다.
5. [심각도: 높음] `ga_s [0, 20)`의 `"ga_s"`는 셀 이름이지 Run 이름이 아니므로 `--slices '{"ga_s": [0, 20]}'`는 `_selection`에서 즉시 `ValueError`로 실패함 (실제 `ga_s` Run 키는 발췌로 확인 불가) (3절, Task 6) → `SCORE_SLICES` 하드코딩을 없애고 현장 점검 스크립트가 `db_l2_eval_ga_s.yaml`의 실제 `runs:` 키와 `v1` 행 수를 읽어 설정을 생성하게 바꾼다.
6. [심각도: 높음] `astra_l1_shapes`가 `l2`에서 진 이유로 "느림"을 꼽으며 `SlowHold(45)`로 HTTP 지연을 검증하려 하지만, 시뮬레이터는 `urlopen` 중 멈추므로 HTTP 응답 지연은 25 s 시뮬레이션 제한시간 초과 원인이 아님 (3절, Review Focus 1) → 실패 원인을 "잦은 재계획으로 인한 시뮬레이션 25 s 소진 + 3 kg 양손 대형 상자 클램핑 스킬 부재 + 파지 판정 부재"로 재정의한다.
7. [심각도: 중간] 2절은 관절 `16–55`를 "양손(20+20)"으로 적고 Task 2는 10개씩 교차 블록으로 적어 문서 내부가 모순되며, 실제 `rby1_wuji2_joint_names.json` 순서는 발췌로 확인 불가한데 매직 인덱스를 하드코딩함; 게다가 계약상 `info()["joint_names"]`로 정책이 원하는 순서를 선언하면 클라이언트가 이름으로 매핑해 줌 (2절, Task 2) → 매직 슬라이스 대신 `JOINT_NAMES` 문자열 파싱으로 인덱스를 구하거나, 정책이 다루기 편한 순서(팔·몸통·머리·왼손20·오른손20)를 `info()`에 직접 선언한다.
8. [심각도: 낮음] `score_benchmark_cells.py`는 발췌상 시뮬레이터 없이 `scipy`만으로 실행 가능한데 컨테이너 내부 실행으로 고정함 (4-3절) → 호스트 Python/uv 환경에서도 바로 채점할 수 있게 분리해 GPU·컨테이너 의존을 줄인다.

---

### 2. 빠진 위험 (당일 5시간 안에 터질 문제)

9. [심각도: 높음] `onsite_check.sh`의 `SlowHold(45)`가 매 `predict()`마다 45초를 쉬면 `l2`(25 s × 30 Hz ÷ 16스텝 = 47회 요청) 1에피소드에만 35분(2,115초)이 걸려 첫 30분 현장 점검이 통째로 마비됨 (Review Focus 1, Task 10) → `SlowHold(45)`는 첫 번째 `predict()` 호출 1회만 45초 지연하고 나머지 호출은 즉시 반환하도록 수정한다.
10. [심각도: 높음] 5시간 벽시계 예산 계산이 없음: 매 `run_benchmark_cell.py` 호출마다 Isaac Sim 콜드 스타트 + 기본 ON인 4카메라 mp4/HDF5 기록 + Astra API 지연이 쌓여 `autotune` 18회 반복과 기여도 표 200에피소드(5전략×40행)는 5시간 안에 물리적으로 불가능함 (3절, 4-4절, Task 6) → dev 실행에는 `--no_record_camera_video --no_record_dataset`을 기본 적용하고 dev 행을 4–6행으로 줄이며, S1은 2행 진단만 돌리고 기여도 표는 핵심 2–3개 조건으로 축소한다.
11. [심각도: 높음] 호스트에서 `docker exec`를 타임아웃으로 종료해도 컨테이너 안 `/isaac-sim/python.sh` 자식 프로세스가 살아남아 GPU VRAM을 점유(다음 실행 OOM)하는 문제가 처리되지 않음 (Review Focus 3, Task 6) → 실행 시 컨테이너 내부 PID를 기록해 타임아웃·예외 종료 시 `docker exec <c> kill -TERM/-KILL`로 확실히 정리한다.
12. [심각도: 높음] `S1`(`astra_l1_shapes`)은 `harness/astra.py`를 거치지 않고 `max_model_calls: 170` × 20행 = 최대 3,400회 호출을 직접 날리는데, `build_sim_command`가 `--set cost_budget_usd=...`를 넘기지 않아 비용·시간 폭주 위험이 큼 (Astra 토큰 단가도 발췌로 확인 불가) (Global Constraints, Task 6, Task 10) → 등록 `VlmGoalPolicy` 실행 시 `--set cost_budget_usd`·`--set cost_ledger_path` 전달을 강제하고, 단가 미확정 전에는 달러 대신 호출 횟수 상한을 1차 차단선으로 둔다.
13. [심각도: 높음] `EpisodeTracker`의 `max|state - last_chunk[15]| > 0.35` 판정은 3 kg 상자 접촉·PD 추종 오차로 에피소드 도중 오탐 리셋이 나고, 시작 자세 근처에서 상자 낙하로 조기 실패하면 다음 에피소드 시작을 못 잡는 미탐이 발생함 (Review Focus 2, Task 3) → 직전 `state` 대비 급격한 불연속 + 초기 자세(`start_state`) 근접 복귀 + 양손 열림 복귀를 함께 보는 조건으로 보강하고 현장 S0/S2 실측 궤적으로 임계값을 조정한다.
14. [심각도: 높음] `autotune.py`가 텍스트 프롬프트에 `.mp4` 실패 영상 경로만 넘기는데 Codex CLI가 mp4를 직접 볼 수 있는지 확인 불가하며, `-s danger-full-access`가 무인 실행 중 `harness/`나 `DEV_SLICES`까지 고칠 위험이 큼 (4-4절, Task 9) → 실패 에피소드의 핵심 프레임(시작·접근·파지·실패 시점) PNG 추출 + 수치 요약을 프롬프트에 넣고, 반복마다 `git diff --name-only`로 `strategies/<id>/` 외 수정 시 자동 롤백한다.

---

### 3. 과설계 (Karpathy 단순함 원칙 기준)

15. [심각도: 중간] 8개 전략(S0–S7) × 개별 GitHub 이슈 × 개별 브랜치 × `git worktree` × 이슈별 Gemini 검토 × PR별 Claude+Gemini 이중 검토는 1일 준비·5시간 해커톤에 비해 과도한 절차이며, 공유 스킬(IK·파지) 수정 시 브랜치 간 머지·리베이스 비용만 키움 (3절, 4-6절, Task 11) → 단일 브랜치 + 옵션으로 기능을 켜고 끄는 모듈형 정책 1개로 통합하고, 대회 전·당일 이슈/PR 이중 검토와 `git worktree`를 폐기한다.
16. [심각도: 중간] `autotune.py`(Task 9)가 매 반복마다 새 `codex exec` 프로세스를 띄우면 이전 실패 원인과 시도 맥락이 매번 초기화되고, 이미 Codex 자신이 할 수 있는 반복 수정·실행 루프를 별도 오케스트레이터로 중복 구현함 (4-4절, Task 9) → `autotune.py`를 없애고 tmux 안에서 단일 장기 Codex 세션에 `GOAL.md`와 단일 평가 CLI(`python -m harness.run ...`)를 쥐여줘 연속 문맥으로 튜닝하게 바꾼다.
17. [심각도: 중간] `queue.py`(Task 7), `report.py`(Task 8), `AstraClient.choose_async`(Task 5), 독립 모듈 `mock_sim.py`(Task 4)가 하루 준비 기간 대비 과설계임 (`score_benchmark_cells.py`가 이미 Beta 구간을 계산하고, `ServedPolicy`는 단일 스레드 동기 실행이라 `choose_async`가 불필요하며, `mock_sim`은 무작위 PNG와 추정 JSON 스키마만 흉내 냄) (4-2절, Task 4, 5, 7, 8) → `queue.py`·`report.py`·`choose_async`를 제거해 20줄 셸/요약 스크립트로 대체하고, `mock_sim.py`는 `GET /health`·`GET /info`·`POST /predict`·401만 검증하는 30줄 pytest 픽스처로 줄인다.

---

### 4. 전략 (과제 선택 · 우선순위 · 행 분리 · 기여도 표)

18. [심각도: 높음] S2–S5가 DexBench 내장 `VlmGoalPolicy`(`eef`+`shapes`: 이미 팔 IK·5종 그립·몸통/목 제어·Responses API 보유)를 활용하지 않고 HTTP `ServedPolicy`로 URDF 로딩과 양팔 IK·파지를 5시간 안에 바닥부터 구현하려 하며, `pyproject.toml`에 IK 라이브러리조차 없음 (Tech Stack, 3절) → `CONNECT_YOUR_POLICY.md`가 허용하는 커스텀 `policy.type`으로 컨테이너 내 `VlmGoalPolicy` 또는 DexBench 기존 IK를 확장·재사용할 수 있는지 최우선 확인하고, 외부 `ServedPolicy`를 쓸 때도 경량 IK 라이브러리와 URDF 확보 계획을 미리 확정한다.
19. [심각도: 높음] S5(`perceive_box` ZED Mini 스테레오 SGBM 깊이 추정)는 카메라 내부/외부 파라미터와 베이스라인이 계약상 제공되지 않고(스테레오 rectification 여부도 확인 불가) Tech Stack에 OpenCV도 없어 5시간 안에 동작시키기 거의 불가능함 (Tech Stack, 3절) → S5 스테레오 SGBM을 과감히 삭제하고, `camera_ego_left` + 양손목 카메라 기반의 Astra 폐루프 시각 서보잉(상대 좌/우/상/하 미세 조정)으로 대체한다.
20. [심각도: 높음] `db_l2_eval_train.yaml`에서 `train_0`과 `train_1`은 서로 다른 `object_box`(`db_l2.txt`상 크기 0.41×0.31×0.28 m vs 0.48×0.38×0.34 m)인데, `train_1`으로만 튜닝하고 `train_0`으로만 채점하면 7 cm 폭 차이 때문에 양손 클램핑이 `train_0`에서 무너질 위험이 큼 (3절, Task 6) → dev와 holdout 모두 `train_0`·`train_1` 양쪽에서 겹치지 않게 행을 뽑아(예: 각 Run에서 2–3행씩 dev, 나머지 holdout; `v1` Run당 정확한 행 수는 확인 불가) 두 상자 크기를 모두 검증한다.
21. [심각도: 중간] 12:30까지 `l2` 0건이면 `h1`으로 전환한다는 기준은 10:30 시작 후 30분 점검 + 11:30–12:30 무인 랍스터 룰(총 90분) 만에 실패 판정을 내려 역시 IK·정밀 파지가 필요한 `h1`으로 리셋하는 셈이라 남은 3시간을 매몰시킴 (1절, 3절) → 12:30 분기점은 과제 변경이 아니라 접근 방식 전환(예: 자체 `ServedPolicy` IK 난항 시 `VlmGoalPolicy` 기반 양손 스킬/프롬프트 수정으로 전환)으로 두고, `h1` 전환은 `l2` 에셋·환경 자체 장애 시에만 발동한다.

---

### 5. 규칙 위험 (사전 코드 · 특권 정보 · 공식 점수)

22. [심각도: 중간] `harness/joints.py`·`harness/episode.py`·`harness/astra.py`는 평가 인프라가 아니라 정책 런타임 코드이므로, 현장에서 "사전 정책 코드 작성 금지" 규칙이 나오면 하네스 전체가 규정 위반 소지에 걸림 (1절, 4-2절, 5절) → 순수 평가·로그 실행기(`eval_harness/`)와 정책 라이브러리(`policy_lib/`)를 완전히 분리하고, 사전 정책 코드 금지 시 `policy_lib/`는 당일 Codex로 처음부터 생성할 수 있게 준비한다.
23. [심각도: 중간] `run_benchmark_cell.py`가 요구하는 공식 제출용 `--submission`과 config-model 제출 필수 인자 `--checkpoint-sha256`가 계획과 `build_sim_command`에서 완전히 누락됨 (2절, 4-3절, Task 6) → `RunSpec`에 `submission: bool` 플래그를 두고 최종 제출 시 `--submission --checkpoint <label> --checkpoint-sha256 <digest>`로 전체 `v1` 셀을 실행하게 강제한다.
24. [심각도: 낮음] 트랙 2 취지("Codex와 GPT Astra로 풀기", 심사 기준: 위임 정도와 검증 방식)에 비해 S2(Astra 없는 하드코딩 스크립트)에 앞시간을 쏟으면 Astra 기여가 약해지거나 심사 취지와 어긋날 수 있음 (1절, 3절) → S2는 로봇이 상자 앞까지 도달·파지되는지 보는 최소 프리미티브(1–2행 확인)로만 끝내고, 시간의 대부분을 Astra가 도구 선택·실패 복구·검증을 수행하는 폐루프 정책과 반복 개선 로그 확보에 쓴다.

---

### 6. 태스크 품질 (테스트 유효성 · 인터페이스 모순 · 미확정 값)

25. [심각도: 높음] `RunSpec`/`HarnessConfig`에 `worktree_dir`이나 정책 경로 인자가 없어 `autotune.py`가 `../wt/<id>`에서 수정한 `policy.py`를 `run_cell`이 실제로 서빙하지 않고 메인 레포의 구버전을 실행하는 치명적 인터페이스 결함이 있음 (4-3절, 4-4절, Task 6, Task 9) → worktree를 제거해 단일 작업 트리에서 실행하거나, 유지 시 `RunSpec`에 `policy_root: Path`를 추가하고 Task 9 테스트가 수정된 정책 반환값 변경을 직접 검증하게 고친다.
26. [심각도: 중간] 태스크 간 인터페이스와 테스트 공백이 다수 존재함: `RunRecord`에 `attempts` 필드가 없는데 Task 7이 `attempts=2`를 검사하고, 서브프로세스 서버의 `astra_calls`/`astra_usd`를 `run.py`가 회수하는 채널이 없으며, 4-3절의 "검은 화면 → `infra_fail`" 판정과 Task 4의 `GET /info` 계약 검증이 테스트에서 빠져 있고, `arena_experiment_result.json` 실제 스키마(발췌로 확인 불가)와 `codex exec` CLI 플래그(확인 불가)도 미확정임 (4-3절, Task 4, 5, 6, 7) → `RunRecord`에 `attempts`와 서버 통계 파일(`astra_log.jsonl`) 파싱 계약을 명시하고, "검은 화면" 검사는 정책 서버 내 프레임 분산 로그로 단순화하며, `parse_dev_result` 구현·고정 픽스처는 현장 S0 결과 파일 확보 후로 미룬다.

---

### 가장 먼저 고칠 3가지

1. **현장 실행 즉시 터지는 계약·Docker 버그 제거 (항목 1, 2, 4, 5, 9):** `127.0.0.1` Docker 네트워크 격리 및 `-e` 토큰/경로 매핑 해결, `SlowHold(45)`를 첫 호출 1회만 지연하도록 수정, `score` 모드의 전체 `v1` 셀 vs 부분 dev 분리 및 `astra_l1_shapes`의 `--slices` 충돌·모델 ID 변경 대응을 먼저 고친다.
2. **5시간 현실에 맞춘 전략 재편 및 과설계 축소 (항목 10, 15, 16, 18, 19, 20):** 8개 브랜치·`git worktree`·이중 PR 검토·`autotune.py`·`queue.py`·`report.py`·S5 스테레오 SGBM을 덜어내고, DexBench 내장 `VlmGoalPolicy`/IK 재사용 가능성을 확인한 뒤 `train_0`+`train_1` 혼합 소규모 dev(4–6행, `--no_record_camera_video`)로 실제 반복 횟수를 확보한다.
3. **무인 실행(랍스터 룰) 안전장치와 사전 코드 규정 분리 (항목 11, 12, 22, 25):** 평가 실행기(`eval_harness/`)와 정책 런타임 코드(`joints`/`episode`/`astra`)를 분리해 사전 코드 금지 규칙에 대비하고, 타임아웃 시 컨테이너 내부 Isaac Sim PID 강제 종료 + API 호출 횟수 하드 상한(`--set cost_budget_usd` 포함)을 반드시 넣는다.


# 무인 실행 준비 점검 (2026-12-14)

질문은 두 가지였다. 전략 이슈별 구현이 현장에서 바로 돌릴 수 있는 상태인가? 사람이 손대지 않아도 `/goal`로 전략이 이어지도록 목표문이 준비되었는가?

확인 방법은 세 가지다.
- 실제 Codex(gpt-6-astra)와 가짜 벤치로 conductor 리허설
- 실행자 입장 검토(Gemini, Astra)
- 머지 전 Opus 검수

가짜 벤치(`fakebench/bench.py`, 커밋하지 않음)는 실제로 정책을 불러 에피소드마다 `predict`를 돌리고 출력 모양을 검사한다. 성공 여부와 벤치 단계는 코드 해시로 정해진다.

## 요약 (저녁 확인용)

- **무인 이어 달리기:** 리허설 3차에서 확인했다. 사람 손 없이 S1 → HANDOFF → S2 → HANDOFF까지 15분 만에 이어졌다. 상한·목표에 따른 인계 지시가 나왔고, 기준 정책 상속과 태그도 맞았다.
- **목표문·규칙:** Astra(실행자)·Gemini 검토와 Opus 검수 두 번을 거쳤다. 확인된 지적은 모두 고쳤다. 남은 BLOCKING은 없다.
- **현장에서만 확인할 것:** 아래 "남은 위험" 절. 첫 30분에 사람이 본다.
- `uv run pytest`: 183 passed.

## 리허설 1차 (12:43, 전 전략, exec 드라이버)

- S1 에이전트가 smoke를 ok로 끝낸 뒤 HANDOFF에 `blocker: l2_env`를 썼다. conductor는 이를 믿고 S2–S4를 건너뛰었다.
- S5는 `policy.h1`이 없어 h1 사전 점검에서 건너뛰어졌다. 가짜 벤치에 h1 정책이 없어서 그렇고, 현장에서는 S5 에이전트가 만든다.
- 고침(#41): `l2_env` 주장은 마지막 ok l2 실행 뒤에 S1–S4의 infra_fail 행이 1개 이상 있을 때만 인정한다. 근거가 없는 주장은 무시한다. AGENTS 13절에도 적었다.

## 리허설 2차 (12:50, 전 전략, exec 드라이버)

- S1 에이전트는 시험을 먼저 쓰고(TDD) 초기 상태를 기록한 뒤 smoke를 세 번 돌렸다. 실험 루프는 목표문대로 움직였다.
- 리허설 복제본에서 `.venv`는 심볼릭 링크였다. `.gitignore`의 `.venv/`(디렉터리 패턴)가 이를 잡지 못해 guard가 지웠고, 그 뒤 smoke가 infra_fail로 끝났다. 현장에서는 `uv sync`가 만든 실제 디렉터리라서 해당되지 않는다. 그래도 `.gitignore`를 `.venv`로 고쳤다.
- 이어서 Codex 사용량 한도에 걸렸다. exec 드라이버가 이를 `blocked`로 읽어 S1·S2·S5가 3분 만에 ROUTE_BLOCKED로 넘어갔다.
- 고침(#41):
  - 두 드라이버 모두 사용량 한도 문구를 보면 `usage_limited`를 돌려주고, conductor는 HALT한다.
  - exec 드라이버는 3회 재개한 뒤에야 blocked로 판정한다.
  - `codex exec`의 입력은 `/dev/null`로 닫는다. 열린 파이프면 입력을 기다리며 멈춘다.

## 실행자 검토 (Gemini) → #41

코드에서 확인한 것만 고쳤다. 자세한 목록은 #41 본문에 있다.

| # | 지적 | 확인 | 결정 |
|---|---|---|---|
| 1 | exec URGENT가 `FREEZE]`를 찾아 `FREEZE_NOW`를 놓침 | 맞음 | 고침 |
| 2 | REPEATED_FAILURE가 "STALLED로 인계"를 시켜 AGENTS 11절과 충돌 | 맞음 | 문구를 지우고 `unknown`에는 보내지 않음 |
| 3 | 시험 작성 시간이 정체로 잡힘 | 활동 감시 경로에 `tests/policy` 없음 | 넣음 |
| 4 | S4·S5 에피소드 시간 추정이 짧음 | S4는 S3 코드(astra)를 물려받음, h1 제한 55 s | S3·S4 ×1.5, S5 ×2.2 |
| 5 | S2 진입의 파지 실패 수가 0으로 남음 | 검증기 없는 S1은 trace에 unknown만 남김 | 벤치 NONE·LIFTED 실패 행으로 셈 |
| 6 | 물려받을 best가 없으면 S0 main에서 시작 | 맞음 | 가장 최근 ok 실행 커밋에서 시작 |
| 7 | S5 `[slices]` 비어 있음 | 맞음 | DexBench 매니페스트의 h1 Run 이름으로 채움 |
| 8 | `h1_preflight`가 옛 코드를 씀 | 정책 코드가 같고 `--prepare_only`는 정책을 불러오지 않음 | 기각 |
| 9 | 마감이 지난 HALT 재시작 | 사람이 다시 켜는 경우뿐 | 기각 |

Opus 검수를 두 번 거쳤고 BLOCKING은 없었다. 그 뒤 squash로 머지했다(#41, `uv run pytest` 175 passed).

## 리허설 3차 (16:20, S1→S2, exec 드라이버, 가상 시각 10:45)

**첫 시도.** S1은 1분 만에 TIME_LIMIT으로 인계했다. 하네스 시계는 10:45로 당겨 두었는데 에이전트가 시스템 `date`(16:20)를 읽어 마감과 동결이 모두 지났다고 판단했다. 에이전트는 규칙대로 움직였다. conductor도 S1이 상자를 든 적이 없다며 S2를 건너뛰었는데, 이것도 맞는 판단이다. (첫 시도의 conductor.log는 다시 돌리며 덮어써졌다. 위 내용은 그때 Claude가 로그와 HANDOFF에서 직접 확인했다.) 현장에서는 시계를 당기지 않으므로 생기지 않는 일이다. 그래도 에이전트와 하네스가 같은 시계를 보도록 `uv run python -m harness.clock`을 만들었다. 이 명령은 지금 시각과 함께 마감·동결까지 남은 분을 보여 준다. AGENTS 8절도 이 명령을 쓰라고 고쳤다.

**다시 돌린 결과(16:22–16:38, 가상 10:45–11:01).**

| 가상 시각 | conductor | 에이전트 |
|---|---|---|
| 10:45 | S1 목표 전송(B=UNKNOWN, 목표 4) | `harness.clock`으로 시각 확인 → 관측 기록 정책 smoke → 스킬 정책 smoke → dev 1/10 |
| 10:49 | DEV_RESULT | 가설 하나(접근 팔꿈치 굽힘)만 바꿔 EXPERIMENTS.md에 기록 → smoke → dev 2/10, `best/s1-skills` |
| 10:51 | HANDOFF_REQUIRED(EXHAUSTED, dev 2/2) | HANDOFF(YAML 완비, 단계별 실패, 다음 후보) → complete |
| 10:53 | S1 NEXT → S2 진입 확인(벤치 LIFTED 이상 있음) → `best/s1-skills` 정책으로 시작, B=2, 목표 4 | 검증기·재파지 + tests/policy 시험 → smoke → dev 3/10 |
| 10:57 | DEV_RESULT | smoke → dev 4/10, `best/s2-verifier` |
| 10:59 | HANDOFF_REQUIRED(TARGET_MET) | HANDOFF(판정별 건수, 재파지 0회라 성공 증가를 재파지 효과로 보지 않음) → complete |
| 11:01 | S2 NEXT, 종료 | |

- 잘못된 HALT·SKIP·STALLED는 없었다. 장부 9줄이 모두 ok였고, 실행 상한도 지켰다(S1 smoke 3·dev 2, S2 smoke 2·dev 2).
- S2 에이전트가 `runs/ALERT`에 "S1 프레임이 없어 실제 프레임 검증을 못 했다"고 남겼다(AGENTS.md 79행: 불확실하면 ALERT 한 줄 남기고 계속). 가짜 벤치가 영상을 만들지 않아서다. 다만 하네스는 프레임이 없을 때 이유를 남기지 않았다. 이제 `runs/<id>/frames_error.txt`에 "no frames: …"를 쓴다.
- 결과의 성공 수는 가짜 벤치의 해시 값이라 의미가 없다. 이 리허설로 확인한 것은 흐름이다.

## 실행자 검토 (Astra, 다시)

첫 시도에서 Astra는 "명령 실행 금지"를 파일 읽기 금지로 읽었다. 그래서 아무것도 읽지 않은 채 허락을 물었다. 프롬프트에서 읽기 명령(`rg`·`cat`·`sed`·`git show`)을 명시적으로 허용하고 다시 돌렸다.

목표 모드에서는 이런 질문이 생기지 않는다. AGENTS.md 73행이 질문·대기 지시를 끄고, 가정 한 줄을 남긴 뒤 진행하게 한다.

두 번째 시도(16:18, `codex exec -m gpt-6-astra -s read-only`)는 지정 파일과 전략 브랜치 TOML, 로컬 캐시의 DexBench 소스까지 읽었다. 결론은 "S1–S4는 무인으로 끝까지 가기 어렵다"였다. 근거를 하나씩 코드와 대조한 결과는 아래와 같다.

| # | Astra 지적 | 확인 | 결정 |
|---|---|---|---|
| 1 | S1 목표가 "먼저 첫 smoke"인데 `policy.main:Policy`가 아직 없다. 불러오기 실패는 infra_fail이 되고 S5 근거로 셀 수 있다 | 맞다. 다만 리허설 2·3차의 S1은 정책부터 만들었다 | S1 목표문: 정책을 먼저 만들고 tests/policy로 불러오기·출력 모양을 확인한 뒤 첫 smoke |
| 2 | 공식 Pink IK를 ServedPolicy에 연결하는 계약이 없다 | 정책은 이미지·관절·지시문만 받는다. 키트·DexBench 소스에 단서가 있다 | 보류: 현장에서 에이전트가 소스를 읽는다(이전 Astra 검토 #10과 같은 결정). 경로 B의 IK 의존성은 G3에서 확인한다 |
| 3 | S2·S4가 smoke 전에 S1 프레임으로 시험하라고 하지만, 프레임은 선택 산출물이고 4장뿐이다 | 맞다(`run.py` 532행, `frames.py`: 영상 최대 6개 × 영상당 균등 4장) | 목표문: 맞는 프레임이 없으면 첫 smoke 프레임으로 |
| 4 | S2의 "끝내 B를 못 넘으면"이 마지막 후보 기준인지 전략 최고 기준인지 모호하다 | 맞다 | "이 전략의 유효 dev 최고가 끝내 B 이하이면" |
| 5 | S3가 dev·검증기·기존 성공 행이 없는 진입을 허용하면서 셋 다 요구한다 | 진입은 smoke의 LIFTED로도 된다. 검증기 없음은 이미 처리되어 있다 | 목표문: dev가 없으면 최근 smoke, 비회귀는 smoke 행에 있는 성공만 |
| 6 | S4 진입은 최신 dev의 실패를 보는데, 정작 물려받는 정책은 전체 최고다 | 맞다(`entry_check` vs `best_of`) | 진입 판단을 물려받을 정책의 dev(첫 최고 달성 실행)로 바꿈(`best_record`) + 시험 |
| 7 | B 정의 문장("기록이 없으면 B=0")이 코드와 다르다. best 태그 생성이 실패하면 B와 코드가 어긋난다 | 문장은 맞는 지적. 태그 실패는 드물다(guard가 만든 커밋에 태그) | 문장을 코드에 맞춤. 태그 실패는 보류 |
| 8 | exec 드라이버는 `/goal`을 쓰지 않으므로 AGENTS의 목표 모드 규칙이 적용되는지 모호하다. 일반 steer는 exec가 끝나야 전달된다 | 맞다. steer 지연은 설계상 그렇다(급한 steer만 프로세스를 끊는다) | AGENTS 73행: tmux `/goal`과 exec 모두 적용. 지연은 RUNBOOK의 exec 대체 설명대로 둔다 |
| 9 | 정책 불러오기 오류도 infra_fail이 되어 S5로 넘어갈 수 있다. 전환 문서의 "h1 smoke 1행"은 TOML의 2행과 다르다 | `infra_rows`는 마지막 ok 실행 뒤의 행만 센다. ok 실행이 나오면 그때 0이 되지만, 그 뒤 infra_fail smoke 한 번(2행)이면 다시 조건을 채운다 | #1로 위험을 줄임. 문서를 "첫 smoke(2행)"로 고침 |
| 10 | DEV_RESULT가 `mine[-1]`을 보고한다. dev 뒤에 smoke가 있으면 smoke를 보고하고, "실행 N분"은 실제로는 전략 경과 시간이다 | 맞다 | 키에 적힌 dev 실행으로 값을 채움, 문구를 "전략 경과"로 + 시험 |
| 11 | REPEATED_FAILURE가 dev 3/10과 smoke 1/2의 성공 수를 비교한다 | 맞다 | 같은 tier·같은 행 수일 때만 비교 + 시험 |
| 12 | HANDOFF_REQUIRED의 "새 코드 수정 금지"가 S2의 되돌리기와 충돌한다. FREEZE는 진행 중인 평가를 기다릴지 모호하다. PROGRESS_CHECK는 smoke만 말한다 | 맞다 | handoff: 목표문의 되돌리기는 예외. freeze: 기다리지 말고 확정된 장부로 인계. progress: smoke 또는 dev |
| 13 | 대체 HANDOFF의 필드가 부족하다. tmux 목표 조회가 세션에 묶여 있지 않다 | 대체 HANDOFF는 conductor가 읽는 필드만 쓴다. 현장에서 Codex 세션은 하나뿐이다 | 보류 |

`uv run pytest`: 181 passed.

## 남은 위험 (현장에서만 확인 가능)

| 항목 | 이유 | 현장 대응 |
|---|---|---|
| tmux 드라이버 | 이 Mac에 tmux가 없다(설치는 하지 않았다) | G6 관문에서 확인하고, 실패하면 RUNBOOK대로 `driver = "exec"` |
| TUI의 사용량 한도 문구 | exec 로그 문구만 실측했다 | 한도에 걸리면 conductor 로그와 화면을 대조한다. 현장은 크레딧이 지급되어 걸릴 가능성이 낮다 |
| 실제 `predicate_name` | 가짜 벤치 행만 봤다 | 첫 smoke의 failures.md에서 벤치 단계가 채워지는지 본다 |
| 손목 카메라 이름 | l2 장면에서만 보인다 | 첫 smoke에서 `camera_set` 확인(AGENTS 4절) |
| G5(Astra 함수 호출 + reasoning) | API 키가 없다 | G5 로그. 실패하면 S3는 결정론적 대체 동작, S6는 사람 |
| 60분 dev 대기 | 5분 명령만 실측했다 | 첫 dev에서 같은 세션이 끝까지 기다리는지 본다 |

## 머지 전 검수 (Opus, 두 번)

- `main...f244190`: BLOCKING은 없었다. 사소한 지적 다섯 가지를 고쳤다.
  - 시계가 다른 날짜이거나 쓰다 만 상태 파일을 무시한다.
  - DEV_RESULT의 `named is not None` 조건.
  - freeze 문구에 "평가를 직접 끊지 말라"를 넣었다.
  - P8 상속 문장을 고쳤다.
  - 이 문서의 사실 두 곳을 바로잡았다.
- `f244190..`: BLOCKING은 없었다. 고친 것:
  - 시계가 날짜를 KST로 비교하고, 시간대가 없는 시각은 따로 알린다.
  - `frames_error.txt` 쓰기가 실패해도 실행을 실패시키지 않는다.
  - 리허설 표의 첫 행을 바로잡았다.
- 보류(대회 후): 대체 HANDOFF 필드 보강, tmux 목표 조회를 세션에 묶기, best 태그 생성 실패 시 B와 코드 불일치.

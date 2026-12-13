# /goal 운영 프롬프트 설계 — GPT-6.2(High) 검수 기록

- 대화: chatgpt.com/c/6b1f2b02-dbb8-83ec-9b46-a0b276ea3a63 (ChatGPT Web, GPT-6.2 High, 3분 10초)
- 질문: 대회·과제·하네스·전략·Codex /goal 사실을 주고 "네가 실행자라면 받고 싶은" 1) 목표문 형식 규칙 2) S1–S6 목표문 3) AGENTS.md 목표 모드 운영 규칙 4) steer 템플릿 5종 5) 전략 전환 기준 6) 실패하기 쉬운 지점.
- 웹 모델 선택기에 Astra가 없어 GPT-6.2로 받았다. Astra(`gpt-6-astra`) 본인의 의견은 Codex 사용량이 풀린 뒤(11:16 KST) `codex exec`로 따로 받는다(아래 "남은 것").

## 받은 것과 처리

| 항목 | 처리 | 저장 위치 |
|---|---|---|
| 목표문 규칙 12개(500–900자, 구조, 금지 표현, 완료≠목표 달성) | 수용. B·target은 conductor가 숫자로 채우도록 바꿈(에이전트 계산 오류 방지) | `prompts/GOAL_WRITING_RULES.md` |
| S1–S6 목표문 | 수용, 디렉터리 ID·실행 명령·HANDOFF 경로를 우리 것으로, `/goal` 접두 제거(conductor가 붙임), 수치는 `{{target}}` 템플릿 | `prompts/goals/*.md` |
| target 식 `S2=min(10,max(B+1,min(8,B+2)))`, `S3=…min(9,…)`, `S4=min(10,B+2)`, S1=6, S5=3 | 수용(conductor 구현) | 계획 T7 |
| AGENTS.md 운영 규칙 14절 | 수용하되 절반 길이로 줄임. Karpathy "If uncertain, ask"와 충돌 → 목표 모드에서는 묻지 않는다는 우선순위 문장 추가 | `AGENTS.md` |
| steer 5종 | 수용, 한 문단으로 줄임(tmux·queue 전송 시 줄바꿈 문제). `progress_check` 1종 추가 | `prompts/steers/*.md` |
| 전환 규칙 P0–P7 | 수용, 시간 상자(전략별 분)와 진입 조건을 숫자로 고정 | `prompts/STRATEGY_TRANSITION.md` |
| "steer를 큐에 넣은 것 ≠ 처리한 것, 시간·비용은 steer에만 의존 말 것" | 수용: 마감은 harness.run 시간 초과·conductor kill, 비용은 장부 예약 거절로 코드 강제 | 계획 T3·T5·T7 |
| "/goal이 끝나도 평가 프로세스가 남을 수 있음" | 수용: 전환 전 `pkill -f <run_id>` 확인 | 계획 T7 |
| **최종 평가 시간 부족** (에피소드 2분이면 full 60행 120분 + holdout 40분 > 14:00 이후 90분) | 수용: 최종 평가는 holdout 20행 기본, full은 실측 `sec_per_episode`로 들어갈 때만. 동결 시각을 실측값에서 거꾸로 계산 | 계획 3절·RUNBOOK |
| 시간 배분 예(S1 40 · S2 35 · S3 70 · 조건부 30 · 정리 20분) | 수용(strategy.toml `time_box_min`) | 계획 3절 |
| 상태 기계 APPROACH→GRASP→LIFT_VERIFY→EXTRACT→TRANSFER→LOWER→SETTLE | 수용(단계 이름을 `policy_trace.jsonl`·failures.md 공통 어휘로) | 계획 T3 |

## Claude가 덧붙인 판단
- 6) "실패하기 쉬운 지점"은 별도 절로 오지 않고 5절 끝 주의 문장(중복 steer, 하위 프로세스 잔존, 최종 평가 시간)으로 왔다. Astra 본인 검토에서 다시 묻는다.
- Codex 셸 도구가 10–30분짜리 `harness.run`을 끝까지 기다리는지 미확인 → 11:16 이후 시험 항목.

## 남은 것
- [ ] `codex exec -m gpt-6-astra "/goal …"`가 목표를 만드는지, `codex queue`로 steer가 들어가는지 시험.
- [ ] Astra에게 위 산출물 전체를 주고 "실행자로서" 헷갈릴 지점·고칠 문장을 받기 → 반영.

## Gemini(agy, plan 모드) 교차 검수 — 2026-12-14 09:2x

원문: `docs/reviews/2026-12-14-goal-prompts-gemini.md` (상위 8 + 모순 10 + 숫자 8 + 빠진 것 12). Claude 확인 후 처리:

| 지적 | 처리 |
|---|---|
| 1-1 S2–S5에 "미달이어도 완료" 없음 | 수용: 모든 목표문에 완료 조건 (1)/(2) 문장 |
| 1-2 가드가 블랙리스트처럼 쓰임 | 수용: AGENTS 규칙 4 화이트리스트(`policy/`, `tests/policy/`, `strategies/<id>/`), trace는 `DEXBENCH_TRACE_PATH`(runs/ 아래) |
| 1-3 Karpathy 질문·중단 지시 잔존 | 수용: 목표 모드 우선순위 문단으로 ask/present/stop·caution 편향 전부 비활성 |
| 1-4 상속·되돌리기 절차 | 수용: harness.run 자동 커밋, `git checkout best/<id> -- policy/`, 플래그는 strategy.toml |
| 1-5 마감·동결 시각 전달 없음 | 수용: 목표문 `{{deadline_kst}}`·`{{freeze_at_kst}}`, `runs/conductor_state.json` |
| 1-6 HANDOFF 14절 오기·YAML 불가 | 수용(확인: 실제 13절) — 한 줄 한 키 YAML 블록 |
| 1-7 `python` vs `uv run` | 수용 |
| 1-8 repeated_failure 정의·smoke 상한 충돌 | 수용 |
| 2-1 dev-ext 허용 모순 | 수용: Codex는 smoke·dev만, dev-ext는 사람·최종 비교용 |
| 2-2 S6 target·best·루프 모순 | 수용: S6 target 없음, best 없음, 루프 미적용 |
| 2-3 S4·S5 진입 조건 불일치 | 수용: P6와 목표문 문구를 같은 기준으로 |
| 2-4 h1 장부·명령 | 수용: `--task h1`, 장부 `task` 필드, `best/s5-h1-planb` |
| 2-5 max_smoke/max_dev 도달 | 수용: dev 상한=종료, smoke 상한 뒤엔 dev만 |
| 2-6 repeated_failure 뒤 종료 기준 | 수용: 다음 실행에서도 같은 첫 실패면 STALLED |
| 2-7 ALERT vs BLOCKED, HANDOFF outcome 미사용 | 수용: ALERT는 계속, BLOCKED는 할 일 없을 때; P1이 outcome·blocker 읽음 |
| 2-8 S6 진입 vs $40 | 수용: S6 진입은 < $40 |
| 2-9 경로 A/B 전환 | 수용: 전환은 conductor·사람 몫으로 명시 |
| 2-10 failures.md 경로 | 수용: `runs/<run_id>/` 통일 |
| 3-1 `target_for(B=8)` 시험값 오류 | 수용(재계산: S3=9) — 계획 T7 시험 수정 |
| 3-2 B=None 역전, B=10 | 수용: None→0으로 계산, B=10이면 S2–S4 SKIPPED |
| 3-3/3-4/3-5 시간 상자 합·dev가 안 들어감 | 수용: 상자 = max(기본, 10분+smoke+dev), S3 몫을 동결 앞에 예약 |
| 3-6 최종 평가 마감 15:05 vs 15:30 | 수용: 창은 14:00–15:05(65분), freeze_at 식 고정 |
| 3-7 dev 2회 연속 기준 | 수용: "이 전략의 유효 dev 2회가 모두 B 이하" |
| 3-8 S6 500자 미만 | 해소(재작성 후 664자) |
| 4-1 커밋·원복 | 수용(1-4) |
| 4-3 정책 진입점·플래그 스키마 | 부분: 플래그는 strategy.toml, 진입점은 현장 G3에서 정해 RUNBOOK에 |
| 4-4 trace 스키마·실패 유형 열거형 | 수용: AGENTS 4절 |
| 4-5 프레임 경로·도구 | 수용: `runs/<run_id>/frames/*.png`, 안 되면 failures.md |
| 4-7 call_astra 명세·스킬 목록 | 부분: 시그니처는 T5 docstring, 스킬·인자 범위는 S3에서 Codex가 policy/에 정의(사전 l2 코드 금지 원칙) |
| 4-8 장부 스키마·크래시 기록 | 수용: 모든 호출 기록, T3 |
| 4-9 B 없을 때 baseline_ref | 수용: 시작 커밋, B=0 |
| 4-10 outcome↔status 매핑 | 수용(2-7) |
| 4-11 ExecResumeDriver 상태 | 수용: P1 정의 |
| 4-12 report.json 키·delta 기준 | 수용: `sec_per_episode`, `policy_path`; delta는 이 전략 기존 최고 대비 |
| 4-2, 4-6 | 4-2는 1-2로, 4-6 경로 B IK는 S1 목표문에 한 줄 |

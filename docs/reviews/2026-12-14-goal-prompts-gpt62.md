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

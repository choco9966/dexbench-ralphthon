# 전략 전환 규칙 (conductor가 기계적으로 적용)

출처: GPT-6.2 설계안 5절을 우리 하네스에 맞게 줄임. 위에서부터 먼저 맞는 규칙 하나를 적용한다. 같은 steer는 `(strategy, event, run_id)` 키로 한 번만 보낸다.

## P0 전역 (에이전트 상태보다 우선)
- now ≥ hard_stop(14:30): 모든 튜닝 실행 중지(`pkill -f <run_id>`), 목표 pause, 최종 평가로.
- now ≥ freeze_at: `freeze` steer → 최대 5분 대기 → 목표 clear → 최종 평가로. freeze_at = min(14:00, final_eval_end − final_rows × sec_per_episode × 1.2 − 10분).
- Astra 정산+예약 ≥ $50: 장부가 새 예약을 거절(코드로 강제). ≥ $40: `budget_warning` 1회.
- 경로 가드 위반: harness.run이 실행 전에 되돌리고 기록(코드로 강제).

## P1 Codex 목표 상태 (`~/.codex/goals_1.sqlite` `thread_goals.status`)
- complete → HANDOFF.md 확인(P7) → 다음 전략.
- blocked → 사유 기록 → 공통 환경 장애(infra_fail 2회 이상)면 l2 후속 전략 생략, 아니면 다음 전략.
- usage_limited → 계정 한도. 새 목표를 만들지 않고 정지, best 보존, 사람에게 알림 파일 `runs/ALERT`.
- budget_limited → 목표 토큰 예산 소진. 다음 전략.
- paused → conductor가 pause한 것이 아니면 다음 폴링까지 대기, 2회 연속이면 resume 1회.
- active → P2–P5 감시.

## P2 목표 달성
최신 유효 dev(planned=10, completed=10)가 successes ≥ target → `handoff` steer. S6은 smoke planned=2, completed=2.

## P3 성능 정체
- 유효 dev 2회 연속 최고 성공 수 증가 없음 → `handoff`(STALLED).
- 연속 3 에피소드 같은 실패 유형 → `repeated_failure` 1회. 그 뒤 dev 1회에서도 개선 없으면 `handoff`.
- 전략별 실행 상한(strategy.toml `max_smoke`, `max_dev`) 도달 → `handoff`(EXHAUSTED).

## P4 실행 정체
- 평가 중이 아니고 10분간 새 커밋·파일 변경·실행 기록이 없음 → `progress_check` 1회. 그 뒤 5분 더 없으면 `handoff`.
- 평가 중에는 출력이 없다는 것만으로 판단하지 않는다(harness.run이 시간 초과를 처리).

## P5 시간 상자
strategy.toml `time_box_min`(기본 S1 40, S2 35, S3 70, S4 20, S5 30, S6 10) 소진 → `handoff`(TIME_LIMIT). 남은 시간이 smoke 1회보다 짧으면 시작하지 않고 SKIPPED.

## P6 진입 조건
- S1: 관문 G1–G3 통과.  S2: S1 결과가 실행 가능(파지 단계까지 도달 기록).  S3: S1 또는 S2 best 존재. 시간 우선 확보.
- S4: 최신 유효 dev에서 위치 오차 실패 ≥ 3.  S5: l2 infra_fail ≥ 2(서로 다른 행).  S6: 남은 시간 ≥ 15분이고 예산 여유.
- 조건이 안 맞으면 목표를 보내지 않고 장부에 `SKIPPED` 기록.

## P7 인계 확인 (최대 3분)
HANDOFF.md 존재·best ref 존재·best run_id가 장부에 있음·평가 프로세스 없음. 하나라도 없으면 conductor가 장부와 태그로 최소 HANDOFF.md를 만든다. 어떤 경우에도 best 태그를 지우지 않는다.

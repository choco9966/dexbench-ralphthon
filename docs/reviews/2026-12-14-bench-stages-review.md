# 벤치 단계·Astra 교훈 계획 교차 검수 (2026-12-14)

검수한 계획: `docs/superpowers/plans/2026-12-14-bench-stages.md` v1. 검수자는 둘이다.
- Gemini(agy plan 모드): 저장소 코드와 DexBench 발췌(`docs/reviews/_tmp`, 커밋하지 않음)를 직접 읽었다.
- ChatGPT Web(대화 "계획 검수"): 사실과 계획 요약만 받았다.

출처 열의 G는 Gemini, C는 ChatGPT다. 확인 열은 Claude가 코드에서 직접 본 근거다.

## 사실 (v1 이후 추가 확인)

- Arena `progress_tracker.py`(356, 442행)와 `progress_tracking_utils._predicate_repr`: `predicate_name`은 함수 이름 그대로가 아니다.
  - 인자가 붙은 repr로 남는다. 예: `object_lifted(min_height_gain_m=0.02)`.
  - 감싼 형태로 남을 수도 있다. 예: `TrueForConsecutiveStepsCfg(...)`.
  - 그래서 이름에 포함되는지로 비교한다.
- `task_termination.placement_progress`는 `handling`(lifted→clear→over→accepted)과 `placement`(accepted) 두 시퀀스를 함께 추적한다. 같은 index라도 시퀀스마다 뜻이 다르다. 여기에 `criteria_name == "success"` 이벤트도 섞인다.
- 우리 키트는 `example.HoldPose`가 `options["cameras"]`(기본 `camera_ego_left,camera_ego_right`)로 `camera_set`을 정한다. 손목 카메라의 실제 이름은 l2 장면에서 확인해야 한다.

## 결정

| # | 출처 | 지적 | 결정 |
|---|---|---|---|
| 1 | G·C | `predicate_index`는 시퀀스마다 뜻이 달라 위험하다 | 채택: `predicate_name`에 `object_lifted` 등이 들어 있는지로 단계를 정한다. `criteria_name == "success"` 이벤트는 뺀다. 다른 과제는 함수 이름만 남긴다 |
| 2 | G·C | progress는 있는데 이벤트가 없는 행을 None으로 두면 옛 기록으로 오인해 trace로 돌아간다 | 채택: 이런 행은 `"NONE"`. 필드가 없을 때만 None이고, 그때는 키를 넣지 않는다(옛 기록·픽스처는 그대로) |
| 3 | G·C | "자기 보고 불일치"는 정상 실패도 걸러 낸다(LIFT_VERIFY 진입 ≠ 쥐었다는 주장) | 채택: 뺀다. 대신 행 표에 벤치와 자기 보고를 나란히 둔다 |
| 4 | G·C | CLEAR_OF_CAGE 기준이면 쥐었지만 케이지를 못 나간 S1이 S2·S3에 못 간다 | 채택: `grasp_ok_seen`은 벤치 LIFTED 이상 또는 성공. NONE이면 trace가 뭐라 해도 거짓. 벤치 단계가 없는 옛 행만 trace |
| 5 | G | `terminated_by`가 리스트라 Counter 키로 쓰면 TypeError | 채택: `+`로 이은 문자열 |
| 6 | G | 기존 `failures_markdown`·`parse_rows` 시험이 깨진다 | 채택: 기존 표는 그대로 두고, 벤치 기록이 있을 때만 그 표를 위에 더한다 |
| 7 | G | `harness/astra.py`: `max_output_tokens=800`, reasoning 설정 없음. 추론 토큰이 상한을 먹어 함수 호출이 나오기 전에 끊길 수 있다. G5는 50 | 채택: 기본 4000, `reasoning.effort` = `ASTRA_REASONING_EFFORT`(기본 low; 공식은 medium), G5는 1000. 429 재시도는 넣지 않는다. S3는 실패하면 결정론적 대체 동작을 쓴다 |
| 8 | G | l2의 실제 성공·실패 물리 조건(하강 > 1 m/s 실패, 긴 옆면 금지, 0.5 s 정지)이 목표문에 없다 | 채택: AGENTS 4절 "l2 판정"(목표문 1200자 제한 때문에 AGENTS에) |
| 9 | G | 손목 카메라를 쓰라면서 `camera_set` 지정 방법이 없다 | 채택: AGENTS 4절에 `info()`의 `camera_set`, 실제 이름은 첫 smoke에서 확인 |
| 10 | G | S3 "하네스 검증기"는 오기. 정책 쪽 검증기다 | 채택: S3 목표문은 "정책 검증기로 확인" |
| 11 | C | `failure_counts`(S2 진입)는 여전히 자기 보고에 의존한다 | 보류: 바꾸면 S2 진입 규칙(쥐기 계열 실패 ≥ 2) 자체를 다시 정해야 함. 대회 후 |
| 12 | C | S1 단계별 시간 목표(LIFT 6 s, CLEAR 10 s, 성공 16 s) | 일부 채택: 기준선 시간을 AGENTS에 사실로 적음. 강제 목표는 두지 않음 |
| 13 | C | S2·S4: 쥐기를 한 번만이 아니라 계속 확인 | 보류: S2 목표문이 "검증은 한 곳에만"으로 이미 정함(이전 검수 결정). 현장 결과를 보고 |
| 14 | G·C | T6 별도 연구 문서, step→초 변환 | 채택(뺌): 사실은 계획 1절과 AGENTS에 있음. step만 기록 |
| 15 | C | 단가 override 유지, 과거 기록은 소급하지 않음 | 이미 그렇다(환경변수가 우선) |

`uv run pytest`: 157 passed.

## 머지 전 최종 검수 (Opus, `origin/main...harness/bench-stages`)

BLOCKING은 없었다. Arena의 `_predicate_repr`, `progress_terms`, `episode_recorder_manager`와 대조해 파싱을 확인했고, 렌더된 목표문은 최대 1061자다. NON-BLOCKING 지적은 이렇게 처리했다.
- DEV_RESULT steer에 벤치 요약(`bench_summary`: 도달 단계/종료 원인)을 넣고, trace 값은 "정책 자기 보고"로 이름을 붙였다. 진입 거절 사유 문구도 LIFTED 기준으로 고쳤다.
- `ASTRA_REASONING_EFFORT=none`이면 `reasoning`을 보내지 않는다. RUNBOOK에 "medium으로 올리면 출력 상한도 늘린다"를 적었다.
- AGENTS: "목표 하나에 최대 5 s", `terminated_by`의 `a+b`·none, step은 초로 바꾸지 않는다.
- 보류: h1에서 `bench_stage`가 낮게 표시되는 문제. S5의 failures.md 표시에만 영향이 있고 진입 조건과는 무관하다.
- 확인하지 못한 것(현장): 실제 행의 `predicate_name`, gpt-6-astra가 `reasoning`과 함수 도구 `tool_choice: required`를 함께 받는지(G5 로그로 확인), 손목 카메라가 실제로 렌더되는지.

`uv run pytest`: 159 passed.

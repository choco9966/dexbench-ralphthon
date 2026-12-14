# DexBench Astra 시험 보고와 코드에서 배운 것 → 하네스·목표문 수정 계획

> 대상 브랜치 `harness/bench-stages`(docs/goal-prompts-astra 위). 근거는 아래 1절의 출처만 쓴다.

## 1. 확인된 사실 (출처)

**공식 Astra 시험 보고** (https://dexbench.ai/#astra, 2026-12-14 브라우저로 읽음)
- GPT-6 Astra(medium reasoning, 요청마다 독립)는 R2·L2·M1·H1 Train 앞 행에서 L0 0/10, L1(한 가지 쥐기) 0/20, L1(쥐기 모양 다섯) 0/20을 기록했다. 같은 L2 행에서 기준선은 9–17/20이다.
- L2의 앞 10행 단계 도달: Astra(인터페이스 셋 중 최고)는 LIFTED 8, CLEAR OF CAGE 1, SUCCESS 0. 기준선은 LIFTED 9–10, CLEAR 8–10, SUCCESS 5–9.
- 보고된 실패 유형:
  - L2 "Right idea, too slow": 가장 멀리 간 에피소드가 LIFTED 9.8 s, CLEAR 20.6 s, OVER CONVEYOR 21.0 s에 도달한 뒤 25 s 제한에 걸렸다. 요청 6번이 25 s를 다 썼다. 팔 목표 대부분이 도착하기 전에 5 s 제한으로 끝났다. 모든 과제에서 팔 목표의 약 80%가 5 s 제한을 다 썼다.
  - H1 "It believes it holds the stack": 쥐었다고 보고했지만 실제로는 바깥을 눌렀을 뿐이다. 진행 기준(progress)은 0.75를 줬다. 그래서 "progress만 보면 실제보다 부풀려진다".
  - M1 "It loses the drawer and does not notice": 놓친 뒤에도 메모는 계속 쥐고 있다고 말했다.
  - R2 "It cannot see what its hand is doing": 팔이 머리 카메라를 가렸다.
  - "Lifted"는 물체가 2 cm 올랐다는 뜻이지 쥐었다는 뜻이 아니다.
- 기준선의 L2 시간(같은 시작 상태): LIFTED 4.3–5.2 s, CLEAR 7.2–7.9 s, 성공 12.4–13.3 s.

**DexBench 코드 @769724a**
- `dexbench_arena_vlm_agent`:
  - 머리 카메라 두 대(`robot_pov_left/right_cam_rgb`)만 쓴다.
  - 목표 제한 5 s, 직선 0.10 m/s, 회전 90°/s, 손 닫기 1.5 s, 관절 0.6 rad/s, 호출 상한 170.
  - 응답이 3번 연속 무효이거나 호출 상한에 닿으면 제자리 유지(`held.jsonl`).
  - 단가 `PRICE_PER_MTOK["gpt-6-astra"] = (10.0, 50.0)`.
- 사이트에 따르면 정책 입력으로 손목 카메라도 받을 수 있다. 우리 키트는 `info()`의 `camera_set`으로 카메라를 고른다.
- 에피소드 행(`episode_results*.jsonl`)에 남는 것:
  - `terminated_by`: 예 `["success"]`, `["time_out"]`, `["object_dropped"]`.
  - `progress.events[]`: `step`, `criteria_name`, `sequence_name`, `predicate_index`, `predicate_name`, `score_delta`.
  - `progress.overall_score`, `progress.all_complete`.
  - 출처: Arena `recording/progress_terms.py`, DexBench `scene_environment_base.record_terminated_by`.
- l2(`tasks/lift_to_conveyor.py`):
  - 실패 종료 항은 `object_dropped`(z < 0.45 m), `object_falling`(하강 > 1 m/s), `object_outside_workspace`, 그리고 제한 시간 `time_out`.
  - 진행 기준 `lift_to_conveyor`의 `handling` 순서는 `object_lifted`(2 cm) → `package_clear_of_cage` → `box_over_conveyor` → 성공 판정이다.

**우리 하네스 지금**
- `parse_rows`는 `success`만 읽는다.
- `failures.md`와 conductor의 `failure_counts`·`grasp_ok_seen`(S2·S3 진입 조건)은 정책이 스스로 남긴 trace(`stage`, `failure_type`)만 본다. 공식 보고의 "스스로 쥐었다고 믿음" 실패를 그대로 받는다.
- `harness/astra.py` 기본 단가는 10/40으로, 공식 10/50보다 낮다.

## 2. 바꿀 것

T1 **벤치 기록 읽기** (`harness/run.py`)
- `parse_rows`가 행마다 다음을 함께 담는다.
  - `terminated_by`: 리스트 그대로.
  - `bench_stage`: `progress.events` 중 `sequence_name == "handling"`인 것의 최대 `predicate_index`에 맞는 이름. l2는 LIFTED, CLEAR_OF_CAGE, OVER_CONVEYOR, PLACED이고, 그 밖의 과제는 `predicate_name`.
  - `bench_stage_steps`: 단계별 처음 도달 step.
- 필드가 없으면 `None`이다. 옛 기록과 가짜 픽스처도 그대로 돈다.

T2 **failures.md**
- 주 표를 (bench_stage, terminated_by) 건수로 바꾼다.
- 정책이 남긴 stage·failure_type은 "정책 자기 보고" 열로 옮긴다.
- 정책은 LIFT_VERIFY 이후라고 했는데 벤치가 CLEAR_OF_CAGE에 못 간 행은 "자기 보고 불일치"로 따로 센다.
- 단계 도달 시각(step)을 행 표에 넣는다.

T3 **conductor 판단**
- `grasp_ok_seen`은 행에 `bench_stage`가 있으면 그것만 본다. 기준은 CLEAR_OF_CAGE 이상이거나 성공이다. LIFTED(2 cm)는 쥔 증거가 아니라는 보고를 따른다.
- `bench_stage`가 없는 옛 기록만 지금처럼 trace로 본다.
- `failure_counts`(S2 진입의 쥐기 계열 실패 수)는 그대로 trace를 쓴다. 바꾸면 S2 진입 규칙 전체를 다시 정해야 하므로 범위 밖이다.

T4 **Astra 단가**: `harness/astra.py` 기본 출력 단가를 40에서 50으로 바꾸고, RUNBOOK 예시 값도 맞춘다.

T5 **목표문·규칙**(사실만, 새 지시는 최소)
- AGENTS 4절: "결과 판단의 근거는 failures.md의 벤치 단계·종료 원인이다. 정책 자기 보고는 참고용이다."
- S1 목표문: 기준선 시간(LIFTED ~4.5 s, CLEAR ~7.5 s, 성공 ~13 s)과 25 s 제한을 적는다. 공식 Astra가 느려서 실패했다(0.10 m/s, 목표 5 s 대기)는 사실도 한 줄. 1200자를 넘지 않게 한다.
- S2·S3: 쥐기 확인은 머리 카메라만으로 하지 않는다(팔이 가림). 손목 카메라나 관절 오차를 쓴다.
- S3: Astra의 "쥐고 있다" 판단은 믿지 않고, 하네스 검증기가 확인한다.

T6 **기록**: 위 사실을 `docs/research/2026-12-14-dexbench-astra-findings.md`에 출처와 함께 남긴다.

## 3. 하지 않는 것
- S6(공식 Astra 진단)의 우선순위 변경. 공식 L2가 이미 0/20이라 가치가 낮지만, 최종 단계에서 사람이 판단한다. RUNBOOK 7절에 한 줄만 적는다.
- step을 초로 바꾸는 것. 제어 주기(30 Hz) 가정이 필요하므로 step만 기록한다.

## 4. 시험
- `parse_rows`:
  - progress·terminated_by가 있는 행에서 단계와 step을 읽는다.
  - 없는 행은 `None`이다.
  - placement 시퀀스(`sequence_name == "placement"`)만 진행된 성공 행은 PLACED다.
- `failures_markdown`: 자기 보고 불일치 1건을 센다.
- `grasp_ok_seen`:
  - bench_stage LIFTED + trace GRASP 이후 → False.
  - CLEAR_OF_CAGE → True.
  - bench_stage가 없는 옛 기록은 trace로 판단한다.
- `astra` 기본 단가: 50.

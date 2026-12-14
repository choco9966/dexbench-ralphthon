# 전략 전환 규칙 (conductor가 기계적으로 적용)

출처: GPT-6.2 설계안 5절 + Gemini 검수 반영. 위에서부터 먼저 맞는 규칙 하나를 적용한다. 같은 steer는 `(strategy, event, run_id)` 키로 한 번만 보낸다. 모든 판단은 `results/dev.jsonl`(행 단위 `failure_type` 포함), `strategies/<id>/HANDOFF.md`, 목표 상태로만 한다.

## 정의
- **유효 dev**: tier=dev, planned=10, completed=10.
- **B**: 시작 기준. S2=`best/s1-skills`의 dev 성공 수, S3=`best/s1-skills`·`best/s2-verifier` 중 큰 것, S4=전체 l2 best. 기록이 없으면 B=0, baseline_ref=시작 커밋.
- **target**: S1 4, S2 `min(10,max(3,B+1,min(8,B+2)))`, S3 `min(10,max(4,B+1,min(9,B+2)))`, S4 `min(10,B+2)`, S5 3. (S1을 낮게 두어 빨리 S2·S3로 넘긴다; S2·S3는 B가 낮아도 바닥값이 있다.) B=10이면 S2–S4는 보내지 않고 SKIPPED.
- **sec_ep**: `runs/onsite/report.json`의 `sec_per_episode`. Astra를 켠 전략(S3, 그리고 최종 정책이 S3일 때의 freeze_at)은 `sec_ep × 1.5`. smoke 시간 = 2·sec_ep·1.2+2분, dev 시간 = 10·sec_ep·1.2+2분.
- **상한** (smoke/dev): S1 5/2, S2 3/2, S3 5/3, S4 2/2, S5 2/1.
- **시각**: final_eval_end 15:05. final_rows = 20(holdout), full 60이 들어가면 80. freeze_at = min(14:00, 15:05 − final_rows·sec_ep·1.2 − 10분). hard_stop = 14:30.

## P0 전역 (에이전트 상태보다 우선)
- now ≥ hard_stop: 튜닝 실행 중지(`pkill -f <run_id>`), 목표 pause, 최종 평가로.
- now ≥ freeze_at: `freeze` steer → 최대 5분 대기 → 목표 clear → 최종 평가로.
- Astra 정산+예약 ≥ $50: 장부가 새 예약을 거절(코드). ≥ $40: `budget_warning` 1회.
- 경로 가드: harness.run이 실행 전에 되돌림(코드).

## P1 목표 상태
TmuxGoalDriver는 `~/.codex/goals_1.sqlite` `thread_goals.status`, ExecResumeDriver는 "프로세스 종료 + HANDOFF.md 존재 → complete, 종료했는데 HANDOFF 없음 → 재개 1회 후 blocked".
- complete → HANDOFF.md의 `outcome` 읽기(P7). `outcome: BLOCKED`이고 `blocker: l2_env`면 l2 후속 전략 생략하고 S5 검토. 아니면 다음 전략.
- blocked → complete+BLOCKED와 같게 처리.
- usage_limited → 새 목표를 만들지 않고 정지, `runs/ALERT` 기록(사람 필요).
- budget_limited → 다음 전략.
- paused → conductor가 pause한 것이 아니면 다음 폴링까지 대기, 2회 연속이면 resume 1회.
- active → P2–P5 감시.

## P2 목표 달성
유효 dev의 successes ≥ target → `handoff`(TARGET_MET). 

## P3 상한·반복 실패
- dev 횟수 = `max_dev` → `handoff`(EXHAUSTED). smoke 횟수 = `max_smoke`이고 남은 시간에 dev가 안 들어가면 → `handoff`(EXHAUSTED).
- 최신 실행의 가장 많은 `failure_type`이 바로 앞 실행과 같고 성공 수가 늘지 않았으면 → `repeated_failure` 1회(실행 쌍마다 한 번). 이것만으로 전략을 끝내지는 않는다(상한·시간이 끝낸다).

## P4 실행 정체
- 평가 중이 아니고 10분간 새 파일 변경·실행 기록이 없음 → `progress_check` 1회. 그 뒤 5분 더 없으면 `handoff`.
- 평가 중에는 출력이 없다는 것만으로 판단하지 않는다(harness.run이 시간 초과를 처리).

## P5 시간 상자
- 기본 분: S1 45, S2 35, S3 70, S4 30, S5 40. 실제 상자 = max(기본, 15분 + 2·smoke 시간 + dev 시간). 단 S3 몫(15분 + 2·smoke + dev, S3의 sec_ep로)은 freeze_at 앞에 항상 남긴다: S1·S2의 마감은 freeze_at − S3 몫을 넘지 않는다.
- 상자 소진 → `handoff`(TIME_LIMIT). 남은 시간이 10분 + smoke 시간보다 짧으면 목표를 보내지 않고 SKIPPED.

## P6 진입 조건 (안 맞으면 목표를 보내지 않고 장부에 SKIPPED)
- S1: 관문 G1–G3 통과.
- S2: S1 실행 기록 중 GRASP 단계 `ok`가 한 번이라도 있음. S1에 유효 dev가 있으면 그 최신 것에서 grasp_miss+grasp_slip+lift_fail ≥ 2(고칠 파지 실패가 있어야 함).
- S3: S1 또는 S2 기록에 GRASP `ok`가 있음, Astra 관문 G5 통과.
- S4: 최신 유효 dev에서 approach_miss+grasp_miss+place_off_conveyor ≥ 3이고 이 묶음이 가장 많은 실패.
- S5: l2 infra_fail이 서로 다른 행에서 2회 이상(tier 무관), 또는 어떤 전략의 HANDOFF가 `blocker: l2_env`. 목표를 보내기 전에 conductor가 h1 사전 점검(`run_benchmark_cell.py --task h1 --prepare_only`로 Run 이름·행 확인 + h1 smoke 1행)을 하고, 실패하면 BLOCKED + `runs/ALERT`.
- S6: /goal 전략이 아니다. 공식 Astra 등록 모델은 pilot 20행(= 우리 holdout 행)만 돌 수 있어 Codex가 보면 안 된다. 최종 평가 단계에서 사람이 `harness.queue`(holdout, `--i-am-human`)로 시간 상자 안에서만 돌리고, 끝난 에피소드만 발표 비교에 쓴다.

## P7 인계 확인 (최대 3분)
HANDOFF.md 존재, YAML 블록 파싱, 평가 프로세스 없음. best_ref가 있으면 그 태그가 실제로 있는지도 본다. 빠진 것이 있으면 conductor가 장부와 태그로 최소 HANDOFF.md를 만든다. 어떤 경우에도 best 태그를 지우지 않는다.

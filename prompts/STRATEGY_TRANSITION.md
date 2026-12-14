# 전략 전환 규칙 (conductor가 기계적으로 적용)

출처: GPT-6.2 설계안 5절 + Gemini 검수 반영. 위에서부터 먼저 맞는 규칙 하나를 적용한다. 같은 steer는 `(strategy, event, run_id)` 키로 한 번만 보낸다. 모든 판단은 `results/dev.jsonl`(행 단위 `failure_type` 포함), `strategies/<id>/HANDOFF.md`, 목표 상태로만 한다.

## 정의
- **유효 dev**: tier=dev, planned=10, completed=10.
- **B**: 시작 기준. S2=`best/s1-skills`의 dev 성공 수, S3=`best/s1-skills`·`best/s2-verifier` 중 큰 것, S4=전체 l2 best. 유효 dev가 없으면 B=UNKNOWN(target 계산은 B=0), baseline_ref=앞 전략의 가장 최근 ok 실행 커밋, 그것도 없으면 시작 커밋.
- **target**: S1 4, S2 `min(10,max(3,B+1,min(8,B+2)))`, S3 `min(10,max(4,B+1,min(9,B+2)))`, S4 `min(10,B+2)`, S5 3. (S1을 낮게 두어 빨리 S2·S3로 넘긴다; S2·S3는 B가 낮아도 바닥값이 있다.) B=10이면 S2–S4는 보내지 않고 SKIPPED.
- **sec_ep**: `runs/onsite/report.json`의 `sec_per_episode`. Astra를 켠 전략(S3·S4, 그리고 최종 정책이 S3·S4일 때의 freeze_at)은 `sec_ep × 1.5`, h1(S5)은 × 2.2(제한 55 s / 25 s). smoke 시간 = 2·sec_ep·1.2+2분, dev 시간 = 10·sec_ep·1.2+2분.
- **상한** (smoke/dev): S1 5/2, S2 3/2, S3 5/3, S4 2/2, S5 2/1.
- **시각**: 모두 Asia/Seoul(호스트 TZ와 무관). final_eval_end 15:05. final_rows = 20(holdout), full 60이 들어가면 80. freeze_at = min(14:00, 15:05 − final_rows·sec_ep·1.2 − 10분). hard_stop = 14:30.

## P0 전역 (에이전트 상태보다 우선)
- now ≥ hard_stop: 목표 세션 종료, 진행 중 평가 중지, 최종 평가로.
- now ≥ freeze_at: `freeze` steer → 목표가 complete가 되거나 5분이 지나면 세션 종료·진행 중 평가 중지 → conductor 종료, 최종 평가로. S3가 l2 best를 가지면 freeze_at을 S3의 sec_ep로 다시 계산한다(앞당겨지기만 함).
- 진행 중 평가 중지: `harness.run`이 `runs/active_eval.json`에 pid·run_id를 남기고, conductor는 SIGTERM(장부 줄은 남음, status=timeout) → 90초 뒤 SIGKILL → 컨테이너 안 `pkill -f <run_id>`. 전략을 넘길 때(NEXT·BLOCKED·HALT)도 같다.
- `harness.run`은 예상 종료(행 × sec_ep × 1.2 + 2분, S3·S4 ×1.5, S5 ×2.2)가 전략 마감이나 freeze_at을 넘는 smoke/dev를 시작하지 않는다(종료 코드 3, 장부 줄 없음).
- Astra 정산+예약 ≥ $50: 장부가 새 예약을 거절(코드). ≥ $40: `budget_warning` 1회.
- 경로 가드: harness.run이 실행 전에 되돌림(코드).

## P1 목표 상태
TmuxGoalDriver는 `~/.codex/goals_1.sqlite` `thread_goals.status`, ExecResumeDriver는 "프로세스 종료 + HANDOFF.md 존재 → complete, 종료했는데 HANDOFF 없음 → 재개 3회 후 blocked". 두 드라이버 모두 Codex 사용량 한도 문구를 보면 usage_limited → HALT.
- complete → HANDOFF.md의 `outcome` 읽기(P7). 어떤 HANDOFF든 `blocker: l2_env`이고 장부에 S1–S4의 마지막 ok 실행 뒤 infra_fail 행이 1개 이상이면 남은 l2 전략(S2–S4)은 P6에서 SKIPPED, S5 검토(장부 근거 없는 주장은 무시). 아니면 다음 전략.
- blocked → complete+BLOCKED와 같게 처리.
- usage_limited → 새 목표를 만들지 않고 정지, `runs/ALERT` 기록(사람 필요).
- budget_limited → 다음 전략.
- paused → 다음 폴링까지 대기, 2회 연속이면 `resume` steer 1회.
- 목표 행이 안 보임(TUI가 `/goal`을 못 받음) → 3분 뒤 `/goal`을 한 번 더 입력.
- active → P2–P5 감시.

## P2 목표 달성
유효 dev의 successes ≥ target → `handoff`(TARGET_MET). 

## P3 상한·반복 실패
- dev 횟수 = `max_dev` → `handoff`(EXHAUSTED). smoke 횟수 = `max_smoke`이고 남은 시간에 dev가 안 들어가면 → `handoff`(EXHAUSTED).
- 최신 실행의 가장 많은 `failure_type`이 바로 앞 실행과 같고 성공 수가 늘지 않았으면 → `repeated_failure` 1회(실행 쌍마다 한 번). 이것만으로 전략을 끝내지는 않는다(상한·시간이 끝낸다).

## P4 실행 정체
- 평가 중이 아니고 10분간 활동이 없음 → `progress_check` 1회. 그 뒤 5분 더 없으면 `handoff`(STALLED). 활동 = `policy/`·`strategies/<id>/`·`results/dev.jsonl` 변경, 목표 전송, steer 전송, 평가 진행 중. (전략 시작 시점 이전의 파일 시각은 세지 않는다.)
- 평가 중에는 출력이 없다는 것만으로 판단하지 않는다(harness.run이 시간 초과를 처리).

## P5 시간 상자
- 기본 분: S1 45, S2 35, S3 70, S4 30, S5 40. 실제 상자 = max(기본, 15분 + 2·smoke 시간 + dev 시간). 단 S3를 돌릴 수 있으면(관문 G5 통과) S3 몫(15분 + 2·smoke + dev, S3의 sec_ep로, 70분 바닥 없음)을 freeze_at 앞에 남긴다: S1·S2의 마감은 freeze_at − S3 몫을 넘지 않는다.
- 상자 소진 → `handoff`(TIME_LIMIT). 그 전략의 마지막 시각(S1·S2는 freeze_at − S3 몫)까지 10분 + smoke 시간이 안 남으면 목표를 보내지 않고 SKIPPED.

## P6 진입 조건 (안 맞으면 목표를 보내지 않고 장부에 SKIPPED)
- S1: 관문 G2 또는 G3 통과(`policy_path`가 A 또는 B).
- S2: S1 실행 기록 중 벤치가 LIFTED 이상을 기록한 행이 있음(벤치 단계가 없는 옛 행은 trace GRASP 통과). S1에 유효 dev가 있으면 그 최신 것에서 파지 실패 ≥ 2: 벤치가 케이지를 못 벗어난(NONE·LIFTED) 실패 행 수(옛 행은 grasp_miss+grasp_slip+lift_fail).
- S3: S1 또는 S2 기록에 벤치 LIFTED 이상(옛 행은 trace GRASP 통과)이 있음, Astra 관문 G5 통과.
- S4: 물려받을 정책의 dev(앞 전략들의 유효 dev 최고, 첫 달성 실행)에서 approach_miss+grasp_miss+place_off_conveyor ≥ 3이고 이 묶음이 가장 많은 실패(정책 자기 보고 기준. 정책이 실패 유형을 남기지 않으면 S4는 건너뛴다).
- 상속: S2–S4는 앞 전략의 `best/*`(유효 dev 최고)에서 시작한다. 유효 dev가 하나도 없으면 앞 전략의 가장 최근 ok 실행 커밋에서 시작한다(S0만 있는 main으로 돌아가지 않는다).
- S5: S1–S4의 마지막 ok 실행 뒤 infra_fail로 못 돈 l2 행이 서로 다른 행으로 2개 이상(tier 무관), 또는 어떤 전략의 HANDOFF가 `blocker: l2_env`이고 infra_fail 행이 1개 이상. 목표를 보내기 전에 conductor가 h1 사전 점검(`run_benchmark_cell.py --task h1 --prepare_only`)을 하고, 실패하면 SKIPPED + `runs/ALERT`. (실제 h1 에피소드는 S5 에이전트의 첫 smoke(2행)가 처음 돌린다.)
- S6: /goal 전략이 아니다. 공식 Astra 등록 모델은 pilot 20행(= 우리 holdout 행)만 돌 수 있어 Codex가 보면 안 된다. 최종 평가 단계에서 사람이 `harness.queue`(holdout, `--i-am-human`)로 시간 상자 안에서만 돌리고, 끝난 에피소드만 발표 비교에 쓴다.

## P7 인계 확인 (최대 3분)
HANDOFF.md의 첫 ```yaml 블록만 읽는다(아래 자유 서술의 `key:` 줄은 무시). 블록이 없거나 `strategy`·`outcome`이 없으면 conductor가 장부로 만든 블록을 맨 위에 넣고 에이전트가 쓴 글은 그 아래에 남긴다(outcome은 conductor가 내린 판단: TARGET_MET·EXHAUSTED·TIME_LIMIT·STALLED·BLOCKED·USAGE_LIMIT·BUDGET_LIMIT). best_ref 태그가 없으면 UNKNOWN으로 본다. 평가 프로세스가 남아 있으면 중지한다(P0). 어떤 경우에도 best 태그를 지우지 않는다.

## P8 브랜치·재시작
- 전략 시작: 에이전트 경로(`policy/`, `tests/policy/`, `strategies/`)의 커밋 안 된 변경은 버리고, 그 밖의 커밋 안 된 변경은 stash + `runs/ALERT`. `strategy/<id>` = conductor를 띄운 브랜치(하네스·문서, 현장 수정 포함) + baseline_ref(B를 낸 `best/<src>`, S5는 l2 best, 없으면 앞 전략의 가장 최근 ok 실행 커밋, 그것도 없으면 시작 브랜치)의 `policy/`·`tests/policy/` + 끝난 전략과 이 전략의 `strategies/<s>/`(각 `strategy/<s>` 브랜치, 없으면 `origin/strategy/<s>`: 설정·이전 HANDOFF). strategy.toml의 `path`를 관문 결과(A → inproc, B → server)로 고쳐 커밋한 뒤 `start/<id>` 태그. 설정 실패(git 오류)는 SKIPPED + ALERT.
- conductor가 죽었다가 다시 뜨면(같은 날짜의 상태 파일만 인정): `runs/conductor_done.json`의 끝난 전략은 건너뛰고 그 HANDOFF를 브랜치에서 다시 읽는다. `runs/conductor_state.json`의 진행 중 전략은 같은 시작 시각·마감·장부 위치·보낸 steer로 이어서 감시한다(브랜치를 다시 만들지 않는다). Codex 세션이 살아 있으면 다시 붙고, 없으면 진행 중 평가를 멈추고 목표를 다시 보낸다.
- 전환할 때는 진행 중 평가를 먼저 멈추고 그다음 세션을 닫는다(`harness.run`은 SIGTERM·SIGHUP 모두 중지 신호로 받는다).

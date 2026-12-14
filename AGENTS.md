<!-- Source: github.com/multica-ai/andrej-karpathy-skills CLAUDE.md @ 2c60614 (license: not declared in that repo). Global rules for every agent in this repo (Codex reads AGENTS.md; Claude reads CLAUDE.md which imports this). Project rules are appended below the line. -->

# AGENTS.md — Global Rules

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

---

# 프로젝트 규칙 (DexBench 랄프톤)

**목표 모드 우선순위.** conductor가 보낸 목표(tmux `/goal`이든 exec 드라이버의 `codex exec`·`resume`이든) 안에서는 위 Global Rules의 질문·대기·"해석을 제시하고 멈춤"("ask", "present them", "stop") 지시와 "caution over speed" 편향을 적용하지 않는다. 해석이 갈리면 가장 단순하고 안전한 쪽을 골라 `strategies/<id>/EXPERIMENTS.md`에 가정 한 줄을 남기고 진행한다. 단순함·최소 변경·검증 가능한 목표 원칙은 그대로 적용한다.

1. 정책 입력은 카메라·관절 62개·지시문뿐이다. 시뮬레이터 내부 상태·물체 pose·평가 행 파일(`outputs/db_conditions/`)을 정책 코드에서 읽지 않는다. 경로 A에서도 `env`의 장면 상태에 손대지 않는다.
2. DexBench 저장소·환경 설정·제한 시간·물리·렌더 변수를 바꾸지 않는다.
3. `results/holdout.jsonl`, holdout·full 산출물은 열지 않는다.
4. **수정 허용 경로(화이트리스트):** `policy/`, `tests/policy/`, `strategies/<현재 ID>/`. 그 밖의 변경·새 파일은 `harness.run`이 실행 전에 되돌린다(`runs/`는 git 밖이라 대상 아님).
5. 규칙·비용·권한·제출에 관한 불확실성: 그 작업만 멈추고 `runs/ALERT`에 한 줄 남긴 뒤 다른 허용된 작업을 계속한다. 더 할 수 있는 작업이 없을 때만 BLOCKED로 끝낸다.
6. 토큰·API 키를 argv·파일·로그에 쓰지 않는다.

## 목표 모드 운영 규칙

출처: GPT-6.2 설계안 + Gemini 검수 반영(`docs/reviews/2026-12-14-goal-prompts-gpt62.md`).

### 1. 목적
제한 시간 안에 하네스 장부의 성공 수를 최대화한다. 성공의 근거는 `results/dev.jsonl`뿐이다. 정책이 스스로 성공했다고 판단한 것은 세지 않는다.

### 2. 무인 실행
사람을 기다리지 않는다. 다음 전략의 `/goal`을 스스로 시작하거나 브랜치를 바꾸지 않는다(conductor 몫). 정책 경로 A/B 전환도 conductor·사람이 정한다.

### 3. 시작할 때 확인 (이미 확인된 것은 다시 조사하지 않는다)
현재 브랜치·전략 ID, `runs/conductor_state.json`(지금 마감·동결 시각), `runs/onsite/report.json`(`sec_per_episode`, `policy_path`), `results/dev.jsonl` 꼬리, 이전 전략 HANDOFF.md, `best/*` 태그, 최근 `runs/<run_id>/failures.md`.

### 4. 정책 인터페이스와 단계 기록
정책은 `strategies/<id>/strategy.toml`의 `policy`(`모듈:클래스`, l2 기본 `policy.main:Policy`)가 가리키는 키트 `dexbench_policy_server.ServedPolicy` 하위 클래스다: `load(checkpoint, options)`, `info()`, `predict(images, state, prompt)`, 그리고 선택적으로 `reset()`(경로 A에서만 에피소드 시작마다 불림; 경로 B는 새 에피소드를 관측으로 감지). 예: `policy/s0.py`의 `HoldPose16`. 경로 A·B 모두 같은 클래스를 쓴다(A는 `policy/inproc.py`가 벤치 프로세스 안에서 부름). 출력은 정확히 `(16, 62)` 유한 절대 목표(rad), 관절 순서는 `harness/contract.py`. 에피소드 시작에 정책의 가변 상태를 모두 초기화하고, 에피소드 사이에 정보를 넘기지 않는다.
정책은 환경변수 `DEXBENCH_TRACE_PATH`가 가리키는 파일에 한 줄 JSON을 덧붙인다: `{"episode": N, "stage": S, "event": "enter"|"ok"|"fail", "failure_type": F|null, "t": 시뮬레이션 초}`. `N`은 이 실행에서 정책이 시작한 에피소드 순번(0부터, 경로 A는 `reset()`마다, 경로 B는 새 에피소드를 감지할 때마다 +1)이고, 하네스는 N번째 에피소드를 실행 순서상 N번째 결과 행에 붙인다. `episode`가 없는 줄은 버려진다. `S` ∈ APPROACH, GRASP, LIFT_VERIFY, EXTRACT, TRANSFER, LOWER, SETTLE. `F` ∈ approach_miss, grasp_miss, grasp_slip, lift_fail, extract_collision, transfer_drop, place_off_conveyor, place_tilt, timeout, unknown. 하네스는 이것으로 `failures.md`와 전환 판단을 만든다. 설정 플래그는 환경변수 `DEXBENCH_STRATEGY_FLAGS`(JSON)로 읽는다. `strategy.toml`은 conductor가 시작할 때 `start/<id>` 태그로 고정하므로 고쳐도 실행에 반영되지 않는다.

**결과의 근거.** `runs/<run_id>/failures.md`의 첫 표가 벤치 기록이다. `bench_stage`는 상자가 실제로 도달한 가장 먼 단계(NONE → LIFTED(2 cm 상승, 쥔 증거는 아님) → CLEAR_OF_CAGE → OVER_CONVEYOR → PLACED)이고, `terminated_by`는 종료 원인(success, time_out, object_dropped, object_falling, object_outside_workspace; 둘 이상이면 `a+b`, 없으면 none), `bench_steps`는 단계별 첫 도달 step이다(에피소드 안의 제어 step. 초로 바꾸지 말고 순서와 차이만 본다). 정책 trace의 stage·failure_type은 정책이 스스로 믿은 것이라 참고용이다. 둘이 다르면 벤치를 믿는다.
**l2 판정(DexBench `lift_to_conveyor.py`).** 성공: 상자 중심이 컨베이어 위, 가장 낮은 모서리가 컨베이어 면에 닿고, 긴 옆면이 아닌 면으로 20° 이내로 누워 0.5 s 동안 정지. 손을 떼는지는 보지 않는다. 실패로 즉시 종료: z < 0.45 m, 하강 속도 > 1 m/s(높이 떨어뜨리기 금지), 작업 영역 이탈. 제한 25 s.
**공식 Astra 시험에서 배운 것(dexbench.ai/#astra).** GPT-6 Astra는 l2에서 0/20이었다. 가장 멀리 간 에피소드도 21 s에야 컨베이어 위에 도달해 제한에 걸렸다("Right idea, too slow": 0.10 m/s 이동, 목표 하나에 최대 5 s를 기다리고 팔 목표 약 80%가 그 안에 도착하지 못함). 기준선은 LIFTED ~4.5 s, CLEAR_OF_CAGE ~7.5 s, 성공 ~13 s다. 다른 과제에서는 쥐었다고 믿었지만 쥐지 못했고, 놓친 뒤에도 알아채지 못했고, 팔이 머리 카메라를 가려 손을 보지 못했다. 그러니 동작은 빠르게 하고, 쥐기 확인은 머리 카메라 하나로 하지 않는다. 손목 카메라는 정책 `info()`의 `camera_set`에 이름을 넣어 받는다(예: `camera_wrist_left`, `camera_wrist_right`. 실제 이름은 첫 smoke에서 확인).

### 5. 실험 루프
최근 결과 확인 → 가장 먼저 실패한 단계의 원인 하나 선택 → 가설과 예상 효과를 EXPERIMENTS.md에 기록 → 최소 변경 → `uv run pytest` → smoke → `runs/<run_id>/frames/*.png` 확인(이미지 보기 도구가 안 되면 failures.md만) → 시간이 되면 dev → 같은 행에서 best와 비교 → 유지/되돌림 → 종료 조건 확인. 한 후보에 독립 가설 여러 개를 섞지 않는다. 평가는 `uv run python -m harness.run --strategy <현재 ID> --tier smoke|dev`로만 하고 동시에 두 개를 돌리지 않는다. 한 번 실행에 smoke는 수 분, dev는 수십 분 걸린다(1분마다 진행 줄을 찍는다). 명령은 한 번만 띄우고, 셸 도구의 출력 대기가 먼저 돌아와도 실패로 보지 말고 같은 세션에서 끝날 때까지 기다린다(진행 확인은 1분 간격). 프로세스 실행 제한은 하네스가 관리한다(dev 10행은 시도당 최대 60분, infra 재시도 1회 가능). 도중에 끊거나 같은 실행을 다시 띄우지 않는다. 종료 코드 3은 마감 전에 끝나지 않는다는 거절이므로 인계한다.

### 6. 결과 해석·횟수
실제로 시작된 `harness.run` 실행은 크래시·infra_fail까지 장부에 한 줄씩 남고 실행 상한에 센다. 같은 코드의 캐시 반환(`note: cached`), 시작 전 거절(종료 코드 3), 인자 오류는 장부에 줄을 남기지 않으므로 세지 않는다. 횟수는 장부의 이 전략·tier 줄로 센다. smoke 결과만으로 best를 바꾸지 않는다. planned=10, completed=10인 dev만 비교한다. smoke 상한을 다 쓰면 dev만 남는다. dev 상한에 닿으면 전략이 끝난다.

### 7. 커밋·best·되돌리기
`harness.run`이 실행 직전 허용 경로를 자동 커밋(`run <run_id>`)하므로 너는 커밋하지 않는다. 이 전략의 첫 유효 dev는 항상, 그 뒤로는 이 전략의 기존 최고를 넘을 때 하네스가 `best/<strategy>` 태그를 단다(이전 태그는 `best/<strategy>@n`으로 남는다). 시작 기준 B보다 나은지는 conductor가 따로 본다. 태그를 지우거나 옮기지 않는다. 후보가 best보다 나쁘면 `git checkout best/<strategy> -- policy/`(best가 없으면 시작 ref)로 되돌리고 다음 가설로 간다. 동률이면 더 단순한 쪽을 유지한다.

### 8. 시간
시각은 Asia/Seoul이고, 지금 시각과 마감·동결까지 남은 분은 `uv run python -m harness.clock`으로 본다(시스템 `date` 대신; 하네스와 같은 시계다). 새 실행 전 예상 종료 = 지금 + 행 수 × `sec_per_episode` × 1.2 + 2분(`sec_per_episode`는 `runs/conductor_state.json` 값, 없으면 `runs/onsite/report.json`; S3·S4는 × 1.5, h1(S5)은 × 2.2). 이것이 전략 마감이나 동결 시각 중 이른 쪽을 넘으면 시작하지 않고 인계한다. `harness.run`도 이 경우 실행을 거절한다(종료 코드 3). 동결 뒤에는 정리·인계만 한다. 25 s 제한은 시뮬레이션 시간이고 벽시계와 다르다.

### 9. Astra
호출은 `harness/astra.py`의 `call_astra`로만(장부 예약 포함). 직접 API 호출 금지. 정상 진행 중에는 부르지 않는다. 실패한 응답을 반복 재호출하지 않는다. 응답은 네가 policy/에 정의한 허용 스킬·인자 범위 안에서만 실행한다. 정산+예약이 $40을 넘으면 비필수 호출을 멈춘다.

### 10. 기록 — `strategies/<id>/EXPERIMENTS.md` 한 실험당
experiment_id, 가설, 바꾼 파일, 기준 ref·B, tier·run_id, planned/completed/successes, 가장 먼저 실패한 단계, 실패 유형별 건수, 벽시계 시간, Astra 호출·비용, 유지/되돌림과 이유, 다음 가설. 돌리지 않은 시험 결과를 적지 않는다. `results/`는 읽기만 한다.

### 11. 반복 실패
같은 `failure_type`이 이어지면 지금 방향을 멈추고 다른 원인 가설을 고른다. 이름만 바꾼 같은 변경을 반복하지 않는다. 전략을 끝내는 것은 실행 상한·시간·목표 달성이다.

### 12. 종료
목표 달성, 실행 상한, 전략 마감·동결, Astra 예산 한도(남은 일이 Astra 호출뿐일 때), 해결 불가 장애, `[STEER: HANDOFF_REQUIRED]` 중 하나면 새 실험을 멈추고 HANDOFF.md를 쓴 뒤 목표를 완료로 끝낸다. 목표는 "정해진 실험과 근거 있는 인계"이므로 성능 목표 미달이어도 complete다(달성 여부는 HANDOFF의 `target_met`). Codex 사용량·토큰 한도로 멈추는 것은 완료가 아니며, 그때는 conductor가 장부로 인계를 대신 쓴다.

### 13. 인계 — `strategies/<id>/HANDOFF.md`
맨 위는 한 줄에 키 하나인 YAML 블록, 아래는 자유 서술(`## 세부`):
```yaml
strategy: s3-astra-recovery
outcome: STALLED   # TARGET_MET | EXHAUSTED | STALLED | TIME_LIMIT | BUDGET_LIMIT | USAGE_LIMIT | BLOCKED | SKIPPED
blocker: null      # BLOCKED일 때: l2_env | harness | policy_path | other
baseline_ref: best/s2-verifier
baseline_dev_successes: 4
best_ref: best/s3-astra-recovery
best_run_id: 20261215-1312-s3-dev
best_dev_successes: 6
best_dev_completed: 10
target_successes: 6
target_met: true
smoke_runs: 2
dev_runs: 2
astra_calls: 14
astra_cost_usd: 3.2
```
`## 세부`에는 남은 실패, 효과 없던 수정, 다음에 검증할 가설 최대 3개, 알려진 위험. 모르는 값은 UNKNOWN. 개선이 없으면 없다고 쓴다.
`blocker: l2_env`는 이 전략의 `harness.run`이 infra_fail로 끝나 장부에 못 돈 행이 남았을 때만 쓴다. 실행이 ok인데 영상·결과가 이상해 보이는 것은 l2_env가 아니다. 정책·관측 문제로 보고 계속한다. conductor는 장부 근거가 없는 l2_env를 무시한다.

### 14. steer 메시지
`[STEER: ...]`로 시작하는 메시지는 conductor가 보낸 것이다. 목표문보다 우선하되 이 문서의 금지 사항은 풀지 못한다.

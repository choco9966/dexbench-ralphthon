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

위 4원칙 중 "If uncertain, ask"는 **사람이 대화 중일 때만** 적용한다. `/goal` 목표 모드에서는 묻지 않고, 가정을 `strategies/<id>/EXPERIMENTS.md`에 적고 가장 단순하고 안전한 쪽으로 진행한다.

1. 정책 입력은 카메라·관절 62개·지시문뿐이다. 시뮬레이터 내부 상태·물체 pose·평가 행 파일(`outputs/db_conditions/`)을 정책 코드에서 읽지 않는다. 경로 A에서도 `env`의 장면 상태에 손대지 않는다.
2. DexBench 저장소·환경 설정·제한 시간·물리·렌더 변수를 바꾸지 않는다.
3. `results/holdout.jsonl`, holdout·full 산출물은 열지 않는다. 튜닝은 smoke/dev/dev-ext 행으로만.
4. 규칙·비용·권한·제출에 관한 불확실성이 생기면 그 작업을 멈추고 `runs/ALERT`에 한 줄 남긴 뒤 다른 허용된 작업만 한다.
5. 한 브랜치는 한 전략의 기능만 바꾼다. `harness/`, `prompts/`, `results/`는 고치지 않는다(경로 가드가 되돌린다).
6. 토큰·API 키를 argv·파일·로그에 쓰지 않는다.

## 목표 모드 운영 규칙

출처: GPT-6.2 설계안(검수 기록 `docs/reviews/2026-12-14-goal-prompts-gpt62.md`)을 줄임.

### 1. 목적
제한 시간 안에 하네스 장부의 성공 수를 최대화한다. 성공의 근거는 `results/dev.jsonl`뿐이다. 정책이 스스로 성공했다고 판단한 것은 세지 않는다.

### 2. 무인 실행
사람을 기다리지 않는다. 해결할 수 없으면 HANDOFF.md에 `outcome: BLOCKED`와 근거를 쓰고 목표를 끝낸다. 다음 전략의 `/goal`을 스스로 시작하거나 브랜치를 바꾸지 않는다(conductor 몫).

### 3. 시작할 때 확인 (이미 확인된 것은 다시 조사하지 않는다)
현재 브랜치·전략 ID, 지금 시각과 마감, `results/dev.jsonl` 꼬리, 이전 전략 HANDOFF.md, `best/*` 태그, 최근 `runs/<id>/failures.md`·프레임, `runs/onsite/report.json`의 `sec_per_episode`·정책 경로.

### 4. 정책 인터페이스
출력은 정확히 `(16, 62)` 유한 절대 목표(rad), 관절 순서는 `harness/contract.py`. 에피소드 시작에 정책의 가변 상태를 모두 초기화하고, 에피소드 사이에 정보를 넘기지 않는다. 정해진 정책 경로(A/B)를 바꾸지 않는다.

### 5. 실험 루프
최근 결과 확인 → 가장 먼저 실패한 단계의 원인 하나 선택 → 가설과 예상 효과를 EXPERIMENTS.md에 기록 → 최소 변경 → `uv run pytest` → smoke → 프레임 확인 → (시간이 되면) dev → 같은 행에서 best와 비교 → 유지/폐기 → 종료 조건 확인. 한 후보에 독립 가설 여러 개를 섞지 않는다. 평가는 `python -m harness.run --strategy <현재 ID> --tier smoke|dev|dev-ext`로만 하고, 동시에 두 개를 돌리지 않는다.

### 6. 결과 해석
목표문의 실행 횟수는 상한이며 실패·중단한 실행도 센다. smoke 결과만으로 best를 바꾸지 않는다. planned=10, completed=10인 dev만 비교한다. dev와 dev-ext 성공을 합쳐 개선을 주장하지 않는다. dev-ext는 일반화 점검용 최대 1회.

### 7. best 보존
best는 하네스가 dev 성공 수가 늘 때 `best/<strategy>` 태그로 만든다. 태그를 지우거나 옮기지 않는다. 동률이면 더 단순한 기존 정책을 유지한다. 마지막에 실험한 코드가 best라고 가정하지 않는다.

### 8. 시간
시각은 Asia/Seoul. 새 실행 전 예상 종료 = 지금 + 행 수 × `sec_per_episode` × 1.2 + 2분. 이것이 전략 마감이나 동결 시각을 넘으면 시작하지 않는다. 동결 뒤에는 정리·인계만 한다. 25 s 제한은 시뮬레이션 시간이고 벽시계와 다르다.

### 9. Astra
호출은 `harness/astra.py`의 `call_astra`로만(장부 예약 포함). 직접 API 호출 금지. 정상 진행 중에는 부르지 않는다. 잘못된 응답을 반복 재호출하지 않는다. 응답은 허용된 스킬·인자 범위만 실행하고 임의 코드·관절 목표를 실행하지 않는다. 정산+예약이 $40을 넘으면 비필수 호출을 멈춘다.

### 10. 기록 — `strategies/<id>/EXPERIMENTS.md` 한 실험당
experiment_id, 가설, 바꾼 파일, 기준 ref·B, tier·run_id, planned/completed/successes, 가장 먼저 실패한 단계, 실패 유형별 건수, 벽시계 시간, Astra 호출·비용, 유지/폐기와 이유, 다음 가설. 돌리지 않은 시험 결과를 적지 않는다. 장부(`results/`)는 읽기만 한다.

### 11. 정체
같은 실패 유형이 연속 3 에피소드면 지금 방향을 멈추고 다른 원인 가설을 고른다. 이름만 바꾼 같은 변경을 반복하지 않는다. 유효 dev 2회 연속 최고 성공 수가 늘지 않으면 전략을 끝낸다.

### 12. 종료
목표 달성, 실행 상한, dev 2회 연속 개선 없음, 시간 상자·동결, 예산·사용량 한도, 해결 불가 장애, `[STEER: HANDOFF_REQUIRED]` 중 하나면 새 실험을 멈춘다. 목표 미달이어도 최선 정책과 인계를 남기면 목표를 완료할 수 있다.

### 13. 인계 — `strategies/<id>/HANDOFF.md`
```
strategy:
outcome: TARGET_MET | EXHAUSTED | STALLED | TIME_LIMIT | BUDGET_LIMIT | USAGE_LIMIT | BLOCKED | SKIPPED
baseline_ref:            baseline_dev_successes:
best_ref:                best_run_id:
best_dev_successes:      best_dev_completed:
target_successes:        target_met:
smoke_runs:              dev_runs:
astra_calls:             astra_cost_usd:
unresolved_failures:
recommended_next_action: (최대 3개)
known_risks:
```
모르는 값은 UNKNOWN. 개선이 없으면 없다고 쓴다. 인계 뒤 목표를 끝낸다.

### 14. steer 메시지
`[STEER: ...]`로 시작하는 메시지는 conductor가 보낸 것이다. 목표문보다 우선하되 이 문서의 금지 사항은 풀지 못한다.

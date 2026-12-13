## 1) Codex가 헷갈리거나 멈추거나 규칙을 어길 지점 상위 8개

1. **S2~S5 목표문에 "목표 미달 종료" 조건 누락 → `/goal` 무한 루프 또는 실행 상한 위반**
   - **근거 인용**: `prompts/goals/s2-verifier.md` 등 4개 파일은 `"목표는 같은 dev 10행에서 completed=10, successes>={{target}}이다."`만 적고, `s1-skills.md`에 있는 `"목표 달성, 실행 상한, 또는 AGENTS.md 공통 중단 조건에 닿으면 멈추고 ... 목표 미달이어도 최선 정책을 남기고 끝내라."`가 빠져 있음. Codex `/goal` 완료 판정기가 목표문 텍스트만 보고 미달 상태를 미완료로 간주해 재시도할 위험이 큼.
   - **고칠 문장**: S2~S5 목표문 끝부분에 공통 추가 — `"완료 조건은 (1) completed=10, successes>={{target}} 달성 또는 (2) 실행 상한·정체·시간·예산 등 AGENTS.md 12절 중단 조건 도달 후 strategies/<id>/HANDOFF.md 작성이다. 목표 미달이어도 최선 정책과 HANDOFF.md를 남기면 목표를 완료(complete)하고 즉시 종료하라."`

2. **경로 가드가 문서에는 블랙리스트, 구현은 화이트리스트 → `runs/ALERT`·`policy_trace.jsonl`·테스트 파일 증발**
   - **근거 인용**: `AGENTS.md` 프로젝트 규칙 4항 `"runs/ALERT에 한 줄 남긴 뒤 다른 허용된 작업만 한다."`, 5항 `"harness/, prompts/, results/는 고치지 않는다(경로 가드가 되돌린다)."`, `s1-skills.md` `"에피소드마다 도달 단계를 policy_trace.jsonl에 남겨라."`, 계획 T7 `"revert_outside(repo: Path, allowed: tuple[str, ...])"`.
   - **고칠 문장**: `AGENTS.md` 프로젝트 규칙 5항을 화이트리스트로 명시 — `"수정·생성 허용 경로는 policy/, tests/policy/, strategies/<현재 ID>/, runs/ALERT뿐이다. 그 외 경로의 모든 변경·새 파일은 harness.run 실행 전 경로 가드가 되돌린다. policy_trace.jsonl은 하네스가 지정한 출력 디렉토리(환경변수/인자)에만 기록하고 레포 루트에 쓰지 않는다."`

3. **`AGENTS.md` 상단(Karpathy Global Rules)의 중단·질문 지시 잔존 → 무인 모드 정지**
   - **근거 인용**: `AGENTS.md` 1원칙 `"If multiple interpretations exist, present them - don't pick silently."`, `"If something is unclear, stop. Name what's confusing. Ask."` vs 프로젝트 규칙 `"위 4원칙 중 'If uncertain, ask'는 사람이 대화 중일 때만 적용한다."` (`"If uncertain, ask"` 한 문구만 예외 처리해 나머지 중단·질문 규칙이 살아 있음.)
   - **고칠 문장**: 프로젝트 규칙 도입부 — `"목표 모드(/goal)에서는 상단 Global Rules의 모든 질문·대기·제시 후 중단 지시('ask', 'present them', 'stop')와 'caution over speed' 편향을 비활성화한다. 해석이 갈리면 가장 단순하고 안전한 쪽을 직접 선택해 strategies/<id>/EXPERIMENTS.md에 가정 1줄로 남기고 진행한다."`

4. **전략 상속(`{{baseline_ref}}`)·공유 `policy/` 기능 분리·"이전 정책 유지"의 Git/코드 절차 불명확**
   - **근거 인용**: `s2-verifier.md` `"{{baseline_ref}}의 정책(dev 성공 B={{B}})을 상속해 ... 검증기로 성공 수가 줄면 이전 정책을 유지하라."`, `AGENTS.md` 2절 `"브랜치를 바꾸지 않는다"`, 7절 `"best는 하네스가 dev 성공 수가 늘 때 best/<strategy> 태그로 만든다. 태그를 지우거나 옮기지 않는다."`, 계획 3절 `"동결된 같은 커밋에서 설정만 바꿔 같은 행으로 잰다."` (이미 체크아웃된 상태인지, 기능 플래그 파일이 어디인지, 성능 하락 시 `git checkout`으로 원복할지 불명확.)
   - **고칠 문장**: `AGENTS.md` 7절·목표문에 추가 — `"conductor가 {{baseline_ref}}에서 현재 전략 브랜치를 이미 체크아웃해 두었으므로 git checkout/merge로 브랜치를 옮기지 마라. 새 기능은 policy/의 설정 플래그(예: strategies/<id>/config.toml)로 켜고 끌 수 있게 추가해 기존 기능의 단독 실행을 깨지 마라. 후보가 기존 best를 넘지 못하면 워킹트리의 실패한 코드 변경을 되돌리고(git checkout -- policy/) HANDOFF.md의 best_ref에는 마지막 유효 best 태그(개선 없으면 {{baseline_ref}})를 적어라."`

5. **시간 계산(AGENTS.md 8절)에 필요한 "전략 마감·동결 시각" 전달 경로 부재**
   - **근거 인용**: `AGENTS.md` 3절 `"시작할 때 확인: ... 지금 시각과 마감"`, 8절 `"새 실행 전 예상 종료 = 지금 + 행 수 × sec_per_episode × 1.2 + 2분. 이것이 전략 마감이나 동결 시각을 넘으면 시작하지 않는다."` (6개 목표문 어디에도 전략 마감 시각·동결 시각 변수가 없어 첫 실행 전 Codex가 판정 불가.)
   - **고칠 문장**: 모든 목표문과 `AGENTS.md` 3절에 추가 — `"전략 마감은 {{deadline_kst}}, 정책 동결 시각은 {{freeze_at_kst}}이다(실시간 갱신값은 runs/conductor_state.json에서 확인). 새 실행 전 예상 종료가 둘 중 이른 시각을 넘으면 실행하지 않고 인계한다."`

6. **`handoff.md`의 잘못된 절 번호 참조(`14절` 오기) 및 `HANDOFF.md` 비표준 양식**
   - **근거 인용**: `prompts/steers/handoff.md` `"strategies/{{strategy}}/HANDOFF.md를 AGENTS.md 14절 형식으로 완성하라"` (실제 인계 양식은 `AGENTS.md` **13절**이며, 14절은 `steer 메시지`임.) 또한 13절 양식은 `baseline_ref:            baseline_dev_successes:`처럼 한 줄에 키 2개가 붙어 있어 YAML 파싱 불가, `handoff.md`와 S1~S6의 추가 요구 항목도 13절과 불일치.
   - **고칠 문장**: `handoff.md`에서 `"AGENTS.md 14절 형식"` → `"AGENTS.md 13절 형식(YAML 프론트매터 1줄 1키 + 하단 자유 서술 본문)"`으로 수정하고, `AGENTS.md` 13절 양식을 한 줄 한 키의 유효 YAML 블록과 선택 섹션(`## 세부 분석`)으로 분리.

7. **`uv run pytest`와 `python -m harness.run` 실행 환경 불일치**
   - **근거 인용**: `AGENTS.md` 5절 `"최소 변경 → uv run pytest → smoke ... 평가는 python -m harness.run --strategy <현재 ID> --tier smoke|dev|dev-ext로만 하고"` (macOS 셸에서 `python`이 없거나 가상환경 밖 인터프리터를 가리켜 실패할 수 있음.)
   - **고칠 문장**: `AGENTS.md` 5절 및 S1~S6 목표문 전체에서 `"python -m harness.run"` → `"uv run python -m harness.run"`으로 통일.

8. **`repeated_failure` steer의 "연속 3회" 정의 불명확 + "smoke 1회 확인" 지시와 `max_smoke` 상한 충돌**
   - **근거 인용**: `prompts/steers/repeated_failure.md` `"같은 실패 유형 {{failure_type}}(단계 {{stage}})이 연속 3회 나왔다. ... 다른 원인 가설 하나를 골라 smoke 최대 1회로 확인하라."` vs `STRATEGY_TRANSITION.md` P3 `"전략별 실행 상한(strategy.toml max_smoke, max_dev) 도달 → handoff(EXHAUSTED)."` (단일 dev 10행 내 3에피소드 연속인지 3회 실험 연속인지 불명확하고, 이미 `max_smoke`를 다 쓴 뒤 steer가 오면 상한 위반과 steer 이행이 충돌.)
   - **고칠 문장**: `repeated_failure.md` — `"최근 실행 로그 기준 연속 3에피소드에서 같은 실패 유형 {{failure_type}}(단계 {{stage}})이 발생했다. 남은 smoke 상한(max_smoke)이 1회 이상이면 다른 원인 가설 1개를 smoke 1회로 검증하고, 남은 smoke 상한이 없거나 새 가설이 없으면 즉시 outcome=STALLED로 인계하라."`

---

## 2) 목표문·전환 규칙·AGENTS 규칙 사이 모순

1. **`--tier dev-ext` 허용 여부 모순**: `AGENTS.md` 5·6절은 `--tier smoke|dev|dev-ext`(일반화 점검 최대 1회)를 허용하지만, S1~S5 목표문은 모두 `--tier smoke|dev 로만`으로 제한하고 `STRATEGY_TRANSITION.md` P3·`HANDOFF.md`에도 `dev-ext` 상한·기록 항목이 없음.
2. **S6 완료 조건·목표치·`best` 태그 3중 모순**:
   - `s6-official-astra-diag.md`는 `completed=2`, `성공 수 0–2 그대로 보고`가 완료 조건이며 `{{target}}`이 없으나, 계획 T7 `target_for`는 `S6 = 2`를 반환함. `STRATEGY_TRANSITION.md` P2가 `successes >= target(2)`까지 적용하면 실패 진단 목적인 S6은 완료 판정이 안 남.
   - `s6`는 dev를 실행하지 않으므로 `maybe_tag_best`(유효 dev 전용)가 `best/s6-official-astra-diag` 태그를 만들지 못하는데, `STRATEGY_TRANSITION.md` P7(인계 확인)은 예외 없이 `best ref 존재`를 요구함.
   - `s6`는 `"코드를 고치지 말고"` 바로 smoke를 실행하지만, `AGENTS.md` 5절 루프는 `"최소 변경 → uv run pytest → smoke"`를 전제함.
3. **S4·S5 진입 조건의 conductor(P6) vs 목표문 불일치**:
   - **S4**: P6는 `위치 오차 실패 ≥ 3`이면 목표를 투입하지만, `s4-perception.md`는 `"주된 실패가 파지력·IK·시간 초과면 outcome=SKIPPED"`라고 규정. 위치 오차 3건·파지력 5건이면 conductor는 진입시키고 Codex는 즉시 SKIPPED로 종료함.
   - **S5**: P6는 `l2 infra_fail ≥ 2(서로 다른 행)`(tier 무관)이지만, `s5-h1-planb.md`는 `"서로 다른 smoke 행에서 ... 2회 이상"`으로 한정함.
4. **S5(`--task h1`)와 `AGENTS.md`의 단일 명령·단일 장부 규칙 모순**: `s5-h1-planb.md`는 `--task h1` 플래그를 쓰고 `"l2와 h1의 결과·best를 섞지 마라"`고 지시하지만, `AGENTS.md` 5절은 `--strategy ... --tier ...로만` 실행하라고 하고 1절은 `"성공의 근거는 results/dev.jsonl뿐"`이라고 단일 장부만 규정함(게다가 Codex는 장부를 쓰지도 best 태그를 만들지도 못함).
5. **실행 상한(`max_smoke`, `max_dev`) 도달 조건 모순**: `STRATEGY_TRANSITION.md` P3는 `"전략별 실행 상한(strategy.toml max_smoke, max_dev) 도달 → handoff(EXHAUSTED)"`라고만 적음. OR 조건이면 `max_smoke`만 먼저 다 썼을 때 dev를 한 번도 못 돌리고 종료되고, AND 조건이면 `max_dev` 소진 뒤 의미 없는 smoke가 남아 종료되지 않음.
6. **`repeated_failure` 후속 종료 기준 모순**: `repeated_failure.md`는 `"smoke 최대 1회로 확인 ... 개선 근거가 없으면 outcome=STALLED로 인계"`라고 하지만, `STRATEGY_TRANSITION.md` P3는 `"그 뒤 dev 1회에서도 개선 없으면 handoff"`라고 규정함. 또한 `AGENTS.md` 6절(`smoke 결과만으로 best를 바꾸지 않는다`)과도 긴장 관계.
7. **`BLOCKED` 종료 상태와 `runs/ALERT` 처리 모순**:
   - `AGENTS.md` 프로젝트 규칙 4항은 규칙·비용·권한 불확실성 시 `runs/ALERT` 기록 후 **다른 허용 작업 계속**, 목표 모드 2절은 해결 불가 시 `outcome: BLOCKED`로 **목표 종료**.
   - `AGENTS.md` 2절은 `HANDOFF.md`에 `outcome: BLOCKED`를 쓰고 목표를 끝내라 하지만, `STRATEGY_TRANSITION.md` P1은 `thread_goals.status`가 `blocked`일 때만 l2 후속 전략 생략 분기를 타고 `complete`면 다음 전략으로 진행함(HANDOFF의 `outcome: BLOCKED`를 P1이 보지 않음).
8. **Astra $40 경고 후 행동과 S6 진입 조건 모순**: `budget_warning.md`는 $40 초과 시 `"비필수·비교용 Astra 호출을 멈추고 ... 에피소드당 최대 1회로 줄여라"`고 지시하나, `STRATEGY_TRANSITION.md` P6의 S6(비교용 Astra) 진입 조건에는 `$40 미만` 기준 없이 `"예산 여유"`만 있고, `s3-astra-recovery.md`는 `"에피소드당 Astra 호출 최대 2회"`로 고정되어 있음.
9. **정책 경로(A/B) 변경 금지 vs 12:30 플랜 B 전환 모순**: `AGENTS.md` 4절은 `"정해진 정책 경로(A/B)를 바꾸지 않는다"`지만, 계획 3절은 `"플랜 B 판단(12:30): ... IK 경로 자체가 안 되면 경로 A↔B 전환"`을 제시하고 전환 규칙(P0~P7)에는 이 경로 전환이 없음.
10. **실패 분석 파일 경로 표기 불일치**: `AGENTS.md` 3절은 `runs/<id>/failures.md`(같은 문서 10·13절에서 `<id>`는 전략 ID), `s4-perception.md`·`dev_result.md`는 `runs/<run_id>/failures.md`.

---

## 3) 숫자(상한·target 식·시간 상자)가 서로 안 맞는 곳

1. **T7 `target_for` 수식과 단위 테스트 기댓값 불일치**:
   - 수식: S3 = `min(10, max(B+1, min(9, B+2)))`
   - `B = 8` 대입 결과: `min(10, max(9, min(9, 10))) = 9`.
   - T7 테스트 명세: `B=8 → S2 9, S3 10` → 수식(9)과 테스트(10)가 맞지 않아 테스트 실패.
2. **`B = None`일 때 `target_for` 목표치 역전 + `B = 10` 경계값**:
   - `B = 4`이면 S2 목표 `6`, S3 목표 `6`인데, `B = None`(유효 dev 기록 없음)이면 S2 **`8`**, S3 **`9`**로 기준이 있는 경우나 S1 목표(`6`)보다 오히려 더 높은 목표가 부여됨.
   - `B = 10`일 때 S2·S3·S4 모두 `10`을 반환해 개선 없이 이미 `successes >= target`가 됨.
3. **시간 상자 합계 불일치(계획 3절 vs `STRATEGY_TRANSITION.md` P5) 및 전체 일정 초과**:
   - 계획 3절: `S1 40 + S2 35 + S3 70 + S4/S5/S6 조건부 30 + 정리 20 = 195분` (10:45~14:00 = 정확히 195분으로 전략 전환·인계 P7 최대 3분 × 4~6회 = 12~18분 미반영).
   - `STRATEGY_TRANSITION.md` P5: `S4 20 + S5 30 + S6 10 = 60분`(계획 3절의 30분과 2배 차이). S1~S6 합계 `205분`(정리 20분 제외)으로 10:45~14:00(195분)을 초과.
4. **에피소드당 2분(계획 3절 가정) 기준, 시간 상자 내 실행 상한 소화 불가**:
   - `AGENTS.md` 8절 공식 적용 시 `smoke(2행) = 2×2×1.2+2 = 6.8분`, `dev(10행) = 10×2×1.2+2 = 26분`.
   - **S4 (`time_box_min = 20`)**: dev 1회(26분) > 전체 시간 상자(20분) → **dev 1회도 시작 불가** (`sec_per_episode ≤ 1.5분`이어야 코드 수정 시간 0분 기준 dev 1회 겨우 가능).
   - **S1 (`40분`, smoke 3 + dev 2)**: 평가만 `72.4분`. dev 1회+smoke 1회=32.8분으로 구현 시간 7.2분뿐.
   - **S2 (`35분`, smoke 2 + dev 2)**: 평가만 `65.6분`.
   - **S5 (`30분`, smoke 2 + dev 1)**: 평가만 `39.6분`(h1 구현 시간 제외하고도 초과).
5. **S6 시간 상자(`10분`) vs S6 진입 조건(`남은 시간 ≥ 15분`) 불일치**:
   - P5는 `S6 = 10분`, P6는 `남은 시간 ≥ 15분`. 또한 Astra 에피소드당 4분이면 2행 예상 시간 `2×4×1.2+2 = 11.6분`으로 10분 상자에서 실행 자체가 차단됨.
6. **최종 평가 마감 시각 3중 불일치 (`14:30` vs `15:05` vs `15:30`)**:
   - 계획 3절: `"14:00 이후 90분"` (= **15:30**)이라고 해놓고 바로 다음 줄의 `freeze_at` 식은 `final_eval_end = 15:05`를 사용.
   - `STRATEGY_TRANSITION.md` P0: `hard_stop(14:30)`만 명시하고 `freeze_at` 식의 `final_eval_end`·`final_rows` 구체값이 빠져 있음.
7. **S1·S2·S4(`max_dev = 2`) 및 S5(`max_dev = 1`) vs "유효 dev 2회 연속 개선 없음(STALLED)"**:
   - 기준 `B` 대비 2회 연속으로 세면 S1(`B` 없음)·S5(`max_dev=1`) 기준이 불명확하고, 전략 내 1회차 dev 대비 2회 연속으로 세면 `max_dev=2`인 S1·S2·S4에서 발동 불가능한 조건이 됨.
8. **목표문 길이 하한 미달**: `GOAL_WRITING_RULES.md` 1항은 `500–900자`를 규정하지만 `s6-official-astra-diag.md`는 약 440~450자로 500자 미만(T7 테스트는 1,200자 상한만 검사).

---

## 4) 빠진 것

1. **Git 커밋·원복 규칙**: Codex가 직접 `git commit`을 할지 하네스(`maybe_tag_best`)만 커밋할지, 실험 폐기·성능 하락·`FREEZE_NOW` 시 수정한 코드를 `git checkout`으로 원복할지 절차가 없음.
2. **경로 가드(`revert_outside`)의 정확한 허용 경로(화이트리스트) 목록**: `policy/`, `strategies/<id>/` 외에 `tests/`, `runs/ALERT`, `policy_trace.jsonl`의 허용 여부가 없음.
3. **정책 엔트리포인트·전략별 기능 플래그 스키마·h1 파일 위치**: 하네스가 호출하는 정책 진입점 경로/인터페이스, 전략 기능을 켜고 끄는 설정 파일 경로와 키 형식, S5(h1) 정책을 l2 코드와 분리해 배치할 경로가 없음.
4. **`policy_trace.jsonl` 저장 경로·JSON 스키마 및 실패 유형 고정 열거형**: 하네스가 실패 유형을 기계 집계(예: S4의 `위치 오차 실패 ≥ 3`, P3의 `같은 실패 유형 연속 3회`)하려면 정책이 남겨야 할 단계명·실패 유형 문자열 목록과 파일 경로 정의가 필요하나 빠져 있음.
5. **프레임 확인 경로 및 도구/폴백 방법**: 여러 문서가 "프레임 확인"을 지시하지만, 프레임 파일 저장 경로(`runs/<run_id>/...`), Codex CLI에서 이미지를 여는 방법, 이미지 열람 불가 시 대체 수단이 없음.
6. **S1 경로 B 구현 지시**: `s1-skills.md`는 경로 A(공식 Pink 팔 IK 재사용)만 적혀 있고, 현장에서 경로 B로 결정됐을 때 구현해야 할 방식이 없음.
7. **`harness/astra.py`의 `call_astra` 인터페이스와 허용 복구 스킬·인자 명세**: S3에서 사용할 함수 시그니처, 반환/오류(타임아웃·예약 거절) 규격, 허용 복구 스킬 목록과 인자 범위가 정의된 파일 경로가 없음.
8. **장부(`results/dev.jsonl`) 스키마 및 smoke·dev-ext·h1·크래시 실행 기록 규칙**: smoke/dev-ext/h1이 모두 `results/dev.jsonl`에 기록되는지, `harness.run` 비정상 종료(예외·OOM) 시 장부에 남아 실행 상한에 자동 집계되는지 기준이 없음.
9. **`B = None`일 때의 `{{baseline_ref}}`·`{{B}}` 렌더 값 및 S1→S2 dev 미존재 시 인계 기준**: S1이 smoke 파지만 통과하고 유효 dev가 없어 `best/s1-skills` 태그가 없을 때 S2의 `{{baseline_ref}}`와 `{{B}}`에 무엇을 채울지 누락.
10. **Codex `/goal` 종료 상태 매핑(`HANDOFF.md` `outcome` ↔ `thread_goals.status`)**: Codex가 `BLOCKED`를 선언할 때 `thread_goals.status`를 `blocked`로 만들 방법, 또는 conductor P1이 `complete` 후에도 `HANDOFF.md`의 `outcome: BLOCKED`를 읽어 l2 후속 전략을 생략하도록 하는 규칙이 없음.
11. **`ExecResumeDriver` 폴백 시 conductor 상태 감지 방법**: T7에서 `TmuxGoalDriver`가 실패해 `codex exec` 기반 `ExecResumeDriver`로 전환할 경우 `thread_goals` SQLite 행이 생기지 않거나 형식이 다를 수 있는데, 그때 P1(`GoalStore.status`)을 대체할 상태 판정 로직이 없음.
12. **`runs/onsite/report.json` 스키마 및 `dev_result.md`의 `{{delta}}`/`{{best_successes}}` 기준 정의**: `report.json`에서 정책 경로와 `sec_per_episode`를 읽는 정확한 키 이름, 그리고 `dev_result.md`의 `best_successes`·`delta`가 전략 내 최고 기준인지 시작 기준 `B` 대비인지 명시가 없음.<!-- GOAL_COMPLETE -->

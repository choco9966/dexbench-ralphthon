# T4–T7 코드 검수 (2026-12-14)

대상: `harness/queue.py`, `budget.py`, `astra.py`, `frames.py`, `conductor.py`, `guard.tag_best`, `run.py`의 best 태그. 검수자 두 명에게 따로 맡겼다.
- 새 Claude 검수 에이전트(읽기 전용): 재현 스크립트로 1·2·7번을 확인. 15건.
- Gemini(agy, plan 모드, 코드 본문 인라인): 15건. 원문은 `2026-12-14-t4-t7-code-review-gemini.md`.

반영은 브랜치 `harness/t4-t7-review-fixes`. 고친 항목마다 회귀 시험을 붙였고, `uv run pytest` 결과는 114 passed.

| # | 지적 (출처) | 판단 | 반영 |
|---|---|---|---|
| 1 | 전략 시작 직후 유휴로 판정돼 약 1분 만에 인계: 이전 파일 시각을 셈 (C1, G3, 재현됨) | 수용 | 유휴 = 지금 − max(파일 변경, 목표 전송, steer 전송, 평가 진행 중). progress_check 뒤 5분이 지나면 STALLED |
| 2 | 다음 전략이 이전 전략의 마지막 커밋에서 시작함. best가 조상이라 merge가 아무 일도 안 함 (C2, G2, 재현됨) | 수용 | `prepare_branch`: 트리를 정리한 뒤 `checkout -B strategy/<id> <best/src 또는 시작 커밋>`. `strategies/<id>/`는 기존 브랜치에서 가져오고, `path`를 관문 결과로 써서 커밋 후 `start/<id>` 태그 |
| 3 | 동결·NEXT·강제 중단 때 진행 중인 평가가 남음. pgrep 패턴이 인자 순서에 따라 빗나가고 codex 자신과도 맞음 (C3, G4) | 수용 | `harness.run`이 `runs/active_eval.json`에 pid·run_id를 남김. SIGTERM이 오면 벤치를 죽이고 장부 줄은 남김(status=timeout). conductor는 전환 전에 SIGTERM, 90초 뒤 SIGKILL, 컨테이너 안 `pkill -f <run_id>`. 마감·동결을 넘을 실행은 `harness.run`이 거절(종료 코드 3) |
| 4 | `blocker: l2_env`인데도 S5로 돌아가지 않음 (C4, G6) | 수용 | HANDOFF 중 하나라도 l2_env이면 S2–S4는 P6에서 SKIPPED |
| 5 | S3가 best일 때 freeze가 ×1.5로 당겨지지 않음. sec_ep를 report.json에서 읽지 않음 (C5, G7) | 수용 | 폴링마다 l2 best가 S3이면 freeze를 다시 계산(당겨지기만 함). Plan에 빠진 값은 `runs/onsite/report.json`에서 채움 |
| 6 | `paused` 처리 없음. TUI가 `/goal`을 못 받으면 알아채지 못함 (C6, G11) | 수용 | paused가 2회 연속이면 `resume` steer 1회(새 템플릿). 3분 동안 목표 행이 없으면 `/goal`을 다시 입력 |
| 7 | steer 자리표시자가 "?"로 나감. 시험이 빈 값으로만 렌더해서 못 잡음 (C7, 재현됨) | 수용 | `steer_values`가 모든 값을 계산. 시험은 실제 값으로 엄격 렌더 |
| 8 | 시각대 없음. UTC 호스트에서는 동결·강제 중단이 발동하지 않음 (C8, G1) | 수용 | `harness/clock.py` `now_kst()`를 conductor·queue·run_id·onsite에서 사용 |
| 9 | tmux 서버 환경 상속, `codex queue` 무한 대기와 실패 무시 (C9) | 수용 | `tmux -L dexbench` 전용 서버. `codex queue`에 timeout 30 s, 실패하면 직접 입력으로 대체 |
| 10 | Astra 장부가 권고에 그침, 비 JSON 응답에서 예외 (C10, G10) | 부분 수용 | `ValueError`/`TypeError`/`HTTPException`을 정산하고 "http"로 반환. 추정 비용에 하한(에이전트가 0을 못 넣음). 장부가 NaN·음수를 거절. 키가 정책 환경에 있는 한 완전한 강제는 불가능하므로 RUNBOOK에 "OpenAI 프로젝트 지출 한도 $50" 추가 |
| 11 | 장부 flock을 flush 전에 풀어 경쟁이 생김 (G5) | 수용 | 잠금 해제 전에 flush와 fsync |
| 12 | S5 진입이 행이 아니라 실행 수를 셈, h1 사전 점검 없음, S1 관문 확인 없음 (C11, G9) | 수용 | 서로 다른 행 수로 셈. `h1_preflight`(`--prepare_only`)가 실패하면 SKIPPED + ALERT. S1은 `policy_path`가 A/B일 때만. h1 smoke 1행은 S5의 첫 smoke가 맡음 |
| 13 | 진입 15분 vs 문서 10분. S1·S2가 S3 몫을 침범. S3 몫에 70분 바닥 (C12, G12) | 수용 | 진입 = 10분 + smoke를 전략의 마지막 시각과 비교. S3 몫 = 15 + 2·smoke + dev(바닥 없음), G5 통과 때만. 침범 대체 경로 삭제 |
| 14 | 최소 HANDOFF의 outcome이 "HANDOFF"·"GOAL" 같은 값으로 나옴, 에이전트 글을 덮어씀, 자유 서술의 `key:` 줄까지 파싱, best_ref 태그를 확인하지 않음 (C13, G13) | 수용 | 첫 yaml 블록만 파싱. outcome은 conductor의 판단(enum). 에이전트 글은 블록 아래에 보존. 태그가 없으면 UNKNOWN |
| 15 | 재시작하면 S1부터 다시 돌고 상한이 초기화됨. tag_best 예외로 장부 줄이 사라짐 (C14) | 수용 | `runs/conductor_done.json`으로 끝난 전략 건너뜀. 진행 중이던 전략은 state(시작·마감·장부 위치)로 이어감. tag_best 실패는 note로 남기고 장부 줄은 씀 |
| 16 | 리허설 기록이 있으면 "첫 유효 dev는 태그" 규칙이 깨짐 (C14) | 운영으로 처리 | RUNBOOK: 대회 시작 전에 `results/`를 보관 폴더로 옮기고 비움 |
| 17 | ExecResume: resume에 -m·sandbox 플래그 없음, 실행 중에는 steer를 못 받음, 남은 HANDOFF.md를 완료로 오판, 로그 핸들 누수 (C15, G8) | 수용 | resume에 플래그를 붙이고 로그의 session id로 재개(없으면 `--last`). HANDOFF·FREEZE steer는 실행 중 프로세스를 멈추고 바로 전달. 시작 뒤에 쓴 HANDOFF.md만 인정. 핸들을 닫음 |
| 18 | FREEZE가 목표 완료 뒤에도 5분을 꽉 채워 기다림 (C15) | 수용 | freeze steer를 보낸 뒤 목표가 complete면 바로 종료 |
| 19 | queue: 항목 하나의 예외로 큐 전체가 멈춤, S3 ×1.5 미반영, 잘린 줄 때문에 요약 실패 (C15, G14) | 수용 | `planned`를 try 안으로. 항목별 `sec_ep_for`. `_read`가 깨진 줄을 건너뜀 |
| 20 | `_valid`에 array·NaN 처리 없음, ffmpeg `Duration: N/A`·무한 대기 (G15) | 수용 | array(min/maxItems, items)와 유한값 검사. `-nostdin`, timeout 30 s, N/A면 프레임 없음 |
| 21 | `send-keys -l --` 필요 (G11) | 기각 | 보내는 글은 `/goal`·`[STEER:`로 시작해 `-`로 시작하는 경우가 없음 |
| 22 | hard_stop 때 목표 pause, freeze 때 목표 clear (G11) | 대체 | 세션을 종료하고 평가를 중지. Codex에 pause/clear CLI가 있는지는 확인하지 못함 |

검수 중 시험이 한 번 5건 실패했다. 다시 돌렸을 때는 재현되지 않았는데, 같은 시각에 검수 에이전트가 같은 저장소에서 pytest를 돌린 것으로 보인다.

## 수정분 재검수 (새 Claude 검수 에이전트, 별도 worktree에서 재현)

수정 커밋 402e662를 다시 검수했다. 고친 것으로 확인된 항목: #1 유휴 판정, #2 best에서 시작, #11 flush, #14 yaml 블록, #18 동결 조기 종료. SIGTERM으로 실행이 멈추는 경로와 session id 파싱도 확인됐다. 새로 나온 10건은 모두 반영했고, `uv run pytest` 결과는 123 passed.

| # | 지적 | 반영 |
|---|---|---|
| R1 | S5 사전 점검이 항상 실패한다. 실행 시점에는 `strategies/s5-h1-planb/`가 작업 트리에 없음 | toml을 `strategy/s5-h1-planb`(없으면 `origin/…`)에서 `git show`로 읽음. `load_spec(conf=)` 추가 |
| R2 | 리허설 날의 `runs/conductor_*.json`이 당일 실행을 막음 | 두 파일에 날짜를 넣고 다른 날짜는 무시. `too_late`도 같음. RUNBOOK 정리 목록에 추가 |
| R3 | 재시작하면 `handoffs`가 비어 l2_env 경로 전환이 사라짐 | 끝난 전략의 HANDOFF를 브랜치에서 다시 읽음 |
| R4 | 재개가 살아 있는 Codex를 죽이고 목표를 새로 보냄. 진행 중 평가가 두 개가 될 수 있음 | tmux `has-session`이 성공하면 다시 붙음(`started_ms`·보낸 steer는 state에 저장). 아니면 평가를 멈춘 뒤 목표를 새로 보냄 |
| R5 | `stop_eval`이 kill 경쟁 상태에서 `ProcessLookupError`로 conductor를 죽임 | kill을 감싸 처리. 호스트 pid가 없어도 marker가 있으면 컨테이너 안에서 죽이고 marker를 지움 |
| R6 | best 태그에는 이전 HANDOFF가 없어 다음 에이전트가 못 봄. S5가 l2 스킬 없이 시작 | 끝난 전략의 `strategies/<s>/`를 새 브랜치로 가져옴. S5 코드 기반 = l2 best |
| R7 | `reset --hard`가 현장 하네스 수정을 지움. 시작 커밋 이후의 main 수정이 빠짐. `index.lock` 때문에 크래시 | 에이전트 경로만 되돌리고 나머지는 stash + ALERT. 새 브랜치 = 시작 브랜치(하네스) + best의 `policy/`. 오래된 `index.lock`은 제거. 실패하면 SKIPPED + ALERT. root를 날짜별 파일에 저장 |
| R8 | 세션을 먼저 닫으면 평가 marker의 pid가 죽어 컨테이너 안 벤치가 남음 | 평가를 먼저 멈추고 그다음 세션을 닫음. SIGHUP도 중지 신호로 받음 |
| R9 | steer의 `best_successes`가 마지막 기록이 무효 dev일 때 틀림 | 마지막 실행을 뺀 유효 dev의 최댓값 |
| R10 | `too_late`가 conductor.toml의 `sec_per_episode`를 모름. 새로 clone한 저장소에는 `strategy/*`가 없음 | state에 `sec_per_episode`를 저장. `origin/strategy/<id>`로 대체 |

## Gemini 교차 검수 (a754a5f, agy plan 모드)

Gemini는 R2·R3·R5·R6·R8·R9·R10이 맞게 고쳐졌다고 봤고, R1·R4·R7은 일부만 고쳐졌다고 봤다. 새로 나온 6건은 코드에서 직접 확인했다.

| # | 지적 | 판단 | 반영 |
|---|---|---|---|
| G1 | 재시작하면 `sent`는 복원되는데 `handoff_at`은 복원되지 않음. HANDOFF·FREEZE steer가 다시 가지 않고 3·5분 시간 초과도 걸리지 않아 14:30까지 멈춤 | 맞음 | `handoff_at`을 state에 저장함. 세션에 다시 붙은 경우에만 `sent`와 `handoff_at`을 복원하고, 새 세션이면 steer를 처음부터 다시 보냄 |
| G2 | 다시 붙지 못한 경우, 호스트 pid가 죽어 있으면 `evaluating`이 False라 컨테이너 안 벤치가 그대로 남음 | 맞음 | 목표를 보내기 전에 `active_eval.json`이 있으면 무조건 `stop()` 호출(`stop_eval`은 pid가 죽어 있어도 컨테이너 안에서 kill) |
| G3 | HALT와 S5 사전 점검 SKIPPED가 done에 저장돼, RUNBOOK대로 다시 띄워도 영구히 건너뜀 | 맞음 | HALT와 SKIPPED는 done에 기록하지 않음. 재시작하면 HALT는 이어서 하고 SKIPPED는 다시 검사함 |
| G4 | 세션 kill 직후 생긴 `index.lock`(120초 미만)이 남으면 이후 전략이 모두 연달아 SKIPPED | 맞음(드묾) | 최대 30초 기다린 뒤 지우고 노트에 남김. 이때 conductor 말고 git을 쓰는 주체는 없음 |
| G5a | 에이전트가 스테이징한 새 파일이 OWN 정리를 빠져나가 하네스 수정으로 오인돼 stash됨 | 맞음 | 먼저 `reset HEAD -- OWN`, 이어서 HEAD에 있는 경로만 checkout, 그다음 clean |
| G5b | OWN 밖의 추적 안 되는 파일과 root 브랜치 핫픽스가 충돌하면 checkout 실패 | 기각 | `results/`가 추적도 무시도 안 되는 상태라 `stash -u`를 쓰면 장부가 숨겨짐. 실패하면 이미 SKIPPED + ALERT로 사람이 보게 되어 있음 |
| G6 | `h1_preflight`가 관문 경로(`policy_path`)를 따르지 않음. 경로 A인데 코드 복사본이 없음 | 맞음 | toml의 `path`를 관문 결과로 바꿈. 경로 A면 S5 ref로 `_prepare_code`. 시험용 가짜 docker가 `sh -c` 형식을 읽도록 함 |
| 부수 | S5의 steer `B`가 l2 점수 | 맞음 | S5는 `B = None`. 코드 기반(`best/<src>`)은 그대로 둠 |

`uv run pytest`: 128 passed.

## 리허설 시험에서 찾은 것 (Claude)

S1→S4를 가짜 Codex로 끝까지 돌리는 시험(`test_rehearsal_s1_to_s4_carries_policy_and_handoffs`)을 추가했다. 이 시험에서 결함 하나가 나왔다.

- 에이전트가 `git add -A`로 `results/dev.jsonl`을 자기 브랜치에 커밋하면, 다음 전략으로 넘어가며 `checkout -B`를 할 때 git이 장부 파일을 지운다. 그러면 다음 전략의 입장 검사가 기록 0건을 보고 SKIPPED를 낸다(S3에서 재현됨).
- 반영: `.gitignore`에 `results/`를 넣었다(지금도 추적되는 파일은 없다). 또 `prepare_branch`가 브랜치를 바꾼 뒤 `guard.restore_ledgers`로 장부를 그림자 사본에서 되살린다.
- 이 시험은 아래도 함께 확인한다. 각 `strategy/<s>`가 `start/<s>`에서 시작하는지, S4의 시작 트리에 S1–S3의 `policy/` 파일과 HANDOFF가 모두 있는지, S5는 SKIPPED가 되고 done에 기록되지 않는지.

`uv run pytest`: 129 passed.

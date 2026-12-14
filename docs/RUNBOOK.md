# RUNBOOK: 2026-12-15 랄프톤 트랙 2 (DexBench l2)

시각은 모두 Asia/Seoul. 이 문서는 사람이 할 일만 적는다. 에이전트 규칙은 `AGENTS.md`, 전환 규칙은 `prompts/STRATEGY_TRANSITION.md`에 있다.

## 0. 전날 (사람)

- [ ] PR을 쌓인 순서대로 `main`에 머지한다: #11 → #12 → #20 → #21 → #22 → #23 → #24 → #25 → #26 → #27 → #28. 전략 초안 PR #29–#34는 머지하지 않는다. 브랜치 `strategy/*`는 그대로 두며, conductor가 여기서 `strategies/<id>/`를 가져간다.
- [ ] OpenAI 프로젝트 지출 한도를 걸어 둔다(예: $50). 하네스 장부(`harness/budget.py`)는 정책 코드 안의 호출만 막는다. 키가 정책 프로세스 환경에 있으므로 이것만으로는 완전히 막을 수 없다.
- [ ] 노트북에서 `uv run pytest -q`가 통과하는지 확인한다.

## 1. 시간표

| 시각 | 할 일 |
|---|---|
| 08:30–10:30 | 체크인·오프닝. 2절 확인 목록, 3절 설치 |
| 10:30–10:45 | 4절 관문 G1–G5 |
| 10:45 | 5절 conductor 시작(S1부터 자동) |
| 11:30– | 랍스터 룰: 손대지 않는다. conductor가 전략을 넘긴다 |
| 12:30 | 6절 판단(보기만, 필요할 때만 개입) |
| ≤14:00 | 동결. conductor가 스스로 끝낸다. 시각 = `min(14:00, 15:05 − final_rows·sec_ep·1.2 − 10분)`, S3가 best이면 sec_ep×1.5 |
| 동결–15:05 | 7절 최종 평가 (holdout 20행 기본) |
| 15:05–15:30 | 8절 제출·포스터 |

## 2. 현장 확인 목록 (10:30 전)

1. GPU 종류(RT 코어 필요: RTX/L40 계열, A100/H100 불가), 컨테이너 이름, DexBench 경로, `outputs/` 마운트 위치.
2. 랍스터 룰: 시간대, 노트북 조작 금지 범위, 원격 SSH 허용 여부.
3. 사전 작성 코드 허용 범위. 과제 독립 하네스와 S0만 있다는 점을 설명한다.
4. Astra 모델 ID·키·한도. Codex 크레딧과 같은 지갑인지. 토큰 단가를 `ASTRA_USD_PER_MTOK_IN/OUT`에 넣는다.
5. 심사 기준과 제출 형식(셀, 행 수, 공식 채점기 필요 여부).
6. 개발 중에 시뮬레이터 내부 상태를 열람해도 되는지. 우리 규칙은 "보지 않는다"이다.

## 3. 설치

```bash
git clone git@github.com:choco9966/dexbench-ralphthon.git && cd dexbench-ralphthon && uv sync
```

```bash
cp harness.example.toml harness.toml   # container, repo_in_container, host_out_root, container_out_root 수정
```

```bash
cp conductor.example.toml conductor.toml   # model은 현장 Codex 모델 목록에서 확인
```

- `results/`에 리허설 기록이 있으면 `results.rehearsal/`로 옮기고 비운다. 남아 있으면 "첫 유효 dev는 best 태그" 규칙이 깨진다. 같은 폴더에서 리허설을 했다면 `runs/conductor_*.json`, `runs/active_eval.json`, `runs/ALERT`, 리허설 태그(`best/*`, `start/*`)도 지운다. conductor는 다른 날짜의 상태 파일을 무시하지만, 태그는 남는다.
- 환경변수 `OPENAI_API_KEY`, `ASTRA_USD_PER_MTOK_IN`, `ASTRA_USD_PER_MTOK_OUT`을 conductor를 띄울 셸에서 export한다. conductor가 띄우는 `tmux -L dexbench` 서버가 이 환경을 물려받는다. 키는 argv나 파일에 쓰지 않는다.
- `codex login` 상태와 `/goal` 사용 가능 여부를 확인한다.
- `tmux`가 있어야 한다(`which tmux`). 없고 설치도 못 하면 `conductor.toml`에 `driver = "exec"`를 넣는다(`codex exec` + resume, steer가 실행 사이에만 들어감).

## 4. 관문 (10:30–10:45)

```bash
scripts/onsite_check.sh
```

관문을 하나만 다시 돌릴 때는 `scripts/onsite_check.sh G3`처럼 이름을 준다. 결과는 `runs/onsite/report.json`에 쌓인다.

| 관문 | 내용 | 실패하면 |
|---|---|---|
| G1 | GPU 이름(RTX/L40), 컨테이너 실행 중, `outputs/db_conditions/` 있음 | 운영진에게 문의한다. 진행 불가 |
| G2 | 경로 B(호스트 키트 서버) S0 smoke 2행, 프레임 밝기 ≥ 2, `sec_per_episode` 실측 | 컨테이너→호스트 주소(`server_host`)와 `--network host`를 확인한다 |
| G3 | 경로 A(`policy.inproc.InprocPolicy`, 벤치 프로세스 안) S0 smoke | 경로 B로 간다. `policy_path`가 자동으로 B가 된다 |
| G4 | `SlowFirst` 첫 응답 45 s에도 실행이 끝까지 감 | Astra 전략(S3)이 위험하다. conductor.toml에 `astra_ok = false` |
| G5 | Astra 도구 호출 1회 | S3를 건너뛴다(자동) |

- `sec_per_episode`는 (wall − 120 s)/에피소드로 잰 값이다. 첫 유효 dev(10행)가 끝나면 `runs/<run_id>` 벽시계로 다시 계산한다. 차이가 크면 `conductor.toml`에 `sec_per_episode`를 직접 적고 conductor를 다시 띄운다(재시작해도 이어서 돈다).
- 첫 S1 smoke가 끝나면 한 번 확인한다: `runs/<run_id>/failures.md`의 행 순서가 영상(`runs/<run_id>/frames`)과 맞는지. trace의 N번째 에피소드를 N번째 결과 행에 붙이는 가정이 맞는지 보는 것이다.

## 5. conductor 시작 (10:45)

```bash
tmux new -s conductor 'uv run python -m harness.conductor --plan conductor.toml'
```

- Codex 화면 보기: `tmux -L dexbench attach -t dexbench-s1-skills`. 읽기만 하고 빠져나올 때는 `C-b d`.
- 상태 보는 곳: `runs/conductor.log`(판단·steer), `runs/conductor_state.json`(현재 전략, 마감, 동결), `results/dev.jsonl`, `runs/ALERT`(사람이 필요한 일).
- conductor가 죽으면 같은 명령으로 다시 띄운다. 끝난 전략은 건너뛰고(그 HANDOFF는 다시 읽는다), 진행 중이던 전략은 같은 마감으로 이어서 감시한다. Codex 세션이 살아 있으면 그대로 붙고, 없으면 진행 중인 평가를 멈춘 뒤 목표를 다시 보낸다.
- 현장에서 하네스를 고쳐야 하면 conductor를 띄울 때의 브랜치(보통 `main`)에 커밋한다. 다음 전략부터 반영된다. 커밋하지 않은 하네스 수정은 전략이 바뀔 때 stash로 옮겨지고 `runs/ALERT`에 남는다.
- 진행 중인 전략을 처음부터 다시 하려면 `runs/conductor_state.json`을 지우고 다시 띄운다. 이때 그 전략의 상한이 초기화된다.
- Codex 사용량 한도(HALT, `runs/ALERT`)에 걸리면 한도가 풀린 뒤 다시 띄운다.
- S5(h1)로 넘어가야 하는 상황인데 `strategies/s5-h1-planb/strategy.toml`의 `[slices]`가 비어 있으면, conductor 사전 점검 출력(`--prepare_only`)에서 h1 Run 이름을 찾는다. 그 이름을 `strategy/s5-h1-planb` 브랜치의 toml에 채우고 커밋한 뒤 다시 띄운다.

## 6. 12:30 판단

단계별 도달로 판단한다(성공 0 여부가 아니다). `results/dev.jsonl` 행의 `stage`와 `failures.md`를 본다.

- 파지·들기까지 가면 그대로 둔다.
- IK 경로 자체가 안 되면(APPROACH에서 전부 실패) 경로 A↔B를 바꾼다. `conductor.toml`에 `policy_path`를 쓰고 `runs/conductor_state.json`을 지운 뒤 다시 띄운다.
- l2 환경이 막혀 infra_fail이 반복되면 conductor가 S5로 간다. 사람은 `[slices]`만 채운다(5절).

## 7. 최종 평가 (동결 직후, 사람)

1. 고를 정책: `results/dev.jsonl`에서 유효 dev(planned=10, completed=10, status=ok) 중 l2 성공 수가 가장 많은 전략. 그 전략의 `best/<id>` 태그를 쓴다.
   ```bash
   git tag -l 'best/*' && git checkout -B final best/<id>
   ```
   S6을 돌릴 거라면 그 설정을 이 커밋에 넣어 둔다. 커밋하지 않으면 앞 항목의 경로 가드가 지운다.
   ```bash
   git checkout strategy/s6-official-astra-diag -- strategies/s6-official-astra-diag && git commit -m "final: add S6 settings"
   ```
2. `queue_final.toml`(예: `queue_final.example.toml`)에 holdout 항목을 넣는다. 맨 위에 최종 정책을 두고, 같은 커밋에서 설정만 다른 이전 전략(기여도 표용)을 그 아래에 둔다. 시간이 남으면 S6을 넣는다.
   ```bash
   uv run python -m harness.queue queue_final.toml --deadline 15:05 --i-am-human
   ```
   마감까지 시간이 모자라는 항목은 큐가 건너뛴다(S3는 ×1.5로 계산). 결과는 `results/holdout_SUMMARY.md`(Beta 95% 구간)에 남는다.
3. full 60행 + 공식 채점기는 `60 × sec_ep × 1.2`가 남은 시간에 들어갈 때만 돌린다. 공식 점수는 셀 전체와 `--checkpoint <git sha>`가 있어야 나온다.

## 8. 제출·포스터

- 제출: 운영진이 알려 준 형식(2절 5번)을 따른다. 정책 코드는 `best/<id>` 태그 커밋이다.
- 포스터 표: `results/holdout_SUMMARY.md`(성공/완료, 95% 구간), 전략별 dev 기록(`results/SUMMARY.md`; `uv run python -c "from harness.queue import write_summary; from pathlib import Path; write_summary(Path('.'))"`). 같은 행에서 전략끼리 성공과 실패가 뒤바뀐 사례, S6 공식 Astra와 나란히 본 영상도 넣는다. "RLWRLD 공개 결과"와 "당일 직접 측정"은 구분해 적는다.

## 9. 하지 않는 것

- holdout·full 결과를 동결 전에 Codex에 보여 주지 않는다. `results/holdout.jsonl`은 열지 않는다.
- best 태그를 지우거나 옮기지 않는다.
- 동결 뒤에는 정책 코드를 고치지 않는다.

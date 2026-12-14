# RUNBOOK: 2026-12-15 랄프톤 트랙 2 (DexBench l2)

시각은 모두 Asia/Seoul. 이 문서는 사람이 할 일만 적는다. 에이전트 규칙은 `AGENTS.md`, 전환 규칙은 `prompts/STRATEGY_TRANSITION.md`에 있다.

## 0. 전날 (사람)

- [x] 하네스 PR은 모두 `main`에 머지되어 있다(#11–#28, #36, #39, #40). 전략 PR #29–#34는 머지하지 않는다. 브랜치 `strategy/*`는 그대로 두며, conductor가 여기서 `strategies/<id>/`(strategy.toml, HANDOFF)를 가져간다. 목표문은 `main`의 `prompts/goals/<id>.md`다.
- [ ] OpenAI 프로젝트 지출 한도를 걸어 둔다(예: $50). 하네스 장부(`harness/budget.py`)는 정책 코드 안의 호출만 막는다. 키가 정책 프로세스 환경에 있으므로 이것만으로는 완전히 막을 수 없다.
- [ ] 노트북에서 `uv run pytest -q`가 통과하는지 확인한다.

## 1. 시간표

세부 순서와 근거는 `docs/superpowers/plans/2026-12-14-site-bringup.md` 2절에 있고, 검수 기록은 `docs/reviews/2026-12-14-site-bringup-review.md`에 있다.

| 시각 | 할 일 |
|---|---|
| 08:30 | 운영진에게 2절 질문(특히 사전 빌드 이미지). 3절 설치, P0 |
| 08:35 | P2·P3를 백그라운드로 시작(자산 2.5 GB, 이미지 빌드) |
| 08:40–09:30 | P1, G5, A0. 기다리는 동안 harness.toml·conductor.toml 작성 |
| 09:20 | 기반 이미지 pull이 안 끝났으면 운영진에게 이미지 요청 |
| 09:30 | P4 컨테이너 |
| 09:40 | P5 시뮬레이터(Newton GPU 스모크, 첫 셰이더 컴파일 수 분) |
| 10:00 | P6 l2 셀(prepare_only, 내장 HoldPose 1행) |
| 10:10–10:30 | G1, G2/G3, G4(G5 통과 시) |
| 10:30 | G6 에이전트 고리 |
| 10:45 | 5절 conductor 시작(S1부터 자동) |
| 11:30– | 랍스터 룰: 손대지 않는다. conductor가 전략을 넘긴다 |
| 12:30 | 6절 판단(보기만, 필요할 때만 개입) |
| ≤14:00 | 동결. conductor가 스스로 끝낸다. 시각 = `min(14:00, 15:05 − final_rows·sec_ep·1.2 − 10분)`, S3·S4가 best이면 sec_ep×1.5 |
| 동결–15:05 | 7절 최종 평가 (holdout 20행 기본) |
| 15:05–15:30 | 8절 제출·포스터 |

미리 정한 판단:
- 10:30이 넘으면 남은 관문은 건너뛰고, 통과한 경로 하나로 conductor를 띄운다. 경로는 G3 통과면 A, 아니면 G2 통과면 B.
- G6에서 tmux 드라이버가 5분 안에 goal을 못 띄우면 `conductor.toml`에 `driver = "exec"`를 넣고 G6을 한 번 더 돌린다.
- P6(b)가 통과했는데 G2·G3가 실패하면 시뮬레이터가 아니라 우리 정책 경로 문제다. `runs/<run_id>/`의 서버 로그와 trace를 본다.

## 2. 현장 확인 목록 (08:30, 운영진)

1. GPU 제공 방식: R(SSH로 들어가는 원격 Linux, docker 권한 있음), L(현장 워크스테이션), M(이미 Isaac Sim 컨테이너 안이라 docker 없음). GPU 종류(RT 코어 필요: RTX/L40 계열, A100/H100 불가).
2. DexBench 이미지가 미리 빌드돼 있는지(있으면 태그를 `IMAGE`로), 쓸 DexBench 커밋(없으면 `769724a`).
3. 랍스터 룰: 시간대, 노트북 조작 금지 범위, 원격 SSH 허용 여부. Codex를 GPU 서버에서 돌려도 되는지.
4. 사전 작성 코드 허용 범위. 과제 독립 하네스와 S0만 있다는 점을 설명한다.
5. Astra 모델 ID·키·한도. Codex 크레딧과 같은 지갑인지. 토큰 단가를 `ASTRA_USD_PER_MTOK_IN/OUT`에 넣는다(기본값은 DexBench가 쓰는 10/50 $/MTok). 추론 강도는 `ASTRA_REASONING_EFFORT`(기본 low, 공식 시험은 medium, 추론 없는 모델이면 `none`). 추론 토큰도 출력 상한(기본 4000)에 들어가므로 medium으로 올리면 `call_astra`의 `max_output_tokens`도 늘린다.
6. 심사 기준과 제출 형식(셀, 행 수, 공식 채점기 필요 여부).
7. 개발 중에 시뮬레이터 내부 상태를 열람해도 되는지. 우리 규칙은 "보지 않는다"이다.

## 3. 설치 (GPU 호스트에서. 노트북은 SSH와 `tmux attach`만)

```bash
git clone git@github.com:choco9966/dexbench-ralphthon.git && cd dexbench-ralphthon && uv sync && uv run pytest -q
```

```bash
export DEXBENCH_DIR=$HOME/DexBench IMAGE=dexbench_arena:external CONTAINER=dexbench
```

```bash
scripts/site/preflight.sh P0
```

```bash
scripts/site/preflight.sh P2 && scripts/site/preflight.sh P3
```

```bash
scripts/site/preflight.sh status
```

- `cp harness.example.toml harness.toml`. `USER`를 바꾸면 끝이다(경로는 이미지 기준으로 적혀 있음). `cp conductor.example.toml conductor.toml`. `model`은 현장 Codex 모델 목록에서 확인한다. `effort`(실행자 Codex 추론 강도)를 비워 두면 그 서버의 `~/.codex/config.toml`을 따른다. `codex exec -m <model> "echo"` 한 번으로 출력 머리의 `reasoning effort`를 확인한다. 강도가 높을수록 Codex 사용량을 빨리 쓴다.
- `results/`에 리허설 기록이 있으면 `results.rehearsal/`로 옮기고 비운다. 남아 있으면 "첫 유효 dev는 best 태그" 규칙이 깨진다. 같은 폴더에서 리허설을 했다면 `runs/conductor_*.json`, `runs/active_eval.json`, `runs/ALERT`, 리허설 태그(`best/*`, `start/*`)도 지운다. conductor는 다른 날짜의 상태 파일을 무시하지만, 태그는 남는다. 장부 그림자 `../.dexbench-ralphthon-harness/`도 지운다(`rm -rf ../.dexbench-ralphthon-harness`). 남아 있으면 첫 `harness.run`이 리허설 장부를 되살린다.
- 환경변수 `OPENAI_API_KEY`, `ASTRA_USD_PER_MTOK_IN`, `ASTRA_USD_PER_MTOK_OUT`을 conductor를 띄울 셸에서 export한다. conductor가 띄우는 `tmux -L dexbench` 서버가 이 환경을 물려받는다. 그래서 환경을 바꾼 뒤에는 `tmux -L dexbench kill-server`로 그 서버를 내린다. 키는 argv나 파일에 쓰지 않는다.
- `codex login`(헤드리스 서버면 `codex login --device-auth`). 그다음 `scripts/site/preflight.sh A0`.
- `ACCEPT_EULA=Y`는 NVIDIA 약관에 동의한 뒤에만 export한다(P4가 확인한다).
- 시나리오 M(docker 없음): P3·P4를 건너뛴다. `harness.toml`의 `docker_bin`을 운영진이 알려 준 실행 방식에 맞춘다. 하네스 명령 형식은 `<docker_bin> exec [-u U -e K=V] -w <repo> <container> <cmd…>`다. 맞출 수 없으면 G 관문부터 사람이 판단한다.
- 정책 코드는 이미지를 다시 빌드하지 않아도 매 실행에 반영된다. 경로 A는 실행마다 커밋 스냅숏을 `outputs/ours/code/<sha>`로 복사해 `PYTHONPATH` 앞에 붙이고, 경로 B는 호스트 프로세스다.

## 4. 단계별 스모크 (09:30–10:45)

```bash
scripts/site/preflight.sh --from P4
```

| 단계 | 확인하는 것 | 실패하면 |
|---|---|---|
| P4 | 컨테이너 기동(명령은 단일 문자열 `"exec sleep infinity"`), 실제 사용자로 HOME·`/tmp/Assets`·outputs 쓰기, 호스트↔컨테이너 파일 왕복과 소유자 | 출력의 `P4 FAIL` 줄을 따른다. 같은 이름의 남의 컨테이너는 지우지 않는다 |
| P5 | `dexbench_arena` 등록, 공식 GPU 스모크(Newton = l2의 백엔드) | 드라이버·RTX → 운영진 |
| P6 | l2 train `--prepare_only`, 내장 HoldPose 1행(`s0-builtin`, 우리 정책 코드 없음) | 고정 행(P2) 또는 장면·자산·카메라 |

```bash
scripts/onsite_check.sh
```

```bash
scripts/onsite_check.sh G6
```

관문 하나만 다시 돌릴 때는 `scripts/onsite_check.sh G3`처럼 이름을 준다. 관문은 항상 새로 실행한다(`--fresh`, 캐시를 쓰지 않음). 결과는 `runs/onsite/report.json`에 쌓인다.

| 관문 | 내용 | 실패하면 |
|---|---|---|
| G1 | GPU 이름(RTX/L40), 컨테이너 실행 중, `outputs/db_conditions/` 있음 | P0·P4로 돌아간다 |
| G2 | 경로 B(호스트 키트 서버) S0 smoke 2행, 프레임 밝기 ≥ 2와 대비(픽셀 표준편차 ≥ 2), `sec_per_episode` 실측 | 컨테이너→호스트 주소(`server_host`)와 `--network host`를 확인한다 |
| G3 | 경로 A(`policy.inproc.InprocPolicy`, 벤치 프로세스 안) S0 smoke. G2가 실패하면 `sec_per_episode`를 여기서 잰다 | 경로 B로 간다. `policy_path`가 자동으로 B가 된다 |
| G5 | Astra 도구 호출 1회(08:45에 미리) | S3를 건너뛴다(자동) |
| G4 | `SlowFirst` 첫 응답 45 s에도 실행이 끝까지 감. G5가 실패했으면 건너뛴다 | Astra 전략(S3)이 위험하다. `conductor.toml`에 `astra_ok = false` |
| G6 | `conductor.toml`의 모델·드라이버로 Codex를 띄워 `/goal`로 S0 smoke 1회 + HANDOFF. 장부 줄 +1, goal 완료(15분 이내). 이름을 줄 때만 돈다 | 결과의 `screen_tail`을 본다. tmux가 안 되면 `driver = "exec"`로 한 번 더 |

- `sec_per_episode`는 (wall − 120 s)/에피소드로 잰 값이다. 첫 유효 dev(10행)가 끝나면 `runs/<run_id>` 벽시계로 다시 계산한다. 차이가 크면 `conductor.toml`에 `sec_per_episode`를 직접 적고 conductor를 다시 띄운다(재시작해도 이어서 돈다).
- 첫 S1 smoke가 끝나면 한 번 확인한다: `runs/<run_id>/failures.md`의 행 순서가 영상(`runs/<run_id>/frames`)과 맞는지. trace의 N번째 에피소드를 N번째 결과 행에 붙이는 가정이 맞는지 보는 것이다.
- 기동 중 실패한 S0 실행은 S5 진입 판단(`infra_rows`)에 들어가지 않는다. S1–S4 기록만 센다.

## 5. conductor 시작 (10:45)

```bash
tmux -L dexbench kill-server 2>/dev/null; tmux new -s conductor 'uv run python -m harness.conductor --plan conductor.toml'
```

- Codex 화면 보기: `tmux -L dexbench attach -t dexbench-s1-skills`. 읽기만 하고 빠져나올 때는 `C-b d`.
- 상태 보는 곳: `runs/conductor.log`(판단·steer), `runs/conductor_state.json`(현재 전략, 마감, 동결), `results/dev.jsonl`, `runs/ALERT`(사람이 필요한 일).
- conductor가 죽으면 같은 명령으로 다시 띄운다. 끝난 전략은 건너뛰고(그 HANDOFF는 다시 읽는다), 진행 중이던 전략은 같은 마감으로 이어서 감시한다. Codex 세션이 살아 있으면 그대로 붙고, 없으면 진행 중인 평가를 멈춘 뒤 목표를 다시 보낸다.
- 현장에서 하네스를 고쳐야 하면 conductor를 띄울 때의 브랜치(보통 `main`)에 커밋한다. 다음 전략부터 반영된다. 커밋하지 않은 하네스 수정은 전략이 바뀔 때 stash로 옮겨지고 `runs/ALERT`에 남는다.
- 진행 중인 전략을 처음부터 다시 하려면 `runs/conductor_state.json`을 지우고 다시 띄운다. 이때 그 전략의 상한이 초기화된다.
- Codex 사용량 한도(HALT, `runs/ALERT`)에 걸리면 한도가 풀린 뒤 다시 띄운다. 두 드라이버 모두 Codex가 찍는 한도 문구로 알아챈다(exec는 로그, tmux는 화면). 리허설(12-14)에서 한도에 걸렸을 때 이 처리가 없어 전략 셋이 3분 만에 넘어갔다. 한도가 풀리는 시각은 그 문구에 나온다(`try again at …`). 현장 계정의 한도와 남은 양을 08:30에 확인한다.
- exec 드라이버는 실행 중인 Codex에 말을 끼워 넣지 못한다. DEV_RESULT·PROGRESS_CHECK 같은 일반 steer는 쌓아 두었다가 그 실행이 끝나면 `resume`으로 보낸다. HANDOFF_REQUIRED·FREEZE_NOW만 프로세스를 끊고 바로 보낸다. 그래서 exec에서는 에이전트가 결과를 스스로 읽어야 한다(AGENTS 5절 실험 루프가 그렇게 되어 있다).
- S5(h1)의 `[slices]`는 DexBench @769724a 매니페스트의 h1 train Run 이름(harmynta_deep_plate_22, ikea_365_bowl_16, ikea_365_bowl_22)으로 미리 채워 두었다. 현장 DexBench 커밋이 다르면 conductor 사전 점검 출력(`--prepare_only`)의 Run 이름과 맞는지 보고, 다르면 `strategy/s5-h1-planb` 브랜치의 toml을 고쳐 커밋한 뒤 다시 띄운다.

## 6. 12:30 판단

단계별 도달로 판단한다(성공 0 여부가 아니다). `runs/<run_id>/failures.md`의 첫 표(벤치 기록: `bench_stage`, `terminated_by`)를 본다. 정책 trace의 `stage`는 정책이 스스로 믿은 것이라 참고만 한다.

- 벤치가 LIFTED 이상을 기록하면 그대로 둔다.
- IK 경로 자체가 안 되면(벤치 NONE, trace도 APPROACH에서 전부 실패) 경로 A↔B를 바꾼다. `conductor.toml`에 `policy_path`를 쓰고 `runs/conductor_state.json`을 지운 뒤 다시 띄운다.
- l2 환경이 막혀 infra_fail이 반복되면 conductor가 S5로 간다(Run 이름은 5절).

## 7. 최종 평가 (동결 직후, 사람)

1. 고를 정책: `results/dev.jsonl`에서 유효 dev(planned=10, completed=10, status=ok) 중 l2 성공 수가 가장 많은 전략. 그 전략의 `best/<id>` 태그를 쓴다.
   ```bash
   git tag -l 'best/*' && git checkout -f -B final best/<id> && git clean -fdq -- policy tests/policy
   ```
   `-f`와 `clean`은 동결 때 남은 평가 안 된 `policy/` 수정을 버린다. 없으면 그 수정이 `final`로 넘어와 holdout 첫 실행이 커밋해 버린다.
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

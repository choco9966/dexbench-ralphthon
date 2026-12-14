# 현장 기동 계획 교차 검수 (2026-12-14)

대상은 `docs/superpowers/plans/2026-12-14-site-bringup.md` v1(ab17eee)이다. Gemini(agy plan 모드)는 저장소 코드까지 읽었다. ChatGPT Web(대화 "현장 기동 계획 검수")은 계획 본문과 확인된 사실만 받았다. 아래 표의 "확인" 열은 Claude가 DexBench 원본(@769724a)이나 우리 코드에서 직접 본 근거다.

| # | 출처 | 지적 | 확인 | 결정 |
|---|---|---|---|---|
| 1 | G | `sleep infinity`를 인자 두 개로 넘기면 엔트리포인트의 `bash -ic "$@"`가 `infinity`를 `$0`으로 받아 `sleep: missing operand`로 컨테이너가 죽음 | `docker/setup/entrypoint.sh` 마지막 줄 `bash -ic "$@"` | 채택. 단일 문자열 `"exec sleep infinity"`, `--init`. 띄운 뒤 3초 후 `State.Running`·`docker logs`·`exec id`를 확인 |
| 2 | G | G2가 같은 커밋으로 s0-smoke를 이미 ok로 남겼다면 G6이 `_cached`에 걸려 장부에 새 줄이 생기지 않음. 관문을 다시 돌릴 때도 같음 | `run.py` `_cached`·`run_cell` | 채택. `harness.run --fresh`(`run_cell(fresh=True)`). 관문과 G6은 항상 fresh |
| 3 | G·C | `-u`로 exec하면 HOME·캐시가 맞아야 함. `.bashrc` 환경은 exec에 상속되지 않음 | 공식 run 명령이 `$HOME/.cache/dexbench_arena/external/home`을 `/home/<user>`에 마운트 | 채택. exec 공통 인자 `-u uid:gid -e HOME=/home/<user> -w <repo>`. 컨테이너 시작 때 공식과 같은 home 마운트. P4에서 HOME·`/tmp/Assets`·outputs 쓰기를 실제 사용자로 확인 |
| 4 | G | `_kill_in_container`에 `-u`를 넣으면 root 프로세스를 못 죽임 | — | 채택. kill만 root(`-u` 없음) |
| 5 | G | 기동 중 실패한 s0 행(infra_fail)이 `infra_rows`에 잡혀 S5 진입을 오탐함 | `conductor.infra_rows`가 전략을 거르지 않음 | 채택. l2 전략(S1–S4) 기록만 셈 |
| 6 | G·C | G5와 Codex 점검이 맨 뒤에 있음. P2·P3를 기다리는 동안 미리 할 수 있음 | — | 채택. P1 직후 G5와 에이전트 준비 점검(A0: codex 로그인, 모델, goal DB) |
| 7 | G | G5가 실패하면 S3를 안 쓰므로 G4(6분)는 낭비 | — | 채택. G4는 G5가 통과했을 때만 |
| 8 | G·C | P0에 Docker Root Dir 여유 공간, `docker manifest inspect`, 드라이버·VRAM·RAM·CPU 아키텍처 확인 필요 | — | 채택 |
| 9 | G | P4 직후 마운트 왕복(호스트↔컨테이너 같은 파일이 보이는지) | — | 채택(P4에 포함). 컨테이너→호스트 TCP는 G2가 덮음 |
| 10 | C | l2가 실제로 쓰는 물리 백엔드로 GPU 스모크를 돌려야 함 | `benchmark/spec.py` 47·239행: 과제 기본 `environment_builder = {"presets": "NEWTON"}`, l2는 이를 바꾸지 않음 | 채택. P5(b) 필수 = `--presets newton`. physx는 선택 |
| 11 | G | `--network host`가 막힌 bridge 컨테이너에서는 호스트 서버 bind 주소와 접속 주소가 달라야 함 | `run.py` `_Server`가 `server_host`로 bind | 채택. `server_bind_host`(기본 = `server_host`) |
| 12 | G | G6 프롬프트에 HANDOFF가 없어 exec 드라이버 대체 시 실패. tmux 서버가 남아 있으면 새 환경변수를 못 받음 | `ExecResumeDriver.status`가 새 HANDOFF로 complete를 판정 | 채택. G6 목표문에 HANDOFF 작성 포함. 실패하면 `capture-pane` 출력. RUNBOOK에 `tmux -L dexbench kill-server` |
| 13 | G | G2가 실패하고 G3만 통과하면 `sec_per_episode`가 없음 | `onsite.check`가 G2에서만 기록 | 채택. G2가 없으면 G3 값 사용 |
| 14 | C | 컨테이너 안 정책 수정 미반영("치명적") | 이미 처리됨: 경로 A는 `outputs/code/<sha>`에 복사 + `PYTHONPATH` 앞에 붙임, 경로 B는 호스트 프로세스 | 기각(이미 있음). RUNBOOK에 한 줄로 설명 |
| 15 | C | 카메라 배열 shape·dtype·유한값 검사, 프레임 밝기만으로는 부족 | 키트 서버와 `contract.py`가 행동 (16, 62)·관절 이름을 이미 검사 | 일부 채택. G2 프레임 검사에 "최대 밝기 ≥ 2"에 더해 "프레임 안 픽셀 표준편차 ≥ 2"(빈 화면 거르기). HoldPose는 로봇이 멈춰 있어 프레임 간 차이는 기준으로 쓸 수 없음 |
| 16 | C | 이름이 같아도 이미지·마운트·UID가 다르면 컨테이너를 재사용하지 않음 | — | 채택. 다르면 멈추고 알림(자동 삭제 안 함) |
| 17 | C | 경로는 B를 기본으로, 둘 다 통과할 때까지 conductor를 막지 않음 | — | 일부 채택. 선택 규칙은 그대로(G3 통과 → A, 아니면 B). 10:30이 넘으면 G2만 통과해도 출발 |
| 18 | G·C | T3(docker shim)는 미확인 환경용으로 새 장애 지점을 만듦. 보류 | — | 채택. T3 삭제. M 환경이면 RUNBOOK의 수동 절차 |
| 19 | G·C | T4(Python 사다리 + 시험)는 무거움. 셸 스크립트로 축소 | — | 채택. `scripts/site/preflight.sh`(단계 함수, `--from`, 로그·종료 코드) |
| 20 | C | 가짜 평가기로 Mac에서 G6 고리(장부, goal 완료, 시간 초과)를 미리 시험 | — | 채택. 11:17 이후 실제 Codex + 가짜 docker로 리허설 |
| 21 | G·C | 판단 기준을 미리 정함: 이미지 빌드 포기 시각, tmux 실패 시 exec 전환, 시간이 모자랄 때 G3·G4 생략 | — | 채택. 08:30 운영진 확인, 09:20 기반 이미지 pull이 안 끝났으면 운영진 요청. tmux 5분 실패 시 exec. 10:30이 넘으면 통과한 경로로 출발 |

## 코드 검수 (Gemini, 브랜치 diff) 와 자체 발견

| # | 지적 | 반영 |
|---|---|---|
| C1 | P3 `build && verify \|\| true`: 빌드가 실패해도 exit 0 | 검사만 묶음 `{ verify \|\| echo …; }` (Claude도 같은 것 발견) |
| C2 | A0: `codex exec`가 프롬프트를 출력에 다시 보여 줘 `READY`가 거기서 맞음(Claude 발견). `grep -q` + pipefail = SIGPIPE로 거짓 실패(Gemini) | 답 `42ZETA`가 프롬프트에 없음. 출력을 변수로 받고 종료 코드와 패턴을 따로 검사 |
| C3 | P5: 스모크 종료 코드를 무시. 큰 로그 + `grep -q` SIGPIPE | 종료 코드 0 + 표식. 로그는 `P5b.log` |
| C4 | P4: `sleep 3`은 엔트리포인트의 useradd와 경합. 숫자 uid는 `id`를 그냥 통과. 마운트 비교가 부분 일치 | 최대 60초 동안 `id -un` = 호스트 사용자를 기다림. 재사용은 outputs·assets·home 마운트를 공백 경계로 각각 비교 |
| C5 | `nohup` stdin이 비-TTY SSH를 붙잡음. 프로세스 치환 tee를 기다리지 않음 | `</dev/null`, rc 경로는 인자로. `main … \| tee`, `exit ${PIPESTATUS[0]}` |
| C6 | `--from P2`가 아무것도 안 돌고 exit 0 | P4·P5·P6만 받고 그 밖은 exit 2 |
| C7 | P6: harness.toml이 없으면 harness.run이 다른 경로를 봄 | 없으면 FAIL + 고칠 곳 |
| C8 | G6: 실패한 smoke 줄도 통과. complete인데 줄이 없으면 15분을 다 기다림 | 새 줄 중 s0-smoke ok·완료 행이 있어야 통과. complete면 바로 판정 |

## 머지 전 최종 검수 (Opus, `origin/main...harness/site-bringup`)

| # | 지적 | 확인 | 반영 |
|---|---|---|---|
| M1 | 동결 때 남은 평가 안 된 `policy/` 수정이 `git checkout -B final best/<id>`를 타고 넘어와 holdout 첫 실행이 커밋함 | scratch 저장소 재현(리뷰어), `snapshot`이 `add -A policy/` | RUNBOOK 7절: `checkout -f -B … && git clean -fdq -- policy tests/policy` |
| M2 | git 사용자 정보가 없는 호스트면 관문은 모두 통과하고 에이전트 실행만 전부 infra_fail(`snapshot` 커밋 실패). 시험은 `GIT_*` 환경변수로 가려짐 | `guard.snapshot`, `prepare_branch` 커밋 `check=False` | `guard.ensure_identity`: `git var GIT_COMMITTER_IDENT`가 실패하면 저장소 로컬 `user.name/email` 설정. snapshot 커밋 전·`prepare_branch` 시작 때 호출. 시험은 고치기 전 실패 확인 |
| M3 | 경로 A에서 `ASTRA_*`(단가·모델·한도)가 컨테이너로 안 넘어가 기본 단가로 집계 → $40/$50 한도가 늦게 걸림 | `build_argv`의 `-e` 목록, 경로 B만 `server_env` | 경로 B가 아니면 `ASTRA_*` 이름을 `-e`로 넘김(값은 환경에서, `ASTRA_LEDGER_PATH`는 기존 값 유지) |
| M4 | RUNBOOK 정리 목록에 장부 그림자(`../.dexbench-ralphthon-harness`)가 없어 리허설 장부가 되살아남 | `guard.state_dir` | RUNBOOK 3절에 `rm -rf` 추가 |
| M5 | 경로 가드가 HEAD 기준(에이전트가 `harness/`를 커밋하면 우회) | 맞음 | 보류: 에이전트가 커밋하지 않는 규칙 + conductor가 전략마다 root에서 하네스를 다시 가져옴. 대회 후 |
| M6 | conductor가 그림자 대신 실제 장부를 읽음 | 맞음, 다음 `harness.run`이 되돌림 | 보류(영향 작음) |
| M7 | s0-builtin smoke가 holdout 행 `train_0[0]` | `SLICES["holdout"]` = [0,10) | `[10, 11]`로. P6 prepare_only도 같은 행 |

`uv run pytest`: 154 passed.

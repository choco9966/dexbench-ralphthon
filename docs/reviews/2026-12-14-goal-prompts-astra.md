# 목표문·규칙 실행자 검토: Astra (2026-12-14)

`codex exec -m gpt-6-astra -s read-only`로 저장소(main, 573cc1e)를 읽게 하고, 내일 `/goal`로 무인 실행될 실행자 입장에서 검토를 받았다. 프롬프트: 헷갈리거나 멈출 지점, 고칠 문장, 빠진 정보, `/goal` 기능 가정, 긴 명령 대기 방법. "확인" 열은 Claude가 코드에서 본 근거다.

## 결정

| # | Astra 지적 | 확인 | 결정 |
|---|---|---|---|
| 1 | "목표 미달이어도 완료"와 런타임 한도(usage/budget)를 섞음 | conductor는 `usage_limited`→HALT, `budget_limited`→NEXT로 따로 처리하고 장부로 인계를 대신 씀 | AGENTS 12절: 목표는 "정해진 실험과 근거 있는 인계", 성능 미달은 `target_met`에, Codex 사용량·토큰 한도는 완료가 아님(conductor가 대신 인계). 종료 조건의 "예산·사용량 한도"를 "Astra 예산 한도(남은 일이 Astra뿐일 때)"로 |
| 2 | 셸 도구는 출력 대기(최초 30초, 이후 `write_stdin` 폴링)와 프로세스 제한이 따로라 "명령 시간 제한을 60분으로 준다"를 적용할 수 없음 | 실측: `codex exec "/goal …"`에서 `sleep 300`을 한 번 띄우고 "still running"으로 기다림(아래) | AGENTS 5절·G6 목표문: "한 번만 띄우고, 출력 대기가 먼저 돌아와도 같은 세션에서 끝날 때까지 기다린다. 실행 제한은 하네스가 관리(dev 10행은 시도당 60분, infra 재시도 1회)" |
| 3 | S2 "끝내 B를 못 넘으면 7절대로 되돌림"은 전략 자체 best로 되돌려 B보다 나쁜 정책을 남길 수 있음 | 7절은 `best/<strategy>`로 되돌림 | S2 목표문: `policy/`·`tests/policy/`를 `{{baseline_ref}}`로 되돌리고 추가한 파일도 지움 |
| 4 | S2 "strategy.toml의 verifier 플래그로 켜고 끈다"와 4절 "toml은 고정되어 반영 안 됨"이 충돌 | 4절이 맞음(`start/<id>` 태그) | S2 목표문: 고정된 `DEXBENCH_STRATEGY_FLAGS`의 verifier 값으로 읽고 toml은 고치지 않음 |
| 5 | S5 "1 에피소드 초기화·관측 정상"은 사실과 다름 | `h1_preflight`는 `--prepare_only`만 | S5 목표문: prepare_only만 통과, 초기화·관측은 첫 smoke에서 확인 |
| 6 | 8절 시간식의 `sec_per_episode` 출처와 S3 배율이 없음 | `too_late`: 상태 파일 값 → report 값, S3 × 1.5(`sec_ep_for`) | AGENTS 8절에 출처와 S3 × 1.5 추가 |
| 7 | 6절 "호출은 모두 장부에 한 줄"은 캐시 반환·거절과 맞지 않음 | `_cached`는 줄을 안 남김, 종료 코드 3도 안 남김 | AGENTS 6절: 실제로 시작된 실행만 줄이 남고 센다. 횟수는 장부의 전략·tier 줄로 |
| 8 | 마감 정보를 못 읽으면 `too_late`가 제한을 안 걸어 실행할지 모호 | 맞음. 다만 conductor 아래에서는 상태 파일이 항상 있음 | 기각: 사람이 수동으로 돌릴 때 막지 않으려는 동작 |
| 9 | paused를 에이전트가 스스로 풀 수 없음. `[STEER: RESUME]` 메시지와 런타임 재개는 다름 | conductor는 paused 2회 연속이면 resume steer 1회 | 보류: 해가 없고, paused는 사람이 멈춘 경우뿐이라 현장에서 사람이 판단. RUNBOOK 판단 목록으로 |
| 10 | 빠진 정보: 관측 형식(카메라 키·해상도·dtype), 제어 주기·청크 중 실행 개수, 경로 B 에피소드 경계, IK 계약, 프레임↔관절 시간 대응 | 키트 `dexbench_policy_server`와 DexBench 소스에 있음 | 현장에서 에이전트가 키트·DexBench 소스에서 읽음(문서 복제 안 함). 경로 B 에피소드 경계는 알려진 위험으로 남김(경로 A가 기본이고, A는 `reset()`이 불림) |

## /goal 동작 실측 (Mac, codex-cli 0.162.0, gpt-6-astra)

- `codex exec "/goal <문장>"`은 `~/.codex/goals_1.sqlite`의 `thread_goals`에 `active` 줄을 만든다.
- `/goal` 없이 목표문만 `codex exec`로 보낸 경우(G6 exec 드라이버)에도 에이전트가 목표를 만들어 `complete`로 끝냈다.
- G6 리허설(실제 Codex + 가짜 docker, exec 드라이버): PASS, 장부 +1(ok, 2/2), HANDOFF 작성, 20초.
- 긴 명령: 결과는 아래 "긴 명령 시험"에.

## 긴 명령 시험

`codex exec -m gpt-6-astra -s workspace-write "/goal 'sleep 300 && echo ok > slept.txt'를 한 번만 실행하고 끝나면 done.txt에 DONE을 쓰고 완료"` (11:17:46 시작):

- 명령은 한 번만 시작됐다(`command_execution` 1개, exit 0). 그동안 "still running"을 네 번 보고하며 기다렸다. `slept.txt` 11:22:46, `done.txt` 11:22:48.
- `thread_goals`: `complete`, `time_used_seconds` 302, `tokens_used` 1964.
- 대기 중 입력 토큰은 247,716개였고 그중 242,816개가 캐시였다. 출력은 841개. 확인할 때마다 문맥 전체를 다시 보내기 때문이다. 60분 dev 하나를 기다리면 입력이 이보다 약 12배 많아진다(대부분 캐시). Codex 사용량 한도를 쓰는 주된 원인이 될 수 있으니 현장에서 사용량을 지켜본다.
- 결론: 5분 명령은 한 번만 띄우고 끝까지 기다린다. 60분짜리는 실측하지 않았다. 하네스가 1분마다 진행 줄을 찍으므로 같은 방식으로 기다릴 것으로 본다.

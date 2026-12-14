# T3 코드 검수 기록 (2026-12-14)

대상: `harness/t3-run` (#20). 검수자 2명이 따로 봤고, Claude가 DexBench 원문과 시험으로 확인한 뒤 `harness/t3-review-fixes`에서 고쳤다.

| 지적 (C=Claude 검토 에이전트, G=Gemini) | 확인 | 처리 · 시험 |
|---|---|---|
| 이름 바꾸기 `R new\0old` 파싱 오류, `git rm --cached`로 하네스 파일 삭제·커밋 (C1, G3, G4) | 재현(검토 에이전트 scratch 저장소) | HEAD 기준(`ls-tree`), `git reset` 후 되돌림, 이름 바꾸기 두 경로 수집 · `test_rename_*`, `test_rm_cached_*` |
| 스테이징된 새 파일에서 `checkout HEAD` 크래시 (C2, G3) | 확인 | HEAD에 없으면 삭제 · `test_staged_new_file_*` |
| 장부 변조가 커밋·그림자도 수정 가능, 그림자 없을 때 과거 장부 소실 (C3, G2, G5) | 확인 | 그림자를 저장소 밖(`HARNESS_STATE_DIR`)으로, 처음 볼 때 기존 장부로 시딩, 원자적 쓰기, 심볼릭 링크 거부, 스냅샷은 허용 경로만 · `test_shadow_*` |
| 잘못된 trace 줄 하나로 실행 기록 소실 (C4) | 확인 | 줄 단위 검증 · `test_bad_trace_lines_*` |
| 경로 B에서 trace 환경변수가 서버에 안 감, `episode` 필드 정의 없음 (C5, G8) | 확인 | 서버 env에 전달, AGENTS 4절에 `episode` 추가 |
| 서버 stdout 파이프 가득 참·readline 무한 대기 (C6, G1) | 확인 | 로그 파일 + 마감 있는 폴링 |
| 재시도가 같은 출력 폴더 → `FileExistsError` (C7) | DexBench `model_run.py:191` 확인 | 시도마다 `a<n>/` · `test_retry_uses_a_fresh_output_dir` |
| 예상 못 한 예외면 장부 줄 없음, 깨진 줄에서 `_cached` 크래시 (C8, G2) | 확인 | 전체를 감싸 `infra_fail` 기록, 깨진 줄 건너뜀 |
| 등록 모델(pilot 20행)이 holdout 행을 dev 장부에 씀 (C9) | `protocol.cell_rows` 확인 | 등록 모델은 holdout/full tier만, S6을 /goal에서 제외 · `test_registered_model_only_on_hidden_tiers` |
| (run, index) 중복·bool 정규화 (C10, G7) | 타당 | 마지막 것만, bool로 · `test_parse_rows_dedupes_*` |
| 부분 완료가 `ok`로 캐시 (C11, G7) | 확인 | `incomplete` 상태, 캐시는 `ok`(전부 완료)만 · `test_incomplete_run_is_not_cached` |
| 코드 사본이 재사용·무시 파일 포함, `harness/` 누락, PYTHONPATH 덮어씀 (C11, G9) | 확인 | 매번 `git archive <sha> policy harness`, `sh -c`로 앞에 붙임 · `test_inproc_argv_*` |
| 에이전트가 strategy.toml로 시간 초과·경로 변경 (C12) | 타당 | `start/<id>` 태그에서 읽음 · `test_strategy_toml_read_from_start_tag` |
| 시간 초과 때 wait·pkill 시간 제한 없음, 로그 버림 (G10) | 확인 | wait, TERM→KILL 각 15 s 제한, `container_a<n>.log` |
| strategy 이름 경로 이탈 (G11) | 타당 | 정규식 검사 · `test_bad_strategy_id_refused` |
| 서버에 호스트 비밀 전부 전달, 토큰을 모든 경로에 전달 (G12) | 확인 | 서버 env 최소화(astra 플래그일 때만 키), 토큰은 server 경로만 · `test_server_env_*` |
| `docker_bin` 공백 경로 (G11) | 기각: 설정값이라 현장에서 공백 없는 경로를 씀 | — |
| 등록 모델 비용 장부 파싱 (G9) | 보류: 형식 미확인, S6은 사람이 실행 | RUNBOOK |

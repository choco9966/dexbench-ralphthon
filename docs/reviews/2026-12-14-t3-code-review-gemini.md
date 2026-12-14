1. **정책 서버 stdout 파이프 교착 및 기동 타임아웃 무력화** — `harness/run.py:251-258`
   - 실패 시나리오: `_Server.__init__`이 `stdout=subprocess.PIPE, stderr=subprocess.STDOUT`으로 띄운 뒤 `"Server ready"` 한 줄만 읽고 파이프를 더 이상 읽지 않음. 평가 중 `/predict` 로그·경고가 파이프 버퍼(16–64KB)를 채우면 서버가 `write()`에서 블로킹되어 타임아웃까지 전체 실행이 멈춤. 기동 중 `readline()`도 블로킹이라 줄바꿈 없이 걸리면 `deadline` 검사 자체가 실행되지 않음(`fake/docker.py`가 서버를 호출하지 않아 테스트가 놓침).
   - 수정안: 서버 출력을 `runs/<run_id>/server.log` 파일로 리다이렉트(또는 백그라운드 스레드로 상시 drain)하고, 기동 대기는 `select.select`에 남은 `deadline`을 넘겨 폴링한다.

2. **기존 장부 전량 소실, 비원자적 복원, 손상 행 영구 크래시** — `harness/guard.py:68-86`, `harness/run.py:230-238`
   - 실패 시나리오: `results/dev.jsonl`에 기존 N건이 있는데 `runs/ledger_shadow/dev.jsonl`이 없는 상태(`runs/` 정리·초기 시드)이거나 직전 `append_ledger`가 `ledger`만 쓰고 중단되면, 다음 `append_ledger`는 shadow에 1줄만 추가하고 그다음 `restore_ledgers`가 `ledger != shadow`로 판단해 `ledger.write_bytes(shadow.read_bytes())`로 과거 N건을 영구 삭제함. 또한 비원자적 `write_bytes` 도중 크래시하면 빈 파일이 되고, `_cached()`의 `json.loads(line)`은 빈 줄/깨진 줄 예외 처리가 없어 이후 모든 실행이 즉시 크래시함.
   - 수정안: `append_ledger` 전에 shadow가 없고 ledger가 있으면 먼저 동기화하며, 임시 파일+`fsync`+`os.replace`로 원자적 기록하고 `_cached()`에서 빈 줄과 `JSONDecodeError`를 건너뛴다.

3. **`git ls-files` 오용으로 `git rm` 삭제 영구 커밋 및 `git add` 크래시** — `harness/guard.py:34-41, 51-57`
   - 실패 시나리오: `git ls-files -z`는 `HEAD`가 아니라 인덱스를 조회함. 에이전트가 `git rm harness/run.py`(또는 `--cached`)를 실행하면 `tracked`에서 빠져 `revert_outside`가 복구 대신 `unlink`로 파일을 지우고, 이어진 `snapshot()`의 `git commit`이 `harness/run.py` 삭제를 영구 커밋함. 반대로 허용 경로 밖 신규 파일을 `git add evil.py`로 스테이징하면 `tracked`에 포함되어 `git checkout HEAD -- evil.py`가 `CalledProcessError`로 하네스를 중단시킴.
   - 수정안: 기준 목록을 `git ls-tree -r --name-only -z HEAD`로 바꾸고, 허용 경로 밖 변경은 `git reset HEAD -- <path>` 후 HEAD에 있으면 `git checkout HEAD -- <path>`, 없으면 `unlink`한다.

4. **이름 바꾸기(`R`/`C`) 파싱 깨짐으로 가드 우회·무관 파일 삭제** — `harness/guard.py:17-23, 35-41`
   - 실패 시나리오: `git status --porcelain -z`에서 스테이징된 이름 바꾸기/복사는 `R  new_path\0old_path\0` 두 토큰을 출력함. `entry[3:]`가 두 번째 토큰 `old_path` 앞 3글자까지 잘라(`harness/run.py` → `ness/run.py`), 원본 삭제가 복구되지 않은 채 `snapshot()`에 커밋되고, 잘린 이름이 다른 파일과 우연히 겹치면 그 파일을 되돌리거나 삭제함.
   - 수정안: NUL 분리 토큰을 인덱스로 순회해 상태(`entry[:2]`)에 `R`/`C`가 있으면 다음 토큰을 자르지 않고 원본 경로 그대로 수집해 양쪽 모두 허용 경로 밖이면 되돌린다.

5. **심볼릭 링크·`runs/` gitignore·초기 `results/` 위조로 가드 및 장부 우회** — `harness/guard.py:35-41, 64-85`, `harness/run.py:306-309`
   - 실패 시나리오: `policy/` 안에 심볼릭 링크(`ln -s ../results/holdout.jsonl policy/leak`)를 넣으면 가드를 통과해 커밋되고, `inproc`의 `shutil.copytree`(기본 `symlinks=False`)가 링크 대상을 컨테이너 마운트 경로로 복사함. 또한 `runs/`가 `.gitignore`라 에이전트가 `runs/ledger_shadow/*.jsonl`을 직접 수정·삭제해도 `git status`에 안 잡히며, 첫 실행 전 위조 `results/dev.jsonl`을 두면 `HARNESS_OWNED`로 보호되어 `_cached()`가 가짜 `ok`를 반환하고, `results/dev.jsonl`을 심볼릭 링크로 바꾸면 `restore_ledgers`/`append_ledger`가 링크 대상 파일을 덮어씀.
   - 수정안: 허용 경로 내 심볼릭 링크를 `revert_outside`에서 거부·삭제하고, shadow는 리포지토리 밖 별도 디렉터리에 두며 `restore_ledgers`/`append_ledger`에서 `is_symlink()` 차단 및 shadow에 없는 `results/` 파일을 정리한다.

6. **허용 디렉터리 삭제 시 리포지토리 전체 스테이징 및 비허용 디렉터리 크래시** — `harness/guard.py:39-40, 51-61`
   - 실패 시나리오: `allowed_existing()`이 디스크에 존재하는 경로만 반환하므로 `rm -rf policy` 시 삭제가 `git add -A`에서 누락되고, 허용 경로 세 곳이 모두 없으면 `git add -A --`가 경로 인자 없이 실행되어 `results/` 포함 리포지토리 전체를 스테이징·커밋함. 또한 허용 경로 밖에 중첩 `.git` 디렉터리 같은 untracked 디렉터리가 생기면 `(repo / path).unlink()`가 `IsADirectoryError`/`PermissionError`로 중단됨.
   - 수정안: `allowed` 중 디스크나 `HEAD`/인덱스에 존재하는 경로만 넘기되 비어 있으면 `git add`를 건너뛰고, 비허용 untracked 디렉터리는 `shutil.rmtree`로 제거한다.

7. **성공 수 오집계, 부분 실패 `ok` 영구 캐싱, 재시도 출력 오염** — `harness/run.py:169-181, 216-218, 300, 316-342`, `tests/test_run.py:76-78`
   - 실패 시나리오: ① `run_cell`은 `done`이 1건만 있어도 `status == "ok"`로 기록해 `_cached`에 영구 고정함(`tests/test_run.py:76-78`이 2건 중 1건 완료를 `ok`로 단언해 결함을 은폐). ② `parse_rows`가 `episode_results*.jsonl`을 `(run, index)` 중복 제거 없이 합산하고, `run_id`가 초 단위라 같은 초 중복 실행이나 attempt 2 재시도 시 직전 깨진 줄(개행 없음)이 남은 동일 `out_h`에 이어 써 에피소드가 유실·중복 집계됨. ③ `RunRecord.successes`는 `is True`만 세고 `failures_markdown`은 truthy를 써서 `1`/`0` 출력 시 장부(0)와 리포트가 불일치함.
   - 수정안: `completed < planned`면 `status="infra_fail"`로 기록해 캐싱을 막고, `run_id`에 랜덤 접미사 부여 및 재시도 전 `out_h` 초기화, `parse_rows`에서 `(run, index)` 중복 제거와 `bool` 정규화를 적용한다.

8. **호스트 `_Server`에 `DEXBENCH_TRACE_PATH` 미전달 및 trace 인덱스 밀림** — `harness/run.py:148, 251, 331-333`
   - 실패 시나리오: `server` 경로에서 정책은 호스트 `_Server`에서 실행되는데 `DEXBENCH_TRACE_PATH`는 `docker exec` 컨테이너에만 전달되어 실제 운영 시 `policy_trace.jsonl`이 생성되지 않음(`fake/docker.py`가 fixture를 복사해 테스트가 못 잡음). 또한 `for i, row in enumerate(done): trace.get(i)`는 깨진 줄이 건너뛰어지거나 `run_dir` 정렬 순서가 실행 순서와 다르면 실패 원인이 다른 에피소드로 밀려 매핑됨.
   - 수정안: `_Server`에 호스트 경로 `DEXBENCH_TRACE_PATH={out_h / "policy_trace.jsonl"}`를 전달하고, trace는 순번 `i` 대신 `(run, replay_source_record_index)` 키로 조인한다.

9. **`inproc`·`registered` 경로의 잘못된 인자 및 누락 로직** — `harness/run.py:116-120, 151-162, 306-309, 340`
   - 실패 시나리오: `inproc`은 `-e PYTHONPATH={out_c}/code/{sha}`로 컨테이너 기존 `PYTHONPATH`를 덮어써 Isaac Sim/DexBench 임포트를 깨고, `copytree`가 `policy/`만 복사해 `harness.contract`를 쓰는 정책이 `ModuleNotFoundError`로 실패함(`test_run.py`에 `inproc` 테스트 없음). `registered`는 `cost_budget_usd` 미설정 시 `--set cost_budget_usd=None`을 넘기고, `--slices` 없이 전체를 돌면서 `planned_rows`는 모든 tier에 `20`을 반환하며 `astra_cost_ledger.jsonl`을 읽지 않아 `astra_calls`/`astra_usd`가 항상 0임.
   - 수정안: `inproc`은 `harness/`도 함께 복사하고 기존 `PYTHONPATH` 앞에 추가하며(`inproc` 테스트 추가), `registered`는 `cost_budget_usd is not None`일 때만 `--set`을 넘기고 cost ledger 파싱과 실제 계획 행 수를 반영한다.

10. **타임아웃 시 컨테이너 GPU 자식 프로세스 잔존·`pkill` 무제한 대기·로그 폐기** — `harness/run.py:275-285`
    - 실패 시나리오: 타임아웃 시 `proc.kill()` 후 `proc.wait()`가 없어 좀비가 남고, `docker exec ... pkill -f run_id`는 `SIGTERM`만 보내며 `timeout`이 없어 docker 지연 시 영구 대기함. `run_benchmark_cell.py`가 띄운 Isaac Sim/Arena 자식 cmdline에 `run_id`가 없으면 종료되지 않아 GPU 메모리를 점유한 채 이후 무인 실행을 연쇄 OOM 시키며, `stdout/stderr=DEVNULL`로 원인 파악도 불가능함.
    - 수정안: `proc.kill(); proc.wait(timeout=5)`를 호출하고, 컨테이너 명령을 새 프로세스 그룹(`setsid`)으로 실행해 PGID 기록 후 `SIGTERM`→유예→`SIGKILL`(`subprocess.run(..., timeout=15)`)으로 정리하며 출력을 `runs/<run_id>/container.log`에 기록한다.

11. **공백 경로 깨짐, `--strategy` 경로 순회·정규식 주입, `server_host` 설정 누락** — `harness/run.py:106, 153, 281, 300, 355-363`, `harness/guard.py:13-14`, `tests/conftest.py:67`
    - 실패 시나리오: `shlex.split(cfg.docker_bin)`은 공백 포함 실행 경로(예: 공백 있는 경로의 `sys.executable`이나 Docker 바이너리)를 쪼개 `FileNotFoundError`를 냄. `--strategy`에 `../..`나 정규식 문자(`.*`) 검증이 없어 `strategies/../`로 상위 경로가 허용·스테이징되거나 `runs/{run_id}`·`out_h`가 경로를 이탈하고 `pkill -f run_id`가 엉뚱한 프로세스를 죽일 수 있음. `config_from_env`에 `server_host`가 빠져 비-host 네트워크 도커에서 `127.0.0.1` 연결도 불가함.
    - 수정안: `docker_bin`을 `list[str]` 또는 단일 경로로 다루고, `--strategy`를 `^[a-zA-Z0-9._-]+$`로 검증하며 `config_from_env`에서 `server_host`를 읽도록 추가한다.

12. **에이전트 정책에 호스트 비밀(`OPENAI_API_KEY` 등) 노출·토큰 파일 누수·무력한 토큰 테스트** — `harness/run.py:148-150, 244-258, 272`, `tests/test_run.py:87-88`
    - 실패 시나리오: `_Server`가 호스트 전체 `os.environ`(`OPENAI_API_KEY`, git/클라우드 토큰 등)을 그대로 물려받아 에이전트가 수정한 `policy/`를 실행하고, `build_argv`도 `registered` 외 모든 전략 컨테이너에 `OPENAI_API_KEY`와 `DEXBENCH_POLICY_API_TOKEN`을 무조건 주입함. `Popen` 실패 시 `mkdtemp`의 토큰 파일이 `/tmp`에 정리되지 않고 남으며, `tests/test_run.py:87-88`은 `"test"`와 `"token"` 문자열만 검사해 실제 `secrets.token_hex(16)` 값이 `argv`에 누출되어도 통과함.
    - 수정안: `OPENAI_API_KEY`는 `registered`에만, `DEXBENCH_POLICY_API_TOKEN`은 `server`에만 전달하고 `_Server`에는 최소 허용 환경변수만 넘기며, `mkdtemp` 이후 예외 시 `shutil.rmtree`로 정리하고 테스트에서는 고정 토큰 값을 주입해 `argv` 부재를 검증한다.

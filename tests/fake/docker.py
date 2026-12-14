#!/usr/bin/env python3
"""Fake docker: logs argv, copies a fixture into the run's output, optionally sleeps."""
import json, os, shlex, shutil, sys, time
from pathlib import Path

argv = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps({"argv": argv, "env_token_set": bool(os.environ.get("DEXBENCH_POLICY_API_TOKEN"))}) + "\n")
if "pkill" in argv:
    sys.exit(0)
if os.environ.get("FAKE_SLEEP"):
    time.sleep(float(os.environ["FAKE_SLEEP"]))
if "--output" not in argv and argv and "--output" in argv[-1]:  # path A: sh -c '... --output X ...'
    argv = argv[:-1] + shlex.split(argv[-1].split(" exec ", 1)[-1])
out = argv[argv.index("--output") + 1]
host = Path(out.replace(os.environ["FAKE_CONTAINER_ROOT"], os.environ["FAKE_HOST_ROOT"], 1))
fixture = os.environ.get("FAKE_FIXTURE")
if fixture:
    shutil.copytree(fixture, host, dirs_exist_ok=True)
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))

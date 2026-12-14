#!/usr/bin/env python3
"""Fake docker for scripts/site: `inspect` answers from FAKE_STATE (none | match | other | dead), `run` is logged,
`exec` runs the command on this machine with the container paths mapped to FAKE_DEX / FAKE_TMP."""
import json, os, subprocess, sys

argv = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(argv) + "\n")
state = os.environ.get("FAKE_STATE", "none")
if argv[0] == "inspect":
    if state in ("none", "dead") and not os.path.exists(os.environ["FAKE_LOG"] + ".started"):
        sys.exit(1)
    fmt = argv[argv.index("-f") + 1] if "-f" in argv else ""
    if "Running" in fmt:
        print("false" if state == "dead" else "true")
    elif "Image" in fmt:
        print(os.environ["FAKE_IMAGE"] if state != "other" else "someone/else:1")
    elif "Mounts" in fmt:
        dex, home = os.environ["FAKE_DEX"], os.environ["HOME"]
        print(f"{home}/.cache/dexbench_arena/external/home {dex}/assets {dex}/outputs {dex}/outputs/db_conditions ")
    sys.exit(0)
if argv[0] == "run":
    open(os.environ["FAKE_LOG"] + ".started", "w").close()
    sys.exit(0)
if argv[0] == "logs":
    print("sleep: missing operand")
    sys.exit(0)
if argv[0] == "exec" and "FAKE_EXEC_STDOUT" in os.environ:   # stand in for /isaac-sim/python.sh
    print(os.environ["FAKE_EXEC_STDOUT"])
    smoke = any("dexbench-smoke-simulation" in a for a in argv)
    sys.exit(int(os.environ.get("FAKE_SMOKE_RC" if smoke else "FAKE_EXEC_RC", "0")))
if argv[0] == "exec":
    rest, i = argv[1:], 0
    while rest[i].startswith("-"):
        i += 2
    cmd = rest[i + 1:]
    ws, tmp = "/workspaces/dexbench_arena", os.environ["FAKE_TMP"]
    cmd = [c.replace(ws, os.environ["FAKE_DEX"]).replace("/tmp/Assets", tmp + "/Assets") for c in cmd]
    os.makedirs(tmp + "/Assets", exist_ok=True)
    sys.exit(subprocess.run(cmd, env={**os.environ, "HOME": tmp}).returncode)
sys.exit(0)

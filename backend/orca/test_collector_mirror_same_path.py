"""回归: CONSOLE_DATA_DIR 钉空间目录时 SESSIONS==SPACE_SESSIONS,
_collector_cmd 不得传同路径 --mirror-out (2026-12-21 collector 停摆)。"""
import importlib.util, os, subprocess, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent

def load(env):
    code = (
        "import importlib.util,json;"
        f"spec=importlib.util.spec_from_file_location('r',{str(HERE/'refresh.py')!r});"
        "m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);"
        "print(json.dumps(m._collector_cmd(watch=True)))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env={**os.environ, **env}, timeout=60)
    assert r.returncode == 0, r.stderr
    import json; return json.loads(r.stdout.strip().splitlines()[-1])

def test_same_path_omits_mirror(tmp_path=None):
    space = Path.home() / "workspace/goals/second-chance/work/orca-trial"
    cmd = load({"CONSOLE_DATA_DIR": str(space)})
    assert "--mirror-out" not in cmd, cmd

def test_distinct_path_keeps_mirror():
    cmd = load({"CONSOLE_DATA_DIR": str(HERE.parent / "data")})
    assert "--mirror-out" in cmd, cmd

if __name__ == "__main__":
    test_same_path_omits_mirror(); test_distinct_path_keeps_mirror()
    print("2/2 ok")

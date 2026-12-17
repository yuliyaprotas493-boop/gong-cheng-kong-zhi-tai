"""Generate a restricted public-key entry for manual host installation."""
import argparse
import base64
from pathlib import Path
import re
import shlex
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mobile_goal import wake, ChannelTasks


def entry(config, goal_id, public_key, owner=False):
    if not Path(config).is_absolute():
        raise ValueError
    kind, encoded, *_ = public_key.split()
    blob = base64.b64decode(encoded, validate=True)
    if kind != "ssh-ed25519" or len(blob) != 51 or not blob.startswith(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"):
        raise ValueError("expected Ed25519 public key")
    cfg = wake.read_config(config)
    row = next(r for r in cfg["goals"] if r["id"] == goal_id)
    digest = wake.authorization_digest(cfg["db"], ChannelTasks(cfg["db"]).get_task(goal_id))
    if row["authorizationDigest"] != digest:
        raise ValueError("enrollment changed")
    args = [sys.executable, "-I", "-B", str(Path(__file__).resolve().with_name("mobile_goal.py")),
            config, goal_id, digest]
    if owner:
        args.append("--owner")
    cmd = shlex.join(args)
    if re.search(r'[\x00-\x1f"\\]', cmd):
        raise ValueError("unsupported forced command path")
    return f'restrict,command="{cmd}" {kind} {encoded}'


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config")
    parser.add_argument("goal")
    parser.add_argument("public_key",type=Path)
    parser.add_argument("--owner",action="store_true")
    args = parser.parse_args()
    print(entry(args.config,args.goal,args.public_key.read_text(),args.owner))

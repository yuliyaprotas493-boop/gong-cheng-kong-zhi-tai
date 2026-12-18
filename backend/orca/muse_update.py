"""Host timer wrapper for a dedicated clean main checkout. Never resets local edits."""
import argparse
import fcntl
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
REPO = "github.com/yuliyaprotas493-boop/gong-cheng-kong-zhi-tai"
ORIGINS = {"https://" + REPO, "https://" + REPO + ".git", "git@" + REPO.replace("/", ":", 1) + ".git"}


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, text=True, check=True, timeout=90,
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()


def update(root):
    if git(root, "remote", "get-url", "origin") not in ORIGINS:
        raise ValueError("unexpected origin")
    if git(root, "symbolic-ref", "--short", "HEAD") != "main":
        raise ValueError("main checkout required")
    head = git(root, "rev-parse", "HEAD")
    if git(root, "status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("local changes")
    git(root, "fetch", "--no-tags", "--no-write-fetch-head", "origin", "refs/heads/main:refs/muse/upstream")
    target = git(root, "rev-parse", "refs/muse/upstream")
    if head != target:
        git(root, "merge-base", "--is-ancestor", head, target)
        if (git(root, "symbolic-ref", "--short", "HEAD") != "main"
                or git(root, "rev-parse", "HEAD") != head or git(root, "status", "--porcelain")):
            raise ValueError("checkout changed")
        git(root, "merge", "--ff-only", "--no-overwrite-ignore", target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--db", type=Path, help="also run one inspection after update")
    parser.add_argument("--channel", help="keep existing three-step weekly timer scope")
    parser.add_argument("--allow-subscription", action="store_true")
    args = parser.parse_args()
    if args.channel is not None and (not args.channel.strip() or args.db is None):
        parser.error("legacy inspection requires a channel and database")
    root = args.data_dir.resolve()
    if (root == ROOT or ROOT in root.parents) and root != ROOT / "backend" / "data":
        parser.error("keep private data outside the checkout")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / ".muse-update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            print("main", update(ROOT), flush=True)
        except subprocess.CalledProcessError as error:
            if error.cmd[1] != "fetch":
                raise SystemExit("update blocked; check checkout and history") from None
            print("fetch unavailable; using installed version", file=sys.stderr)
        except subprocess.TimeoutExpired as error:
            if error.cmd[1] != "fetch":
                raise
            print("fetch timeout; using installed version", file=sys.stderr)
        base = ROOT / "backend"
        if args.db:
            command = ([str(base / "orca/muse_duties.py"), "--channel", args.channel]
                       if args.channel else [str(base / "orca/muse_space.py"), "tick"])
            command += ["--db", str(args.db.resolve()), "--data-dir", str(root)]
            if args.allow_subscription:
                command.append("--allow-subscription")
        else:
            command = ["-c", "import organization,sys; organization.load_or_initialize(sys.argv[1])", str(root)]
        subprocess.run([sys.executable, *command], cwd=base / "collector", check=True)


if __name__ == "__main__":
    main()

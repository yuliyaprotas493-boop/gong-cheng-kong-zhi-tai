"""Temporary linked Git worktrees with private indexes and read-only base objects."""
import os
from pathlib import Path
import subprocess
import tempfile

import engineering_artifact as ea


def verify(repo, base, files, patch, guard, parent=None, finish=None):
    """Apply a reviewed patch in a fresh Git index. Never run project commands."""
    if guard() is not True:
        raise ValueError("authorization changed")
    objects = ea.git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects").decode().strip()
    if os.pathsep in objects or not Path(objects).is_absolute():
        raise ValueError("unsupported object path")
    with tempfile.TemporaryDirectory(prefix="department-git-", dir=parent) as tmp:
        root = Path(tmp)
        env = dict(PATH=os.environ["PATH"], HOME=tmp, GIT_CONFIG_NOSYSTEM="1",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1",
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=objects)

        def git(cwd, *args, data=None):
            return subprocess.run(["git", "--literal-pathspecs", "--no-replace-objects",
                                   "-c", "core.hooksPath=/dev/null", *args], cwd=cwd, env=env,
                                  input=data, capture_output=True, timeout=30, check=True).stdout

        fmt = "sha256" if len(base) == 64 else "sha1"
        git(root, "init", "--bare", "--template=", "--object-format=" + fmt, "private.git")
        tree = root / "worker"
        git(root / "private.git", "worktree", "add", "--detach", "--no-checkout", str(tree), base)
        git(tree, "read-tree", base)
        git(tree, "apply", "--cached", "-p2", "-", data=patch)
        paths = git(tree, "diff", "--cached", "--no-renames", "--name-only", "-z", base)
        if set(paths.decode().split("\0")[:-1]) != set(files):
            raise ValueError("unexpected workspace changes")
        for path, (_, content) in files.items():
            if git(tree, "show", ":" + ea.safe_path(path)) != content:
                raise ValueError("workspace content mismatch")
        if guard() is not True:
            raise ValueError("authorization changed")
        tree_id = git(tree, "write-tree").decode().strip()
        if finish is not None:
            return finish(tree, tree_id, git, env)
        return tree_id

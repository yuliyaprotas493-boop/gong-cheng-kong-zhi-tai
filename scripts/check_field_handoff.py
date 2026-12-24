"""Read-only inventory of the fifteen announced deliveries. Never check out or execute a delivery."""
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BRANCHES = (
    ("c-stage/c2-intent", "a568762", "b846e31", "fixtures/c-stage/intent/"),
    ("c-stage/c4-institutes", "a568762", "b4a72cd", "docs/c-stage/institutes/"),
    ("c-stage/c8-journeys", "a568762", "9e35145", "fixtures/c-stage/journeys/"),
    ("c-stage/c1c5-graph", "a568762", "3c04bde", "src/c-stage/graph/"),
    ("c-stage/c3c7-comparison", "a568762", "738a9c8", "src/c-stage/comparison/"),
    ("field/01-intent", "b48e37d", "3d71ff1", None),
    ("field/02-usability", "b48e37d", "31d2028", None),
    ("field/03-recovery", "b48e37d", "c847aff", None),
    ("field/04-delivery", "b48e37d", "353a735", None),
    # Only the commit IDs were supplied for these six deliveries.
    *((None, "414c077", sha, None) for sha in
      ("5e4de4c", "4172cd1", "3e7af02", "f39b6a2", "fa02d08", "2a04437")),
)


def inspect(root, branch, base, expected, prefix):
    def git(*args, optional=False):
        result = subprocess.run(["git", "--no-replace-objects", *args], cwd=root,
                                capture_output=True, check=False)
        if optional and result.returncode == 1:
            return ""
        result.check_returncode()
        return result.stdout.decode().rstrip("\n")

    row = dict(branch=branch, base=base, expected=expected)
    if branch is None:
        candidates = git("rev-parse", "--disambiguate=" + expected).splitlines()
        if len(candidates) != 1:
            return dict(row, state="ambiguous" if candidates else "missing")
        refs = git("for-each-ref", "--format=%(refname)", "--points-at=" + candidates[0],
                   "refs/heads/", "refs/remotes/origin/").splitlines()
        row["refs"] = refs
        tips = set(candidates) if refs else set()
    else:
        tips = {git("rev-parse", "--verify", "--quiet", ref + branch + "^{commit}", optional=True)
                for ref in ("refs/heads/", "refs/remotes/origin/")} - {""}
    if not tips:
        return dict(row, state="missing")
    if len(tips) != 1:
        return dict(row, state="diverged")
    tip, = tips
    row["head"] = tip
    if git("rev-parse", "--verify", "--quiet", expected + "^{commit}", optional=True) != tip:
        return dict(row, state="unexpected_head")
    start = git("rev-parse", "--verify", base + "^{commit}")
    if git("merge-base", start, tip, optional=True) != start:
        return dict(row, state="wrong_base")
    paths = git("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", start, tip).split("\0")[:-1]
    if not paths:
        return dict(row, state="empty")
    row["files"] = paths
    if prefix and not all(path.startswith(prefix) for path in paths):
        return dict(row, state="out_of_scope")
    # No path contract was supplied for 01–10. All deliveries require human review.
    return dict(row, state="review_required")


if __name__ == "__main__":
    rows = [inspect(ROOT, *spec) for spec in BRANCHES]
    for number, row in enumerate(rows[5:], 1):
        row["station"] = f"{number:02}"
        if number == 9:
            row["review"] = "Compare every quoted UI string against current src before adoption"
    print(json.dumps(rows, indent=2, ensure_ascii=False))
    raise SystemExit(0 if all(r["state"] == "review_required" for r in rows) else 1)

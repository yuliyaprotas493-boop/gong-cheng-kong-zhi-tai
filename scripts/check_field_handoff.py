"""Read-only inventory of the fifteen announced deliveries. Never check out or execute a delivery."""
import argparse
import json
from pathlib import Path
import subprocess
import re

ROOT = Path(__file__).resolve().parents[1]
# Pinned against the delivered bundle. Later six refs may have short producer aliases.
C_BASE = "a568762a9f926282b2cacefb85f616513f4cc892"
FIELD_BASE = "b48e37df53fb9cb8ab7dac975c338a9737e1a3a1"
LATER_BASE = "414c077ba7cf6360680621babeb20e7ab6a93ee7"
BRANCHES = (
    ("c-stage/c2-intent", C_BASE, "b846e317910d9c1d0eda00871bb5e1c29aff6fe8", "fixtures/c-stage/intent/"),
    ("c-stage/c4-institutes", C_BASE, "b4a72cdc9e316f275ab0902e619bb7eaf737fc06", "docs/c-stage/institutes/"),
    ("c-stage/c8-journeys", C_BASE, "9e351458257344fc133edc9664ab0bc355d640dc", "fixtures/c-stage/journeys/"),
    ("c-stage/c1c5-graph", C_BASE, "3c04bde3990768ebdd2e57a2afce0bd955feb719", "src/c-stage/graph/"),
    ("c-stage/c3c7-comparison", C_BASE, "738a9c805b7f5002d57eba5ae0cc2236a01260fc", "src/c-stage/comparison/"),
    ("field/01-intent", FIELD_BASE, "3d71ff1426534778c4b37febfe144c98cc52ed7f", "fixtures/field/intent/"),
    ("field/02-usability", FIELD_BASE, "31d2028905049c460b7dd1db0e4fc0ff9d73d3d9", "docs/field/usability/"),
    ("field/03-recovery", FIELD_BASE, "c847affe2cb22886505cda7b8907438dcb6c348e", "fixtures/field/recovery/"),
    ("field/04-delivery", FIELD_BASE, "353a735bfd3af98986067cb3f1dbb141556922a5", "fixtures/field/delivery/"),
    ("field/05-multiturn", LATER_BASE, "5e4de4c47c28ebfa2fdae86640a87353ad4305d9", "fixtures/field/multiturn/"),
    ("field/06-institutes", LATER_BASE, "4172cd19d76314b02a59fd58ef6257883c60a976", "fixtures/field/institute-conflicts/"),
    ("field/07-preference", LATER_BASE, "3e7af0217bc55ebfaafe987858a0b64178bc2c6b", "fixtures/field/preference-learning/"),
    ("field/08-longrun", LATER_BASE, "f39b6a2f9a783f5fa93da42c4c595c16535da7c5", "fixtures/field/longrun/"),
    ("field/09-copy", LATER_BASE, "fa02d084ec9aa0e0280ad3223285d3f003101030", "docs/field/copy/"),
    ("field/10-acceptance", LATER_BASE, "2a044375e6f901e8d6f19c251caa1edb16f1661b", "fixtures/field/user-acceptance/"),
)


LEGACY_NAMES = {branch: branch.split("-")[0] for branch, base, _, _ in BRANCHES if base == LATER_BASE}


def in_scope(path, prefix):
    # Git tree paths use "/" irrespective of the checkout platform.
    def clean(s):
        return bool(s) and "\\" not in s and all(part not in ("", ".", "..") for part in s.split("/"))
    return bool(prefix and prefix.endswith("/") and clean(prefix[:-1]) and clean(path)
                and path.startswith(prefix))


def inspect(root, branch, base, expected, prefix):
    def git(*args, optional=False):
        result = subprocess.run(["git", "--no-replace-objects", *args], cwd=root,
                                capture_output=True, check=False)
        if optional and result.returncode == 1:
            return ""
        result.check_returncode()
        return result.stdout.decode().rstrip("\n")

    row = dict(branch=branch, base=base, expected=expected)
    if not all(re.fullmatch(r"[0-9a-f]{40}", pin) for pin in (base, expected)):
        return dict(row, state="invalid_pin")
    names = (branch, LEGACY_NAMES[branch]) if branch in LEGACY_NAMES else (branch,)
    # A same-object ref with another name is not evidence of a registered lane.
    tips = {git("rev-parse", "--verify", "--quiet", namespace + name + "^{commit}", optional=True)
            for namespace in ("refs/heads/", "refs/remotes/origin/") for name in names} - {""}
    if not tips:
        return dict(row, state="missing")
    if len(tips) != 1:
        return dict(row, state="diverged")
    tip, = tips
    row["head"] = tip
    if expected != tip:
        return dict(row, state="unexpected_head")
    start = git("rev-parse", "--verify", "--quiet", base + "^{commit}", optional=True)
    if not start:
        return dict(row, state="missing_base")
    if git("merge-base", start, tip, optional=True) != start:
        return dict(row, state="ancestry_unverified" if git("rev-parse", "--is-shallow-repository") == "true"
                    else "wrong_base")
    paths = git("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", start, tip).split("\0")[:-1]
    if not paths:
        return dict(row, state="empty")
    row["files"] = paths
    if not all(in_scope(path, prefix) for path in paths):
        return dict(row, state="out_of_scope")
    # Provenance and scope only: never turn these checks into product acceptance.
    return dict(row, state="review_required")


def bundle_cover(root, bundle, specs=BRANCHES):
    """Read the transport envelope only; never fetch, check out, execute, or publish it."""
    pins = {branch: pin for branch, _, pin, _ in specs}
    names = {"refs/heads/" + branch: branch for branch in pins}
    names.update({"refs/heads/" + old: branch for branch, old in LEGACY_NAMES.items() if branch in pins})
    def read(action):
        return subprocess.run(["git", "--no-replace-objects", "bundle", action, str(Path(bundle).resolve())],
                              cwd=root, capture_output=True)
    listing = read("list-heads")
    if listing.returncode:
        return dict(state="invalid_bundle")
    seen, extra, duplicate, mismatch = set(), [], [], []
    for line in listing.stdout.decode("utf-8", errors="backslashreplace").splitlines():
        oid, _, name = line.partition(" ")
        branch = names.get(name)
        if branch is None:
            extra.append(name)
            continue
        if branch in seen:
            duplicate.append(branch)
        if pins[branch] != oid:
            mismatch.append(branch)
        seen.add(branch)
    missing = sorted(pins.keys() - seen)
    verified = read("verify").returncode == 0
    return dict(state="cover_verified" if verified and not (missing or extra or mismatch or duplicate)
                else "cover_not_verified", git_verified=verified, missing=missing, unexpected=sorted(extra),
                wrong_head=sorted(mismatch), duplicate=sorted(duplicate), declared=len(seen))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bundle", type=Path, help="Preflight a complete 15-lane bundle without importing it")
    opts = ap.parse_args()
    if opts.bundle:
        cover = bundle_cover(ROOT, opts.bundle)
        print(json.dumps(cover, ensure_ascii=False))
        raise SystemExit(0 if cover["state"] == "cover_verified" else 1)
    rows = [inspect(ROOT, *spec) for spec in BRANCHES]
    for number, row in enumerate(rows[5:], 1):
        row["station"] = f"{number:02}"
        if number == 9:
            row["review"] = "Compare every quoted UI string against current src before adoption"
    print(json.dumps(rows, indent=2, ensure_ascii=False))
    raise SystemExit(0 if all(r["state"] == "review_required" for r in rows) else 1)

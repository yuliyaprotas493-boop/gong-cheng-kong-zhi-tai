"""Host-only export of an exact reviewed delivery. Publication is opt-in."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

import engineering_artifact as ea
import engineering_patch as ep
import goal_engineering as ge
import goal_runner as gr
import goal_wakeup as wake
import isolated_workspace
import model_resources as mr
import bot_continuity
from channel_tasks import ChannelTasks


def github(repo, path, body=None):
    args = ["gh", "api", "--hostname", "github.com", "repos/" + repo + "/" + path]
    if body is not None:
        args.extend(["--method", "POST", "--input", "-"])
    return json.loads(subprocess.run(args, input=json.dumps(body) if body else None,
                                     text=True, capture_output=True, timeout=45, check=True).stdout)


def draft(tree, repo, branch, base, commit, guard, *, objects, api=github):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*", repo):
        raise ValueError("expected owner/repository")
    def check():
        if guard() is not True or api(repo, "git/ref/heads/main")["object"]["sha"] != base:
            raise ValueError("authorization or main changed")
    check()
    refs = api(repo, "git/matching-refs/heads/" + branch)
    ref = "refs/heads/" + branch
    if not refs:
        check()
        env = {k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_ALTERNATE_OBJECT_DIRECTORIES=objects, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                   GIT_ALLOW_PROTOCOL="https", GH_HOST="github.com")
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c",
                        "credential.helper=!gh auth git-credential", "push", "--no-follow-tags",
                        "https://github.com/" + repo + ".git", commit + ":" + ref],
                       cwd=tree, env=env, capture_output=True, check=True, timeout=90)
    if api(repo, "git/ref/heads/" + branch)["object"]["sha"] != commit:
        raise ValueError("candidate branch changed")
    query = "pulls?state=all&head=" + repo.split("/")[0] + ":" + branch + "&base=main"
    existing = api(repo, query)
    if existing:
        if len(existing) != 1:
            raise ValueError("ambiguous PR history")
        pr = existing[0]
    else:
        check()
        pr = api(repo, "pulls", dict(title="工程交付 " + commit[:12], head=branch,
                 base="main", draft=True, body="已核对审查产物和补丁。项目检查结果以 CI 为准。"))
    if (pr["state"] != "open" or not pr["draft"] or pr["head"]["sha"] != commit
            or pr["head"]["repo"]["full_name"] != repo or pr["base"]["sha"] != base
            or pr["head"]["ref"] != branch or pr["base"]["ref"] != "main"):
        raise ValueError("PR changed; reconcile before continuing")
    return pr["html_url"]


def export(config_path, goal_id, delivery_id, *, repository=None, expected_commit=None):
    config = wake.read_config(config_path)
    row = next(r for r in config["goals"] if r["id"] == goal_id)
    policy = row["engineering"]
    db, data = config["db"], Path(config["dataDir"])
    store = ChannelTasks(db)
    root, goal, children = gr.load_goal(store, goal_id)
    selected = None
    for spec in ge.delivery_specs(policy):
        task = next((item for item in children if item["id"] == spec["taskId"]), None)
        proof = task.get("engineeringDelivery") if task else None
        if isinstance(proof, dict) and proof.get("deliveryId") == delivery_id:
            selected = spec, task
            break
    if selected is None or not ea.HEX.fullmatch(delivery_id):
        raise ValueError("delivery mismatch")
    spec, task = selected
    tid = task["id"]
    proof = task["engineeringDelivery"]
    if (task["root"] != goal_id or gr.step_state(store, task) != "accepted"
            or not ge._record_matches(policy, spec, task, goal_id)
            or proof["evidence"]["planDigest"] != policy["planDigest"]
            or proof["baseCommit"] != policy["baseCommit"]):
        raise ValueError("delivery mismatch")
    home = bot_continuity.workspace(data, task["owner"])

    def operation(repo, destination, base, output, allowed, evidence, guard):
        def current():
            fresh = ChannelTasks(db)
            return (guard() and wake.read_config(config_path) == config
                    and wake.authorization_digest(db, fresh.get_task(goal_id)) == row["authorizationDigest"]
                    and fresh.get_task(tid).get("engineeringDelivery") == proof)
        if {k:v for k,v in evidence.items() if k != "rootRevision"} != proof["evidence"]:
            raise ValueError("stale evidence")
        files = ea.parse(output, base, spec["allowedPaths"])
        patch = ep.read_regular(Path(destination) / "patch/candidate.patch", 4 * ea.MAX_TOTAL)
        if ea.sha(patch) != proof["patchSha256"]:
            raise ValueError("delivery patch changed")

        def finish(tree, tree_id, git, env):
            # A stable identity and timestamp make retries reproduce the exact same commit.
            stamp = git(tree, "show", "-s", "--format=%ct", base).decode().strip()
            for role in ("AUTHOR", "COMMITTER"):
                env["GIT_" + role + "_NAME"] = "Engineering Console"
                env["GIT_" + role + "_EMAIL"] = "console@example.invalid"
                env["GIT_" + role + "_DATE"] = "@" + stamp + " +0000"
            commit = git(tree, "commit-tree", tree_id, "-p", base, "-m",
                         "Reviewed delivery " + delivery_id).decode().strip()
            branch = "console/delivery-" + delivery_id
            ref = "refs/heads/" + branch
            git(tree, "update-ref", ref, commit)
            bundle = home / (delivery_id + ".bundle")
            tmp = tree.parent / "candidate.bundle"
            git(tree, "bundle", "create", str(tmp), ref, "^" + base)
            git(tree, "bundle", "verify", str(tmp))
            if not current():
                raise ValueError("authorization changed")
            if bundle.is_symlink() or (bundle.exists() and bundle.read_bytes() != tmp.read_bytes()):
                raise ValueError("existing bundle differs")
            if not bundle.exists():
                os.link(tmp, bundle)
            result = dict(commit=commit, base=base, branch=branch, bundle=str(bundle))
            if repository is not None:
                if expected_commit != commit:
                    raise ValueError("explicit reviewed commit required")
                # The private Git directory needs the base objects during push.
                result["draft"] = draft(tree, repository, branch, base, commit, current, objects=env["GIT_ALTERNATE_OBJECT_DIRECTORIES"])
            return result
        return isolated_workspace.verify(repo, base, files, patch, current, home, finish)
    return ea.from_task(db, data, tid, task["revision"], proof["outputDigest"], policy["repo"],
                        spec["destination"], policy["baseCommit"], spec["allowedPaths"], materializer=operation)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "goal", "delivery"):
        parser.add_argument(name)
    parser.add_argument("--repository")
    parser.add_argument("--expected-commit")
    args = parser.parse_args()
    print(json.dumps(export(args.config, args.goal, args.delivery, repository=args.repository,
                            expected_commit=args.expected_commit)))

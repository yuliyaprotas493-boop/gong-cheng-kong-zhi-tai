"""Exercise the real persisted channel ledger, scheduler, Git and collector.
Only the provider protocol is substituted; no external model or deployment.
"""
import json
import subprocess
import unittest
from pathlib import Path

import engineering_artifact as ea
import goal_runner as gr
import goal_wakeup as gw
import goal_projection as gp
from channel_tasks import ChannelTasks
import test_goal_runner as fixture


class RealChainTests(unittest.TestCase):
    setUp = fixture.GoalRunnerTests.setUp
    create = fixture.GoalRunnerTests.create
    factory = fixture.GoalRunnerTests.factory
    prompts = fixture.GoalRunnerTests.prompts
    task = fixture.GoalRunnerTests.task
    tick = fixture.GoalRunnerTests.tick
    approve = fixture.GoalRunnerTests.approve

    def test_revocation_during_provider_preflight_never_sends(self):
        self.create()
        allowed = [True]
        self.hook = lambda method, _: allowed.__setitem__(0, False) if method == "session/new" else None
        self.tick(authorization_guard=lambda: allowed[0])
        self.assertFalse(allowed[0])
        self.assertEqual(self.prompts(), [])
        self.assertEqual(self.task("a")["textExecution"]["status"], "resource_waiting")

    def test_revocation_before_claim_does_not_consume_dispatch(self):
        self.create()
        self.tick(authorization_guard=lambda: False)
        self.assertEqual(gr.status(self.db, self.id)["dispatchCount"], 0)
        self.assertEqual(self.clients, [])

    def test_unrelated_enrollment_update_does_not_stop_authorized_prompt(self):
        root = self.create()
        config = {"version": 1, "db": str(self.db), "dataDir": str(self.root),
                  "goals": [{"id": self.id, "authorizationDigest": gw.authorization_digest(self.db, root),
                             "autoReview": False, "repairLimit": 0}]}
        row = config["goals"][0]
        path = self.root / "autorun.json"
        path.write_text(json.dumps(config))
        def hook(method, _):
            if method == "session/new":
                changed = {**config, "goals":[row, {"id":"other-goal","authorizationDigest":"a"*64,
                                                     "autoReview":False,"repairLimit":0}]}
                path.write_text(json.dumps(changed))
        self.hook = hook
        # Wire the real runner with only the existing provider protocol substitute.
        from unittest.mock import patch
        tick = gr.tick
        with patch.object(gr,"tick",side_effect=lambda *a,**kw:tick(*a,**kw,factory=self.factory)):
            result = gw.advance_goal(config,row,config_path=path)
        self.assertEqual(len(self.prompts()),1)
        self.assertEqual(result["actions"][0]["receiptStatus"],"review_required")

    def test_selected_enrollment_update_still_blocks_prompt(self):
        root = self.create()
        config = {"version":1,"db":str(self.db),"dataDir":str(self.root),
                  "goals":[{"id":self.id,"authorizationDigest":gw.authorization_digest(self.db,root),
                            "autoReview":False,"repairLimit":0}]}
        path = self.root/"autorun.json"
        path.write_text(json.dumps(config))
        def hook(method,_):
            if method == "session/new":
                path.write_text(json.dumps({**config,"goals":[]}))
        self.hook=hook
        from unittest.mock import patch
        tick=gr.tick
        with patch.object(gr,"tick",side_effect=lambda *a,**kw:tick(*a,**kw,factory=self.factory)):
            gw.advance_goal(config,config["goals"][0],config_path=path)
        self.assertEqual(self.prompts(),[])
        self.assertEqual(self.task("a")["textExecution"]["status"],"resource_waiting")

    def test_reviewed_output_to_real_git_delivery_and_projection(self):
        repo = self.root / "repo"
        repo.mkdir()
        def git(*args):
            return subprocess.check_output(["git", "-C", str(repo), *args], text=True)
        git("init", "-q")
        git("config", "user.name", "Integration Test")
        git("config", "user.email", "test@example.invalid")
        (repo / "a.txt").write_text("old\n")
        git("add", ".")
        git("commit", "-qm", "fixture")
        commit = git("rev-parse", "HEAD").strip()
        output = json.dumps({"baseCommit": commit, "changes": [
            {"path": "a.txt", "beforeSha256": ea.sha(b"old\n"), "content": "new\n"}]})
        self.contract["steps"] = self.contract["steps"][:1]
        root = self.create()
        def factory(source, cwd):
            client = self.factory(source, cwd)
            original = client.call
            def call(method, params, timeout):
                reply = original(method, params, timeout)
                if method == "session/prompt":
                    client.text_parts = [output]
                return reply
            client.call = call
            return client
        gr.tick(self.db, self.root, self.id, factory=factory)
        self.approve("a")
        self.assertEqual(self.tick()["phase"], "waiting_user_acceptance")
        destination = self.root / "delivery"
        policy = {"taskId": self.ids["a"], "planDigest": root["goalContract"]["digest"],
                  "baseCommit": commit, "repo": str(repo), "destination": str(destination),
                  "allowedPaths": ["a.txt"]}
        config = {"version": 1, "db": str(self.db), "dataDir": str(self.root), "goals": [{
            "id": self.id, "authorizationDigest": gw.authorization_digest(self.db, root),
            "autoReview": False, "repairLimit": 0, "engineering": policy}]}
        path = self.root / "autorun.json"
        path.write_text(json.dumps(config))
        import mobile_goal
        def phone(cmd, owner=True):
            return mobile_goal.execute(path, self.id, config["goals"][0]["authorizationDigest"], cmd, owner=owner)
        old_token = phone("results")["token"]
        with self.assertRaises(ValueError):
            phone("accept " + old_token + " checked")
        self.assertFalse(gp.read_projection(path)["goals"][0]["steps"][0]["deliveryRecorded"])
        self.assertEqual(gw.cycle(path)["state"], "action_processed")
        proof = self.task("a")["engineeringDelivery"]
        self.assertTrue(proof["patchApplyVerified"])
        import engineering_worktree as ewt
        import goal_web
        request = {"action": "worktree", "id": self.id,
                   "delivery": proof["deliveryId"], "operation": "create"}
        isolated = goal_web.dispatch(path, None, request)
        self.assertTrue(isolated["candidateIntact"])
        self.assertEqual(ewt.manage(path, self.id, proof["deliveryId"], "create"), isolated)
        self.assertTrue(goal_web.dispatch(path, None, {**request, "operation": "list"})["candidateIntact"])
        with self.assertRaises(ValueError):
            goal_web.dispatch(path, None, {**request, "unexpected": True})
        extra = Path(isolated["path"]) / "unexpected.txt"
        extra.write_text("preserve me")
        self.assertFalse(ewt.manage(path, self.id, proof["deliveryId"], "list")["candidateIntact"])
        with self.assertRaises(ValueError):
            ewt.manage(path, self.id, proof["deliveryId"], "remove")
        self.assertEqual(extra.read_text(), "preserve me")
        extra.unlink()
        empty_dir = Path(isolated["path"]) / "unexpected-empty"
        empty_dir.mkdir()
        with self.assertRaises(ValueError):
            ewt.manage(path, self.id, proof["deliveryId"], "remove")
        empty_dir.rmdir()
        from unittest.mock import patch
        original_bare = ewt._bare
        def interrupt_ref_update(cwd, git_dir, objects, *args, **kwargs):
            if args[:1] == ("update-ref",):
                raise RuntimeError("simulated interruption after durable cleanup phase")
            return original_bare(cwd, git_dir, objects, *args, **kwargs)
        with patch.object(ewt, "_bare", side_effect=interrupt_ref_update):
            with self.assertRaises(RuntimeError):
                ewt.manage(path, self.id, proof["deliveryId"], "remove")
        interrupted = ewt.manage(path, self.id, proof["deliveryId"], "list")
        self.assertEqual(interrupted["phase"], "cleanup")
        self.assertTrue(interrupted["candidateIntact"])
        def interrupt_after_git_remove(cwd, git_dir, objects, *args, **kwargs):
            result = original_bare(cwd, git_dir, objects, *args, **kwargs)
            if args[:2] == ("worktree", "remove"):
                raise RuntimeError("simulated interruption after safe Git removal")
            return result
        with patch.object(ewt, "_bare", side_effect=interrupt_after_git_remove):
            with self.assertRaises(RuntimeError):
                ewt.manage(path, self.id, proof["deliveryId"], "remove")
        removed_state = ewt.manage(path, self.id, proof["deliveryId"], "list")
        self.assertIn("待完成私有记录回收", removed_state["state"])
        self.assertTrue(removed_state["canRemove"])
        record_path = Path(removed_state["path"]).parent / "record.json"
        record_bytes = record_path.read_bytes()
        record_path.write_bytes(record_bytes + b" ")
        self.assertFalse(ewt.manage(path, self.id, proof["deliveryId"], "list")["canRemove"])
        with self.assertRaises(ValueError):
            ewt.manage(path, self.id, proof["deliveryId"], "remove")
        record_path.write_bytes(record_bytes)
        removed = ewt.manage(path, self.id, proof["deliveryId"], "remove")
        self.assertTrue(removed["removed"])
        self.assertFalse(Path(isolated["path"]).exists())
        self.assertFalse(ewt.manage(path, self.id, proof["deliveryId"], "list")["exists"])
        isolated = ewt.manage(path, self.id, proof["deliveryId"], "create")
        container = Path(isolated["path"]).parent
        bare = container / "repo.git"
        for filename in ("config", "HEAD", "refs/heads/" + isolated["branch"].replace("/", "/")):
            target = bare / filename
            original = target.read_bytes()
            target.write_bytes(b"tampered\n")
            self.assertFalse(ewt.manage(path, self.id, proof["deliveryId"], "list")["candidateIntact"], filename)
            with self.assertRaises(ValueError):
                ewt.manage(path, self.id, proof["deliveryId"], "remove")
            target.write_bytes(original)
        unexpected_ref = bare / "refs" / "unexpected-entry"
        unexpected_ref.write_text("preserve")
        self.assertFalse(ewt.manage(path, self.id, proof["deliveryId"], "list")["candidateIntact"])
        with self.assertRaises(ValueError):
            ewt.manage(path, self.id, proof["deliveryId"], "remove")
        unexpected_ref.unlink()
        unexpected_object = bare / "objects" / "zz" / "unexpected-entry"
        unexpected_object.parent.mkdir(exist_ok=True)
        unexpected_object.write_text("preserve")
        self.assertFalse(ewt.manage(path, self.id, proof["deliveryId"], "list")["candidateIntact"])
        with self.assertRaises(ValueError):
            ewt.manage(path, self.id, proof["deliveryId"], "remove")
        unexpected_object.unlink()
        unexpected_object.parent.rmdir()
        registration = next((bare / "worktrees").iterdir())
        moved = registration.with_name(registration.name + ".held")
        registration.rename(moved)
        self.assertFalse(ewt.manage(path, self.id, proof["deliveryId"], "list")["candidateIntact"])
        with self.assertRaises(ValueError):
            ewt.manage(path, self.id, proof["deliveryId"], "remove")
        moved.rename(registration)
        subprocess.run(["git", "-C", isolated["path"], "update-index", "--assume-unchanged", "a.txt"], check=True)
        self.assertFalse(ewt.manage(path, self.id, proof["deliveryId"], "list")["candidateIntact"])
        with self.assertRaises(ValueError):
            ewt.manage(path, self.id, proof["deliveryId"], "remove")
        subprocess.run(["git", "-C", isolated["path"], "update-index", "--no-assume-unchanged", "a.txt"], check=True)
        candidate = Path(isolated["path"]) / "a.txt"
        original = candidate.read_bytes()
        candidate.write_bytes(b"unreviewed\n")
        self.assertFalse(ewt.manage(path, self.id, proof["deliveryId"], "list")["candidateIntact"])
        with self.assertRaises(ValueError):
            ewt.manage(path, self.id, proof["deliveryId"], "remove")
        candidate.write_bytes(original)
        self.assertTrue(ewt.manage(path, self.id, proof["deliveryId"], "list")["candidateIntact"])
        original_config = path.read_bytes()
        changed_config = json.loads(original_config)
        changed_config["goals"][0]["authorizationDigest"] = "0" * 64
        path.write_text(json.dumps(changed_config))
        with self.assertRaises(ValueError):
            ewt.manage(path, self.id, proof["deliveryId"], "remove")
        self.assertTrue(Path(isolated["path"]).exists())
        path.write_bytes(original_config)
        self.assertTrue(ewt.manage(path, self.id, proof["deliveryId"], "list")["candidateIntact"])
        self.assertTrue(ewt.manage(path, self.id, proof["deliveryId"], "remove")["removed"])
        with self.assertRaises(ValueError):
            phone("diff", False)
        self.assertIn("+new",phone("diff")["diff"])
        self.assertNotEqual(old_token,phone("results")["token"])
        import reviewed_git
        result = reviewed_git.export(path, self.id, proof["deliveryId"])
        self.assertEqual(result, reviewed_git.export(path, self.id, proof["deliveryId"]))
        git("bundle", "verify", result["bundle"])
        self.assertEqual(git("rev-parse", "HEAD").strip(), commit)
        clone = self.root / "verify-commit"
        git("clone", "-q", str(repo), str(clone))
        git("-C", str(clone), "fetch", "-q", result["bundle"], "refs/heads/" + result["branch"])
        self.assertEqual(git("-C", str(clone), "show", result["commit"] + ":a.txt"), "new\n")
        self.assertEqual(git("-C", str(clone), "rev-parse", result["commit"] + "^").strip(), commit)
        with self.assertRaises(ValueError):
            reviewed_git.export(path, self.id, proof["deliveryId"], repository="org/repo", expected_commit=commit)
        # Exercise the actual git push against a disposable offline remote.
        from unittest.mock import patch
        import test_reviewed_git
        remote = self.root / "remote.git"
        git("clone", "-q", "--bare", str(repo), str(remote))
        service = test_reviewed_git.DraftTests()
        service.setUp()
        service.base = service.main = commit
        service.branch, service.commit, service.remote = result["branch"], result["commit"], None
        run = subprocess.run
        original_draft = reviewed_git.draft
        def offline(args, **kwargs):
            if "push" in args:
                self.assertIn("https://github.com/org/repo.git", args)
                args = [str(remote) if a == "https://github.com/org/repo.git" else a for a in args]
                kwargs["env"]["GIT_ALLOW_PROTOCOL"] = "file"
                response = run(args, **kwargs)
                service.remote = git("-C", str(remote), "rev-parse", service.branch).strip()
                return response
            return run(args, **kwargs)
        with patch.object(reviewed_git, "draft", lambda *a, **kw: original_draft(*a, api=service.api, **kw)), patch("subprocess.run", offline):
            published = reviewed_git.export(path, self.id, proof["deliveryId"], repository="org/repo",
                                            expected_commit=result["commit"])
            self.assertEqual(published["draft"], "draft")
            self.assertEqual(service.remote, result["commit"])
        self.assertFalse(proof["projectTestsVerified"])
        self.assertEqual((destination / "candidate/files/a.txt").read_text(), "new\n")
        self.assertEqual(git("status", "--porcelain"), "")
        self.assertEqual(gw.cycle(path)["state"], "idle")
        self.assertTrue(gp.read_projection(path)["goals"][0]["steps"][0]["deliveryRecorded"])
        self.assertEqual(len(self.prompts()), 1)

        # Git must reject even a file created after all pre-removal checks;
        # no reset --hard or force-removal may discard it.
        isolated = ewt.manage(path, self.id, proof["deliveryId"], "create")
        raced_file = Path(isolated["path"]) / "arrived-at-removal.txt"
        def write_at_remove(cwd, git_dir, objects, *args, **kwargs):
            if args[:2] == ("worktree", "remove"):
                raced_file.write_text("keep this concurrent file")
            return original_bare(cwd, git_dir, objects, *args, **kwargs)
        with patch.object(ewt, "_bare", side_effect=write_at_remove):
            with self.assertRaises(subprocess.CalledProcessError):
                ewt.manage(path, self.id, proof["deliveryId"], "remove")
        self.assertEqual(raced_file.read_text(), "keep this concurrent file")
        self.assertFalse(ewt.manage(path, self.id, proof["deliveryId"], "list")["candidateIntact"])
        raced_file.unlink()
        self.assertTrue(ewt.manage(path, self.id, proof["deliveryId"], "remove")["removed"])

        # An interrupted creation is visible and never silently recreated or removed.
        def interrupt_after_marker(cwd, *args, **kwargs):
            container = Path(cwd)
            self.assertTrue((container / "record.json").is_file())
            self.assertFalse((container / "repo.git").exists())
            raise RuntimeError("simulated process interruption after creating marker")
        with patch.object(ewt, "_run", side_effect=interrupt_after_marker):
            with self.assertRaises(RuntimeError):
                ewt.manage(path, self.id, proof["deliveryId"], "create")
        creating = ewt.manage(path, self.id, proof["deliveryId"], "list")
        self.assertEqual(creating["phase"], "creating")
        self.assertFalse(creating["candidateIntact"])
        with self.assertRaises(ValueError):
            ewt.manage(path, self.id, proof["deliveryId"], "remove")
        self.assertEqual(ewt.manage(path, self.id, proof["deliveryId"], "create")["phase"], "creating")
        (Path(creating["path"]).parent / "record.json").unlink()
        unknown = ewt.manage(path, self.id, proof["deliveryId"], "list")
        self.assertEqual(unknown["phase"], "unknown")
        with self.assertRaises(ValueError):
            ewt.manage(path, self.id, proof["deliveryId"], "remove")


if __name__ == "__main__":
    unittest.main()

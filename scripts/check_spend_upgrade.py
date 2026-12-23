#!/usr/bin/env python3
"""真实旧版本在临时目录建账。离线核验 v1/v2/v3 的拒绝、升级和新旧写入隔离。"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = unittest.TestCase()


def exercise(mode):
    import model_resources  # 只加载本地 Rust 核算入口
    import spend_account as account
    import spend_intent
    from spend_stages import Allocation

    binding = dict(sourceId="local", model="demo")
    source = dict(funding="free")
    checked = []
    for version in (1, 2, 3):
        root = Path.cwd() / str(version)
        ledger = root / account.ACCOUNT / "account.sqlite3"
        path = Path.cwd() / f"approval-{version}.json"
        policy = dict(unit="CNY", capMicros=35, routes=[dict(**binding, **source, reserveMicros=20)])
        key = "b" * 64
        request = dict(scope=key, capMicros=35)
        if version >= 2:
            policy["scopeLimits"] = dict(version=1, requests=[request])
        if version == 3:
            request.update(groups=[dict(key="build", steps=["a"], capMicros=35)])
        scope = Allocation(key, "construction", "a") if version == 3 else key

        def reserve(name):
            return account.reserve(root, binding, source, name, "a" * 64, scope)

        if mode == "seed":
            root.mkdir(mode=0o700)
            account.configure(root, policy, expected_revision=0)
            hold, reason = reserve("first")
            CHECK.assertIsNone(reason)
            rec = dict(invocation="first", fingerprint="a" * 64)
            CHECK.assertTrue(spend_intent.publish(root, None, rec, hold, 1, lambda *_: None, scope=scope))
            CHECK.assertEqual(account.settle(root, "first", 15, "c" * 64)["spentMicros"], 15)
            proof = dict(dataDir=str(root), identity=(root / account.MARKER).read_text(),
                         ledgerSha256=hashlib.sha256(ledger.read_bytes()).hexdigest(), offline=True, reconciled=True)
            path.touch(mode=0o600)
            path.write_text(json.dumps(proof))
        elif mode == "migrate":
            CHECK.assertTrue(account.status(root)["reconciliationRequired"])
            CHECK.assertEqual(reserve("next")[1], "budget_unavailable")
            before = ledger.read_bytes()
            command = [sys.executable, "-IB", str(ROOT / "backend/orca/spend_upgrade.py"), "--data-dir", str(root)]

            def cli(extra, code):
                result = subprocess.run(command + extra, capture_output=True)
                CHECK.assertEqual(result.returncode, code, result.stderr)
                CHECK.assertNotIn(str(root).encode(), result.stdout + result.stderr)

            cli([], 2)
            cli(["--approval", str(path.parent / f"approval-{version % 3 + 1}.json")], 1)
            cli(["--approval", str(path)], 0)
            cli(["--approval", str(path)], 1)
            CHECK.assertEqual(ledger.read_bytes(), before)
            CHECK.assertEqual(account.status(root)["availableMicros"], 20)
            CHECK.assertEqual(account._identity(root), json.loads(path.read_text())["identity"])
        elif mode == "reject_old":
            with CHECK.assertRaises(account.BudgetError):
                account.configure(root, policy, expected_revision=1)
            CHECK.assertEqual(reserve("next")[1], "budget_unavailable")
        elif mode == "resume":
            CHECK.assertEqual(reserve("first")[1], "reservation_exists")
            CHECK.assertIsNone(reserve("next")[1])
            CHECK.assertEqual(reserve("excess")[1], "budget_exhausted")
            CHECK.assertEqual(account.status(root)["heldMicros"], 20)
            CHECK.assertEqual(account.settle(root, "next", 17, "d" * 64)["spentMicros"], 32)
            CHECK.assertEqual(account.status(root)["availableMicros"], 3)
        else:
            raise ValueError("unknown upgrade stage")
        checked.append(version)
    print(json.dumps(checked))


def main():
    sys.path.insert(0, str(ROOT / "scripts"))
    from check_goal_origin_upgrade import BOUND, archive
    stages = []
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        old = base / "old"
        old.mkdir()
        archive(BOUND, old)
        env = dict(HOME=str(base), PATH=os.defpath, PYTHONDONTWRITEBYTECODE="1")
        for mode, tree in (("seed", old), ("migrate", ROOT), ("reject_old", old), ("resume", ROOT)):
            orca = tree / "backend/orca"
            code = ("import sys,runpy;sys.path.insert(0,sys.argv[1]);"
                    "runpy.run_path(sys.argv[2])['exercise'](sys.argv[3])")
            command = [sys.executable, "-IB", "-c", code, str(orca), str(Path(__file__).resolve()), mode]
            result = subprocess.run(command, cwd=base, env=env, check=True, stdout=subprocess.PIPE)
            versions = json.loads(result.stdout)
            CHECK.assertEqual(versions, [1, 2, 3])
            stages.append(mode)
    print(json.dumps(dict(baseline=BOUND[:7], versions=versions, stages=stages, offline=True)))


if __name__ == "__main__":
    main()

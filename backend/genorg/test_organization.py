#!/usr/bin/env python3
"""生成式组织编排器的真实运行测试。

全部在临时目录中运行：真实子进程读写真实文件，真实 flock/原子写状态，
真实杀死/退出进程验证异常回收。不调用模型、不联网、不产生费用。
运行：python3 -m unittest backend/genorg/test_organization.py -v
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from organization import GenerativeOrganization, pid_alive  # noqa: E402
from runner import run_goal, spawn  # noqa: E402
from test_org_support import Base, ENVELOPE, RESOURCES  # noqa: E402,F401
# 真实运行类测试按职责移至 test_org_realrun；在此导入以保证按文件名运行时仍执行全部用例。
from org_realrun_cases import RealRunTests  # noqa: E402,F401


class LifecycleTests(Base):
    def test_proposal_is_generated_not_templated_and_authority_bounded(self):
        self.assertTrue(self.org.open_goal("g1", 1, ENVELOPE)["ok"])
        # 任意命名的工位：名字由提案方生成，不是预设角色
        r = self.org.apply_proposal("g1", {"stations": [
            {"key": "素材考据", "authoritySeat": "bing.1", "actions": ["research"], "owns": ["work/a"]},
            {"key": "拼装", "authoritySeat": "gong.1", "actions": ["build"], "owns": ["work/out.txt"],
             "capabilities": ["python"]},
        ], "relations": [{"from": "拼装", "to": "素材考据", "kind": "depends_on"}]})
        self.assertTrue(r["ok"], r)
        self.assertEqual(set(r["stations"]), {"素材考据", "拼装"})
        bad = [
            ({"key": "x1", "authoritySeat": "hu.1", "actions": ["implement"], "owns": ["work/x1"]},
             "authority-seat-outside-envelope"),
            ({"key": "x2", "authoritySeat": "bing.1", "actions": ["deploy"], "owns": ["work/x2"]},
             "action-outside-envelope"),
            ({"key": "x3", "authoritySeat": "bing.1", "actions": ["verify"], "owns": ["work/x3"]},
             "review-needs-author"),
            ({"key": "bing.1", "authoritySeat": "bing.1", "actions": ["implement"], "owns": ["work/x4"]},
             "temporary-station-cannot-claim-formal-seat"),
            ({"key": "x5", "authoritySeat": "bing.1", "actions": ["implement"], "owns": ["../etc/passwd"]},
             "unsafe-path"),
            ({"key": "x6", "authoritySeat": "bing.1", "actions": ["implement"], "owns": ["outside/x"]},
             "owns-outside-write-scope"),
            ({"key": "x7", "authoritySeat": "bing.1", "actions": ["implement"], "owns": ["work/secret/k"]},
             "owns-forbidden-path"),
            ({"key": "x8", "authoritySeat": "bing.1", "actions": ["implement"], "owns": ["work/a/inner"]},
             "file-owner-clash"),
        ]
        for spec, reason in bad:
            out = self.org.apply_proposal("g1", {"stations": [spec]})
            self.assertFalse(out["ok"], spec)
            self.assertEqual(out["reason"], reason, spec)
        # 整份提案原子：一个不合格，合格的也不落地
        out = self.org.apply_proposal("g1", {"stations": [
            {"key": "ok-one", "authoritySeat": "bing.1", "actions": ["implement"], "owns": ["work/ok"]},
            {"key": "bad-one", "authoritySeat": "hu.1", "actions": ["implement"], "owns": ["work/bad"]}]})
        self.assertFalse(out["ok"])
        self.assertNotIn("ok-one", self.ids())
        # 依赖环拒绝
        out = self.org.apply_proposal("g1", {"stations": [
            {"key": "c1", "authoritySeat": "bing.1", "actions": ["implement"], "owns": ["work/c1"]},
            {"key": "c2", "authoritySeat": "bing.1", "actions": ["implement"], "owns": ["work/c2"]}],
            "relations": [{"from": "c1", "to": "c2", "kind": "depends_on"},
                          {"from": "c2", "to": "c1", "kind": "depends_on"}]})
        self.assertEqual(out["reason"], "dependency-cycle")
        # 付费不能由本模块放开
        self.assertEqual(self.org.configure(limits={"allowPaid": True})["reason"], "paid-not-authorized-here")
        self.assertEqual(self.org.open_goal("g2", 1, {**ENVELOPE, "allowPaid": True})["reason"],
                         "paid-not-authorized-here")

    def test_reviewer_independence(self):
        self.org.open_goal("g1", 1, ENVELOPE)
        self.org.apply_proposal("g1", {"stations": [
            {"key": "author", "authoritySeat": "bing.1", "actions": ["implement"], "owns": ["work/a.txt"]}]})
        same = self.org.apply_proposal("g1", {"stations": [
            {"key": "selfreview", "authoritySeat": "bing.1", "actions": ["verify"], "reviewOf": "author"}]})
        self.assertEqual(same["reason"], "formal-seat-does-not-permit")
        owns = self.org.apply_proposal("g1", {"stations": [
            {"key": "rv2", "authoritySeat": "menxia.1", "actions": ["review"], "reviewOf": "author",
             "owns": ["work/a.txt"]}]})
        self.assertIn(owns["reason"], ("file-owner-clash", "reviewer-cannot-own-author-files"))
        ok = self.org.apply_proposal("g1", {"stations": [
            {"key": "reviewer", "authoritySeat": "xing.1", "actions": ["verify"], "reviewOf": "author",
             "owns": ["work/review.md"]}],
            "relations": [{"from": "reviewer", "to": "author", "kind": "reviews"}]})
        self.assertTrue(ok["ok"], ok)

    def test_adjust_responsibility_and_ownership(self):
        self.org.open_goal("g1", 1, ENVELOPE)
        self.org.apply_proposal("g1", {"stations": [
            {"key": "a", "authoritySeat": "bing.1", "actions": ["implement"], "owns": ["work/a"]},
            {"key": "b", "authoritySeat": "bing.1", "actions": ["implement"], "owns": ["work/b"]}]})
        ids = self.ids()
        self.assertEqual(self.org.adjust(ids["a"], {"owns": ["work/b"]})["reason"], "file-owner-clash")
        r = self.org.adjust(ids["a"], {"owns": ["work/a", "work/c"], "responsibility": "扩展职责"}, "发现新文件")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["generation"], 2)
        self.assertEqual(self.org.adjust(ids["a"], {"authoritySeat": "hu.1"})["reason"],
                         "authority-seat-outside-envelope")
        snap = {s["key"]: s for s in self.org.snapshot("g1")["stations"]}
        self.assertEqual(snap["a"]["owns"], ["work/a", "work/c"])




if __name__ == "__main__":
    unittest.main(verbosity=2)

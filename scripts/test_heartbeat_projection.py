#!/usr/bin/env python3
"""test_heartbeat_projection.py — 心跳脱敏投影单测 (加速学习27).

覆盖: 正常投影无路径无 pid/指纹、错误串路径与 token 脱敏、坏源
degraded、非对象、畸形数值 (bool/负数/超大/NaN)、degradedCounts
脱敏、CLI exit 码与原子写产物; 返工回归: 坏 UTF-8 降级写文件、
Authorization/Cookie/URL 凭据/JWT、路径扩围 (workspace/run/bin/
UNC/~user/含空格)、reasons/byType 不回显裸键且和不一致明标。
用法: python3 scripts/test_heartbeat_projection.py
"""
import json
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import heartbeat_projection as hp

NOW = "2026-12-19T16:00:00Z"
CHECKS = []


def check(name, cond):
    CHECKS.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'} {name}")


def good_source():
    return {
        "schema": "snapshot-loop/v1", "pid": 4242, "intervalSec": 30,
        "cycles": 106, "consecutiveFailures": 0,
        "lastCycleAt": "2026-12-19T15:47:22+00:00",
        "lastOkAt": "2026-12-19T15:47:22+00:00",
        "lastGeneratedAt": "2026-12-19T15:47:30Z",
        "lastError": None, "stale": False,
        "healthAgeSec": 38.1, "healthError": None,
        "healthOuts": [{"out": "/home/someone/repo/public"}],
        "botQuotaAgeSec": 0.5, "botQuotaStale": False,
        "botQuotaError": None,
        "botQuotaOuts": [{"out": "/home/someone/repo/public"}],
        "botQuotaTruthRefresh": {
            "truthFingerprint": "a" * 64,
            "roster": {"out": "/home/someone/repo/backend/data/x.json"}},
        "skillRegistryGeneratedAt": "2026-12-19T15:45:37Z",
        "skillRegistryAgeSec": 111.8, "skillRegistryState": "ok",
        "skillRegistryByStatus": {"试用": 8, "正式": 14},
        "skillRegistryEventCount": 84, "skillRegistryDegraded": False,
        "skillRegistryDegradedReasons": [],
        "skillRegistryResidualCounts": {
            "legacy": 0, "noncanonical": 0, "homeResidual": 0,
            "unbound": 0, "invalid": 0, "orphan": 0},
        "skillRegistryOuts": [{"out": "/home/someone/repo/public"}],
        "skillRegistryError": None,
        "tasksGeneratedAt": "2026-12-19T15:47:29Z", "tasksAgeSec": 1.1,
        "tasksState": "ok", "tasksTotal": 760,
        "tasksByStatus": {"待派": 4, "完成": 321},
        "tasksByMappedStatus": {"READY": 4},
        "tasksOuts": [{"out": "/home/someone/repo/public"}],
        "tasksError": None,
        "advisoryGeneratedAt": "2026-12-19T15:47:00Z",
        "advisoryAgeSec": 29.0, "advisoryState": "ok",
        "advisoryOuts": [{"out": "/home/someone/repo/public"}],
        "advisoryError": None,
        "contextGeneratedAt": "2026-12-19T15:47:26Z",
        "contextAgeSec": 0.7, "contextError": None,
        "degradedCounts": {"snapshot_loop.cycle:ValueError": 3},
        "snapshot": "/home/someone/repo/backend/data/console-snapshot.json",
        "published": "/home/someone/repo/public/console-snapshot.json",
    }


def project(src):
    return hp.Projector(src, NOW).project()


def main():
    doc = project(good_source())
    text = json.dumps(doc, ensure_ascii=False)
    check("正常投影 state=ok 且 generatedAt 为投影时刻",
          doc["state"] == "ok" and doc["generatedAt"] == NOW
          and doc["schema"] == "snapshot-loop-public/v1")
    check("正常投影无 pid/路径/指纹/*Outs/snapshot/published",
          "pid" not in doc and "/home/" not in text and "a" * 64 not in text
          and "Outs" not in text and "snapshot\"" not in text
          and "published" not in doc and "botQuotaTruthRefresh" not in doc
          and "tasksByMappedStatus" not in doc)
    check("白名单数值透传",
          doc["cycles"] == 106 and doc["tasksTotal"] == 760
          and doc["skillRegistryByStatus"] == {"试用": 8, "正式": 14}
          and doc["degradedCounts"] == {
              "total": 3,
              "byType": {"snapshot_loop.cycle:ValueError": 3}})

    src = good_source()
    src["healthError"] = ("读 /home/someone/repo/backend/data/x.json 失败 "
                          "token=supersecretvalue Bearer abc.def.ghi "
                          "password: hunter2 " + "x" * 300)
    src["skillRegistryDegradedReasons"] = [
        "残留 /home/someone/secret-dir api_key=zzz123"]
    doc = project(src)
    text = json.dumps(doc, ensure_ascii=False)
    check("错误串路径与 token/bearer/password 打码截断",
          "/home/" not in text and "supersecretvalue" not in text
          and "abc.def.ghi" not in text and "hunter2" not in text
          and "zzz123" not in text and len(doc["healthError"]) <= 200)

    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        doc = hp.build(td, NOW)
        check("源缺失 degraded 不编数",
              doc["state"] == "degraded" and doc["cycles"] is None
              and doc["reasons"])
        (td / "snapshot-loop-live.json").write_text("{bad", encoding="utf-8")
        doc = hp.build(td, NOW)
        check("坏 JSON degraded", doc["state"] == "degraded"
              and any("坏 JSON" in r for r in doc["reasons"]))
        (td / "snapshot-loop-live.json").write_text(
            '["/home/someone/x"]', encoding="utf-8")
        doc = hp.build(td, NOW)
        check("非对象 degraded 且不回显路径",
              doc["state"] == "degraded"
              and "/home/" not in json.dumps(doc))
        (td / "snapshot-loop-live.json").write_text(
            '{"cycles": NaN}', encoding="utf-8")
        doc = hp.build(td, NOW)
        check("NaN 常量拒收 degraded", doc["state"] == "degraded")

    src = good_source()
    src.update({"cycles": True, "consecutiveFailures": -1,
                "tasksTotal": 2 ** 60, "healthAgeSec": float("inf"),
                "intervalSec": 0, "stale": "yes",
                "tasksByStatus": {"待派": -3},
                "skillRegistryResidualCounts": {"legacy": 0, "evil": 1}})
    doc = project(src)
    check("畸形数值置 null 明标 degraded (bool/负数/超大/inf/类型)",
          doc["state"] == "degraded" and doc["cycles"] is None
          and doc["consecutiveFailures"] is None
          and doc["tasksTotal"] is None and doc["healthAgeSec"] is None
          and doc["intervalSec"] is None and doc["stale"] is None
          and doc["tasksByStatus"] is None
          and doc["skillRegistryResidualCounts"] is None
          and len(doc["reasons"]) >= 6)

    src = good_source()
    src["degradedCounts"] = {"site:ValueError": 2,
                             "/home/someone/x:OSError": 5,
                             "bad key!:TypeError": 1}
    doc = project(src)
    check("degradedCounts 含路径键只计总数不进 byType",
          doc["degradedCounts"] == {"total": 8,
                                    "byType": {"site:ValueError": 2}}
          and "/home/" not in json.dumps(doc))
    src["degradedCounts"] = {"site:ValueError": True}
    doc = project(src)
    check("degradedCounts 畸形计数 total 置 null degraded",
          doc["degradedCounts"]["total"] is None
          and doc["state"] == "degraded")

    src = good_source()
    del src["skillRegistryDegraded"]
    doc = project(src)
    check("缺字段明标 degraded 置 null",
          doc["state"] == "degraded"
          and doc["skillRegistryDegraded"] is None)

    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        (td / "snapshot-loop-live.json").write_text(
            json.dumps(good_source()), encoding="utf-8")
        script = pathlib.Path(__file__).resolve().parent \
            / "heartbeat_projection.py"
        r = subprocess.run([sys.executable, str(script),
                            "--data-dir", str(td), "--now", NOW],
                           capture_output=True, text=True)
        out = td / "snapshot-loop-public.json"
        check("CLI ok exit0 原子写产物无路径",
              r.returncode == 0 and out.exists()
              and "/home/" not in out.read_text(encoding="utf-8")
              and json.loads(out.read_text())["generatedAt"] == NOW)
        (td / "snapshot-loop-live.json").write_text("{bad",
                                                   encoding="utf-8")
        r = subprocess.run([sys.executable, str(script),
                            "--data-dir", str(td), "--now", NOW],
                           capture_output=True, text=True)
        check("CLI degraded 已写 exit1",
              r.returncode == 1
              and json.loads(out.read_text())["state"] == "degraded")
        r = subprocess.run([sys.executable, str(script),
                            "--data-dir", str(td), "--now", "not-a-time"],
                           capture_output=True, text=True)
        check("CLI 用法错 exit2", r.returncode == 2)

    # --- 返工回归 (刑部 conditional 5 条) ---
    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        (td / "snapshot-loop-live.json").write_bytes(b'{"cycles": "\xff\xfe"}')
        doc = hp.build(td, NOW)
        check("返工1 坏UTF-8 degraded不崩溃",
              doc["state"] == "degraded"
              and any("UTF-8" in r for r in doc["reasons"]))
        out = td / "snapshot-loop-public.json"
        out.write_text(json.dumps({"state": "ok", "generatedAt": "旧"}),
                       encoding="utf-8")
        script = pathlib.Path(__file__).resolve().parent \
            / "heartbeat_projection.py"
        r = subprocess.run([sys.executable, str(script),
                            "--data-dir", str(td), "--now", NOW],
                           capture_output=True, text=True)
        new = json.loads(out.read_text(encoding="utf-8"))
        check("返工1 坏UTF-8 CLI exit1 且降级文件本轮新写覆盖旧投影",
              r.returncode == 1 and new["state"] == "degraded"
              and new["generatedAt"] == NOW)

    src = good_source()
    src["healthError"] = ("Authorization: Basic dXNlcjpwYXNz "
                          "Cookie: a=aaa111; other=bbb222")
    src["botQuotaError"] = ("GET https://user:p4ssw0rd@example.com/x "
                            "jwt eyJhbGciOiJIUzI1NiJ9."
                            "eyJzdWIiOiIxMjM0NTY3ODkwIn0."
                            "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJVadQssw5c")
    doc = project(src)
    text = json.dumps(doc, ensure_ascii=False)
    check("返工2 Authorization/Cookie整段/URL凭据/JWT打码",
          "dXNlcjpwYXNz" not in text and "aaa111" not in text
          and "bbb222" not in text and "p4ssw0rd" not in text
          and "user:p4ssw0rd" not in text and "eyJhbGci" not in text
          and "SflKxwRJ" not in text)

    src = good_source()
    src["healthError"] = ("读 /workspace/repo/secret.txt /run/user/1/x "
                          "/bin/sh \\\\server\\share\\secret.txt "
                          "~someone/repo/secret.txt "
                          "/home/someone/My Docs/secret.txt 失败")
    doc = project(src)
    text = json.dumps(doc, ensure_ascii=False)
    check("返工3 路径扩围 workspace/run/bin/UNC/~user/含空格不留尾段",
          "secret.txt" not in text and "server" not in text
          and "Docs" not in text and "/workspace/" not in text
          and "/run/" not in text and "/bin/" not in text
          and "~someone" not in text)

    src = good_source()
    src["tasksByStatus"] = {"裸token形键abc123": -1}
    doc = project(src)
    check("返工4 count_map reasons不回显键原文",
          doc["tasksByStatus"] is None
          and "裸token形键abc123" not in json.dumps(doc, ensure_ascii=False))
    src = good_source()
    src["degradedCounts"] = {"site:ValueError": 2,
                             "a" * 64: 5,
                             "supersecrettokenvalue123456": 1}
    doc = project(src)
    text = json.dumps(doc, ensure_ascii=False)
    check("返工4 byType裸长串键不进且和不一致明标degraded",
          doc["degradedCounts"] == {"total": 8,
                                    "byType": {"site:ValueError": 2}}
          and "a" * 64 not in text
          and "supersecrettokenvalue123456" not in text
          and doc["state"] == "degraded"
          and any("不一致" in r for r in doc["reasons"]))

    # --- 返工2回归 (刑部复核变异残留 4 处 + 同类变体自查) ---
    leak_cases = [
        # 1 无冒号空格分隔 (大小写/多空格/Proxy-/Digest/Cookie键值形)
        "authorization Basic dXNlcjpwYXNz123 end",
        "AUTHORIZATION  Bearer abcDEF123456 end",
        "Proxy-Authorization Basic dXNlcjpwYXNz123",
        "authorization Digest username=u1, response=deadbeefcafe",
        "cookie a=AAA111; other=BBB222",
        "Set-Cookie sid=AAA111; Path=/; HttpOnly",
        'cookie "a=AAA111"; other=BBB222',
        # 2 引号首段后分号第二段 (双/单引号/JSON形/分号前空格)
        'Cookie: "a=AAA111"; other=BBB222',
        '"cookie": "a=AAA111"; other=BBB222',
        "Cookie: 'a=AAA111' ; other=BBB222",
        'CoOkIe:  sid=AAA111;x="a;BBB222"',
        # 3 协议相对 URL 凭据 (编码/端口/引号)
        "GET //user:s3cretPW@host/x",
        "//user:p%40ss@host:8080/x",
        '"//user:s3cretPW@host/x"',
        # 4 UNC 含空格 (共享名/目录名/服务器名/多段/扩展前缀/双空格)
        r"\\server\my share\secret.txt",
        r"\\server\share\my dir\secret.txt",
        r"\\my server\share\secret.txt",
        r"\\server\my share\sub dir\secret.txt",
        r"\\?\UNC\server\share name\secret.txt",
        r"\\server\my  share\secret.txt",
        # 自查: 裸 Basic 本体 / sid/auth 键值
        "Basic dXNlcjpwYXNz123 end",
        "sid=AAA111 auth=BBB222",
    ]
    needles = ["dXNlcjpwYXNz123", "abcDEF123456", "deadbeefcafe",
               "AAA111", "BBB222", "s3cretPW", "p%40ss",
               "secret.txt", "share", "server"]
    bad = [c for c in leak_cases
           if any(n in hp.sanitize(c) for n in needles)]
    check("返工2 四残留+变体全打码不留尾段", not bad)
    if bad:
        print("  leak:", [(c, hp.sanitize(c)) for c in bad])
    keep_cases = [
        ("authorization failed for user", "authorization failed"),
        ("Basic setup is done", "Basic setup"),
        ("// note: see @alice", "@alice"),
        ("backend/data/x.json", "backend/data/x.json"),
        ('{"cookie": "a=1", "state": "ok"}', '"state": "ok"'),
        (r"\\server\share\secret.txt failed", "failed"),
    ]
    check("返工2 正常句/相对路径/JSON下一字段不误伤",
          all(k in hp.sanitize(c) for c, k in keep_cases))

    failed = [n for n, ok in CHECKS if not ok]
    print(f"heartbeat_projection test {len(CHECKS)-len(failed)}"
          f"/{len(CHECKS)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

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


def project(src, read_failed=()):
    # 条件3: 名单由第二源派生传入; 夹具默认已知无失败 []。
    # read_failed=None 模拟未接第二源 (未知, 不假绿)。
    if read_failed is None:
        return hp.Projector(src, NOW).project()
    return hp.Projector(src, NOW,
                        read_failed_providers=list(read_failed)).project()


def good_live(quota_step=None):
    """live-producers-loop.json 好源夹具 (唯一 quota 步)。"""
    if quota_step is None:
        quota_step = {"step": "quota", "ok": True,
                      "providerStatus": {"glm": "ok",
                                         "deepseek": "ok",
                                         "kimi": "pending_registration"},
                      "readFailedProviders": [], "degraded": False}
    # 返工: 真 schema + 新鲜 at/generatedAt.quota (对齐 NOW,
    # at 年龄 10s ≤180、quota 年龄 20s ≤120, 防夹具本身过期)。
    return {"schema": "console-live-producers-loop/v1",
            "at": "2026-12-19T15:59:50Z",
            "generatedAt": {"quota": "2026-12-19T15:59:40Z"},
            "steps": [{"step": "realtime", "ok": True}, quota_step]}


def write_both(td, live):
    (td / "snapshot-loop-live.json").write_text(
        json.dumps(good_source()), encoding="utf-8")
    if isinstance(live, bytes):
        (td / "live-producers-loop.json").write_bytes(live)
    elif live is not None:
        (td / "live-producers-loop.json").write_text(
            live if isinstance(live, str) else json.dumps(live),
            encoding="utf-8")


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
        write_both(td, good_live())
        script = pathlib.Path(__file__).resolve().parent \
            / "heartbeat_projection.py"
        r = subprocess.run([sys.executable, str(script),
                            "--data-dir", str(td), "--now", NOW],
                           capture_output=True, text=True)
        out = td / "snapshot-loop-public.json"
        check("CLI ok exit0 原子写产物无路径",
              r.returncode == 0 and out.exists()
              and "/home/" not in out.read_text(encoding="utf-8")
              and json.loads(out.read_text())["generatedAt"] == NOW
              and json.loads(out.read_text())["readFailedProviders"]
              == [])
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

    # --- 加速学习30: 协议相对仅用户名/相对敏感段/AKIA/URL编码 ---
    leak30 = [
        ("上游 //someuser@host/x 失败", "someuser"),
        ("上游 //abcdefgh12345678@host/x 失败", "abcdefgh12345678"),
        ("读 ./secret/key 失败", "secret/key"),
        ("读 workspace/secret/key 失败", "secret/key"),
        ("读 secret/key 失败", "secret/key"),
        ("读 config/credentials.json 失败", "credentials"),
        ("读 ../secret/key 失败", "secret/key"),
        ("读 ./config/api_key.json 失败", "api_key"),
        ("读 ./.env 失败", ".env"),
        ("读 ./id_rsa 失败", "id_rsa"),
        ("读 config/password.txt 失败", "password.txt"),
        ("key AKIAIOSFODNN7EXAMPLE 失效", "AKIAIOSFODNN7EXAMPLE"),
        ("key ASIAIOSFODNN7EXAMPLE 失效", "ASIAIOSFODNN7EXAMPLE"),
        ("读 %2Fhome%2Fsomeone%2Fkey 失败", "someone"),
        ("上游 https%3A%2F%2Fsomeuser%40host%2Fx 失败", "someuser"),
        ("token%3Dabc12345678 失效", "abc12345678"),
        ("读 ./secret%2Fkey 失败", "secret"),
        ("读 %252Fhome%252Fsomeone%252Fkey 失败", "someone"),
        ("key %41KIAIOSFODNN7EXAMPLE 失效", "KIAIOSFODNN7EXAMPLE"),
        # 返工2 (刑部复核 conditional): 非标准分隔符 scheme
        # 单/零斜杠 userinfo 与敏感段间多斜杠, 编码形同遮
        ("上游 https:/someuser:fakepass@host/x 失败", "fakepass"),
        ("上游 https:someuser@host 失败", "someuser"),
        ("上游 https%3A%2Fsomeuser%40host 失败", "someuser"),
        ("上游 https%3Asomeuser%40host 失败", "someuser"),
        ("读 secret//key 失败", "secret//key"),
        ("读 secret///key 失败", "secret///key"),
        ("读 config//credentials.json 失败", "credentials"),
        (r"读 secret\/key 失败", "secret"),
        ("读 secret%2F%2Fkey 失败", "secret"),
        # 返工2 全量自查同类: 段间多斜杠前置段/上跳形、
        # scheme 单反斜杠 userinfo、引号内双斜杠根
        ("读 a//secret/key 失败", "secret/key"),
        ("读 ..//secret/key 失败", "secret/key"),
        ("上游 https:\\someuser@host 失败", "someuser"),
        ('读 "//home/user/key" 失败', "/home/user"),
        # 返工3 (刑部终复核 conditional): 正反混合斜杠分隔符
        # scheme/协议相对/引号内混合根, 编码形同遮; 同类另修
        # 引号内单分隔混合根 "/home\\user/file.txt"
        (r"上游 https:/\/someuser@host 失败", "someuser"),
        (r"上游 https:\/someuser@host 失败", "someuser"),
        (r"上游 /\/someuser@host 失败", "someuser"),
        (r"上游 \/\/someuser@host 失败", "someuser"),
        ("上游 https%3A%2F%5Csomeuser%40host 失败", "someuser"),
        (r'读 "//home\user\file.txt" 失败', "file.txt"),
        (r'读 "/\home/user/file.txt" 失败', "file.txt"),
        (r"上游 https:\\/someuser@host 失败", "someuser"),
        (r'读 "/home\user/file.txt" 失败', "file.txt"),
    ]
    bad30 = [(c, hp.sanitize(c)) for c, n in leak30 if n in hp.sanitize(c)]
    check("学习30 协议相对/相对敏感段/AKIA/编码全打码", not bad30)
    if bad30:
        print("  leak30:", bad30)
    keep30 = [
        "//host/path 正常", "//host/@user 正常", "//host?x=@y 正常",
        "//cdn.example.com/lib.js 正常", "// note @alice",
        "https://host/@user 正常", "https://host:8080/path 正常",
        "./README.md 正常", "backend/data/x.json 正常",
        "docs/keyboard.md 正常", "monkey/tokenizer.md 正常",
        "secretary/notes.md 正常", "docs/password/policy.md 正常",
        "config/.env.example 正常", "./id_rsa.pub 正常",
        "authorization failed", "cookie 校验失败",
        "https%3A%2F%2Fhost%2F%40user 正常", "path%2Fto%2Ffile 正常",
        "authorization%20failed", "AKIA123 太短照显",
        # 返工2 防改宽误伤: scheme 后普通文本/无 @、时间/比例
        # 冒号、普通相对路径双斜杠非敏感段照显; 刑部裁定不
        # 阻断形 //secret/key、//home/user/key、a//user@host
        # 保持照显锁口径
        "https:host/path 正常", "https:/host/path 正常",
        "https: 正常说明 @alice", "时间 12:30:45 正常",
        "比例 3:2 正常", "ratio:3/2 正常",
        "docs//keyboard.md 正常", "backend//data/x.json 正常",
        "//secret/key 正常", "//home/user/key 正常",
        "a//someuser@host 正常", "https://host/secret/key 正常",
        "config//.env.example 正常", "docs//password/policy.md 正常",
        '读 "//host/path" 正常', '读 "//secret/key" 正常',
        # 返工3 防改宽误伤: 混合分隔无 @/路径内 a\\/ 形/引号内
        # 根后无分隔/普通反斜杠文本/@ 在反斜杠后路径段形照显
        r"https:\host/path 正常", r"\/host/path 正常",
        r"a\/someuser@host 正常", r"a\/\someuser@host 正常",
        '读 "//home" 正常', r"普通反斜杠 a\b 文本正常",
        r"上游 https://some\user@host 正常",
    ]
    check("学习30 正常句/普通相对名/编码正常URL不误伤",
          all(hp.sanitize(c) == c for c in keep30))

    # --- 加速学习31: observe六形根路径/tilde/混合UNC成包 ---
    leak31 = [
        (r"读 \home\user\file.txt 失败", "file.txt"),
        (r"读 \Users\someuser\file.txt 失败", "someuser"),
        (r"读 /home\user/file.txt 失败", "file.txt"),
        (r"读 /Users\someuser\file.txt 失败", "someuser"),
        (r"读 /tmp\file.txt 失败", "file.txt"),
        (r"读 \tmp\file.txt 失败", "file.txt"),
        (r"读 \var\log\file.txt 失败", "file.txt"),
        (r"读 \root\file.txt 失败", "file.txt"),
        (r"读 \workspace\repo\file.txt 失败", "file.txt"),
        (r"读 \/home\user\file.txt 失败", "file.txt"),
        (r"读 /\home\user\file.txt 失败", "file.txt"),
        (r"读 \/tmp\file.txt 失败", "file.txt"),
        ("读 %5Chome%5Cuser%5Cfile.txt 失败", "user"),
        ("读 %2Fhome%5Cuser%5Cfile.txt 失败", "user"),
        (r"读 /home//user/file.txt 失败", "file.txt"),
        (r"读 /home\/user/file.txt 失败", "file.txt"),
        (r"x=\home\user\file.txt 失败", "file.txt"),
        (r"读 ~\user\file.txt 失败", "file.txt"),
        (r'读 "~\user\file.txt" 失败', "file.txt"),
        (r"读 ~someuser\file.txt 失败", "file.txt"),
        ("读 %7E%5Cuser%5Cfile.txt 失败", "user"),
        (r"读 \/server\share\file.txt 失败", "file.txt"),
        (r"读 /\server\share\file.txt 失败", "file.txt"),
        (r"读 \/server\share/file.txt 失败", "file.txt"),
        (r"读 \/server\my share\file.txt 失败", "file.txt"),
        ("读 %5C%2Fserver%5Cshare%5Cfile.txt 失败", "server"),
    ]
    bad31 = [(c, hp.sanitize(c)) for c, n in leak31 if n in hp.sanitize(c)]
    check("学习31 observe六形根路径/tilde/混合UNC全打码", not bad31)
    if bad31:
        print("  leak31:", bad31)
    keep31 = [
        # 混合UNC两段形与协议相对/普通反斜杠照显锁口径
        r"\/host\path 正常", r"/\host\path 正常", r"\/host/path 正常",
        "//host/path 正常", "//home/user/key 正常", "//secret/key 正常",
        r"a\b 正常", r"\\ 表示反斜杠",
        # 反斜杠起头根裸形照显 (/tmp 裸形既有遮蔽不变)
        r"\tmp 正常", r"\home 正常", r"\/home 正常",
        # 无起头分隔/路径内嵌根照显 (引号内嵌整段剥不变)
        '"home/user/file.txt" 正常', "a/home/user/file.txt 正常",
        r"a\home\user\file.txt 正常",
        # tilde 数字形照显 (裸 ~user 遮蔽为既有口径)
        "~30 秒正常", "1~2 正常",
        "https://host/@user 正常", "authorization failed",
        "cookie 校验失败",
    ]
    check("学习31 正常句/两段混合UNC/根裸形不误伤",
          all(hp.sanitize(c) == c for c in keep31))

    # --- 加速学习32: 31残余/explore双端对齐 ---
    leak32 = [
        (r"读 ..\outside\file.txt 失败", "file.txt"),
        ("读 ../outside/file.txt 失败", "file.txt"),
        (r"读 .\home\someuser\file.txt 失败", "someuser"),
        ("读 ./home/" + "someuser/file.txt 失败", "someuser"),
        (r"读 .\Users\someuser\file.txt 失败", "someuser"),
        ("读 -/home/" + "someuser/file.txt 失败", "someuser"),
        ("读 --/home/" + "someuser/file.txt 失败", "someuser"),
        ("读 -/Users/" + "someuser/file.txt 失败", "someuser"),
        (r"读 //home\someuser\file.txt 失败", "someuser"),
        (r"读 //tmp\file.txt 失败", "file.txt"),
        (r"读 ///home\someuser\file.txt 失败", "someuser"),
        (r"读 \/server/share\file.txt 失败", "file.txt"),
        (r"读 /\server/share\file.txt 失败", "file.txt"),
        (r"读 \/server/my share\file.txt 失败", "file.txt"),
        (r"读 \HOME\someuser\file.txt 失败", "someuser"),
        ("读 /HOME/someuser/file.txt 失败", "someuser"),
        ("读 /HoMe/someuser/file.txt 失败", "someuser"),
        (r"读 \VAR\log\file.txt 失败", "file.txt"),
        ('读 "/HOME/someuser/file.txt" 失败', "someuser"),
        ("读 ~30/path 失败", "/path"),
        (r"读 ~30\path 失败", r"\path"),
        ("读 /home 失败", "/home"),
        ("读 /Users 失败", "/Users"),
        (r"读 /home\\ 失败", "home"),
        (r"读 \home\\ 失败", "home"),
        (r"读 \/home\ 失败", "home"),
        ("读 %2E%2E%5Coutside%5Cfile.txt 失败", "outside"),
        ("读 %2E%5Chome%5Csomeuser%5Cfile.txt 失败", "someuser"),
        ("读 -%2Fhome%2Fsomeuser%2Ffile.txt 失败", "someuser"),
        ("读 %2F%2Fhome%5Csomeuser%5Cfile.txt 失败", "someuser"),
        ("读 %5C%2Fserver%2Fshare%5Cfile.txt 失败", "server"),
        ("读 %2FHOME%2Fsomeuser%2Ffile.txt 失败", "someuser"),
        ("读 %7E30%2Fpath 失败", "path"),
    ]
    bad32 = [(c, hp.sanitize(c)) for c, n in leak32 if n in hp.sanitize(c)]
    check("学习32 explore形双端对齐全打码", not bad32)
    if bad32:
        print("  leak32:", bad32)
    keep32 = [
        # 31锁死正常清单不误伤
        "//host/path 正常", "//home/user/key 正常",
        "https://host/@user 正常", "a/home/user 正常",
        ".env.example 正常", "id_rsa.pub 正常",
        "docs/keyboard.md 正常", "./README.md 正常",
        "backend/data/x.json 正常", "~30秒正常", "1~2 正常",
        r"\/host\path 正常", r"\/host/path/file 正常",
        "authorization failed", "cookie 校验失败",
        "时间 12:30 正常", "比例 3:2 正常",
        # 窄修边界: 非home相对/全正斜杠三段/裸形锁口径
        "./data/x.json 正常", "./homework/file.txt 正常",
        "-/homework/file.txt 正常", r"\/server/share/file.txt 正常",
        r"\home 正常", r"\/home 正常", r"/\home 正常",
        "//home 正常", "example.com/home 正常", "~30 正常",
        r"//host\path 正常",
    ]
    check("学习32 正常句/锁死清单不误伤",
          all(hp.sanitize(c) == c for c in keep32))

    # --- 加速学习32返工: 中文紧贴 (刑部conditional) ---
    # Python \w/\b Unicode 含中文致负向断言放行, 改 ASCII
    # 口径; 同病 \b 处 (token/authorization/Bearer/Basic/
    # scheme/JWT/sk-/Windows/hex) 一并回归。
    leak32r = [
        ("读/home/" + "someuser/file.txt", "someuser"),
        ("读./home/" + "someuser/file.txt", "someuser"),
        ("读-/home/" + "someuser/file.txt", "someuser"),
        (r"读..\outside\file.txt", "outside"),
        (r"读//home\someuser\file.txt", "someuser"),
        (r"读\/server/share\file.txt", "share"),
        ("a~30/path", "/path"),
        ("读token=ZZZVAL123", "ZZZVAL123"),
        ("读authorization: ZZZVAL123", "ZZZVAL123"),
        ("读Bearer ZZZVAL123", "ZZZVAL123"),
        ("读Basic dXNlcjpwYXNz1234", "dXNlcjpwYXNz1234"),
        ("读https:user@host", "user@host"),
        ("读eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart",
         "eyJhbGci"),
        ("读sk-" + "abcdefgh12345678", "abcdefgh12345678"),
        (r"读C:\someuser\file.txt", "someuser"),
        ("读" + "a1" * 20, "a1" * 20),
        ("值" + "a1" * 20 + "中文", "a1" * 20),
    ]
    bad32r = [(c, hp.sanitize(c)) for c, n in leak32r
              if n in hp.sanitize(c)]
    check("学习32返工 中文紧贴/a~30全打码不留尾段", not bad32r)
    if bad32r:
        print("  leak32r:", bad32r)
    keep32r = [
        "读./README.md", "访问/home页面", "example.com/home",
        "a/home/user", "~30秒正常", "1~2 正常", "~30 正常",
        # 31锁死清单不误伤
        "//host/path 正常", "//home/user/key 正常",
        "https://host/@user 正常", ".env.example 正常",
        "id_rsa.pub 正常", "docs/keyboard.md 正常",
        "./README.md 正常", "backend/data/x.json 正常",
        r"\/host\path 正常", "authorization failed",
        "cookie 校验失败", "时间 12:30 正常", "比例 3:2 正常",
    ]
    check("学习32返工 正常形/锁死清单不误伤",
          all(hp.sanitize(c) == c for c in keep32r))

    # --- 加速学习33: 32 explore 双端差两形对齐 (安全侧) ---
    # (1) authorization 中文键=值生产者本遮, 前端补 Unicode
    # 词类; (2) ~٣٠/path 前端本遮, 生产者后续类扩 \w 并补
    # 前端通用 tilde 形, 前端补 ~/ 无断言形 (a~/path)。
    leak33 = [
        ("authorization 中文键=值abc", "值abc"),
        ("cookie 中文键=值abc", "值abc"),
        ("set-cookie 中文键=值abc", "值abc"),
        ("Authorization  中文键=值abc", "值abc"),
        ("authorization 中文键=", "中文键"),
        ("authorization éé=值abc", "值abc"),
        ("authorization%20中文键%3D值abc", "值abc"),
        ("~٣٠/path", "/path"),
        (r"~٣٠\path", r"\path"),
        ("a~٣٠/path", "/path"),
        ("读~٣٠/path", "/path"),
        ("~３０/path", "/path"),
        ("~中文/path", "/path"),
        ("~30秒/天", "/天"),
        ("a~/path", "/path"),
        ('"~٣٠/path"', "/path"),
    ]
    bad33 = [(c, hp.sanitize(c)) for c, n in leak33
             if n in hp.sanitize(c)]
    check("学习33 explore差两形双端对齐全打码", not bad33)
    if bad33:
        print("  leak33:", bad33)
    keep33 = [
        "authorization failed", "cookie 校验失败",
        "authorization 校验失败", "cookie 中文键 校验失败",
        "authorization ***",
        "~30秒", "读~30秒", "a~30秒",
        "~٣٠秒", "读~٣٠秒", "a~٣٠秒", "~٣٠", "1~٢",
        # 31/32锁死清单不误伤
        "//host/path 正常", "//home/user/key 正常",
        "https://host/@user 正常", "a/home/user 正常",
        ".env.example 正常", "id_rsa.pub 正常",
        "docs/keyboard.md 正常", "./README.md 正常",
        "backend/data/x.json 正常", "~30秒正常", "1~2 正常",
        r"\/host\path 正常", "时间 12:30 正常", "比例 3:2 正常",
    ]
    check("学习33 正常近邻/锁死清单不误伤",
          all(hp.sanitize(c) == c for c in keep33))

    # --- 加速学习33返工 (刑部conditional): 全角分隔符凭据形
    # 生产者漏遮前端遮, 分隔类扩 [:：=＝] 对齐前端; 同病
    # 全量自查双端一并对齐: 头后键全角等号/bearer/basic
    # 分隔/URL scheme 全角冒号/Win 盘符全角冒号+C:/ 形。
    leak33r = [
        ("authorization：中文键=值abcXYZ", "值abcXYZ"),
        ("authorization＝值abcXYZ", "值abcXYZ"),
        ("cookie：中文键=值abcXYZ", "值abcXYZ"),
        ("cookie＝值abcXYZ", "值abcXYZ"),
        ("set-cookie：中文键=值abcXYZ", "值abcXYZ"),
        ("set-cookie＝值abcXYZ", "值abcXYZ"),
        ("token：值abcXYZ", "值abcXYZ"),
        ("password：值abcXYZ", "值abcXYZ"),
        ("token＝值abcXYZ", "值abcXYZ"),
        ("password＝值abcXYZ", "值abcXYZ"),
        ("secret：值abcXYZ", "值abcXYZ"),
        ("api_key：值abcXYZ", "值abcXYZ"),
        ('"token"："值abcXYZ"', "值abcXYZ"),
        ("'authorization'：'值abcXYZ'", "值abcXYZ"),
        ("token ： 值abcXYZ", "值abcXYZ"),
        ("authorization 中文键＝值abcXYZ", "值abcXYZ"),
        ("cookie abc＝值abcXYZ", "值abcXYZ"),
        ("bearer：值abcXYZ", "值abcXYZ"),
        ("bearer＝值abcXYZ", "值abcXYZ"),
        ("bearer:值abcXYZ", "值abcXYZ"),
        ("Basic：dXNlcjpwYXNz123", "dXNlcjpwYXNz123"),
        ("https：//user:passabcXYZ@host/path", "passabcXYZ"),
        ("https：userabcXYZ@host", "userabcXYZ"),
        (r"C：\Users\userabcXYZ\file.txt", "userabcXYZ"),
        ("C：/Users/" + "user" + "abcXYZ" + "/file.txt", "user" + "abcXYZ"),
        ("C:/Users/" + "user" + "abcXYZ" + "/file.txt", "user" + "abcXYZ"),
    ]
    bad33r = [(c, hp.sanitize(c)) for c, n in leak33r
              if n in hp.sanitize(c)]
    check("学习33返工 全角分隔符凭据形全打码", not bad33r)
    if bad33r:
        print("  leak33r:", bad33r)
    keep33r = [
        "说明：authorization 校验失败", "说明：cookie 校验失败",
        "时间：12:30", "时间：12：30 正常", "时间 12：30 正常",
        "token 校验失败", "password 校验失败",
        "比例：3：2 正常", "Basic：setup 正常",
        "C：盘说明正常", "https：//host/path 正常",
        "https：//host/@user 正常", "note：说明正常",
    ] + keep33
    check("学习33返工 全角正常句/锁死清单不误伤",
          all(hp.sanitize(c) == c for c in keep33r))

    # --- 加速学习33返工2 (刑部复审conditional): bearer 两侧
    # 空格分隔形生产者漏尾 (Bearer *** 值abcXYZ), 双端分隔
    # 调序标点分支在前; basic 同调序; bearer 纯空格分支值含
    # ASCII 门 (bearer 校验失败照显, 标点分隔纯值照遮)。
    leak33r2 = [
        ("bearer ： 值abcXYZ", "值abcXYZ"),
        ("bearer : 值abcXYZ", "值abcXYZ"),
        ("bearer = 值abcXYZ", "值abcXYZ"),
        ("bearer\t：\t值abcXYZ", "值abcXYZ"),
        ("bearer ＝ 值abcXYZ", "值abcXYZ"),
        ("bearer ： 值", "值"),
        ("Basic : dXNlcjpwYXNz123", "dXNlcjpwYXNz123"),
        ("Basic = dXNlcjpwYXNz123", "dXNlcjpwYXNz123"),
        ("token ： bearer ： 值abcXYZ", "值abcXYZ"),
        ("authorization bearer ： 值abcXYZ", "值abcXYZ"),
    ]
    bad33r2 = [(c, hp.sanitize(c)) for c, n in leak33r2
               if n in hp.sanitize(c)]
    check("学习33返工2 bearer两侧空格分隔形全打码不留尾",
          not bad33r2)
    if bad33r2:
        print("  leak33r2:", bad33r2)
    keep33r2 = [
        "Basic：setup 正常", "Basic ： setup 正常",
        "basic setup 正常", "bearer 校验失败",
        "说明：bearer 校验失败", "bearer值说明正常",
    ] + keep33r
    check("学习33返工2 正常近邻/锁死清单不误伤",
          all(hp.sanitize(c) == c for c in keep33r2))

    # --- 加速学习33返工3 (刑部终复核conditional): bearer/basic
    # 引号值双端漏遮, 值前 ["']? + 键后引号容错, 纯空格 ASCII
    # 门跳引号; 分隔类 [:：=＝]+ 吃双分隔符不漏尾。
    leak33r3 = [
        ('bearer ： "值abcXYZ"', "值abcXYZ"),
        ('bearer "值abcXYZ"', "值abcXYZ"),
        ('"bearer": "abcXYZ123"', "abcXYZ123"),
        ('Basic ： "dXNlcjpwYXNz123"', "dXNlcjpwYXNz123"),
        ("bearer ： '值abcXYZ'", "值abcXYZ"),
        ('bearer = "abcXYZ123"', "abcXYZ123"),
        ("bearer '值abcXYZ'", "值abcXYZ"),
        ('Basic "dXNlcjpwYXNz123"', "dXNlcjpwYXNz123"),
        ('"basic": "dXNlcjpwYXNz123"', "dXNlcjpwYXNz123"),
        ('token: "abcXYZ123"', "abcXYZ123"),
        ('"token": "abcXYZ123"', "abcXYZ123"),
        ('"authorization": "Bearer abcXYZ123"', "abcXYZ123"),
        ("bearer := 值abcXYZ", "值abcXYZ"),
        ("bearer ：： 值abcXYZ", "值abcXYZ"),
        ("token := 值abcXYZ", "值abcXYZ"),
        ('token := "值abcXYZ"', "值abcXYZ"),
        ("authorization := 值abcXYZ", "值abcXYZ"),
        ('Basic := "dXNlcjpwYXNz123"', "dXNlcjpwYXNz123"),
        ("password == 值abcXYZ", "值abcXYZ"),
        ('bearer "值 abcXYZ"', "abcXYZ"),
        ('bearer: "值 abcXYZ"', "abcXYZ"),
        ('token: "abc def123XYZ"', "def123XYZ"),
        ('token: bearer "abc def123XYZ"', "def123XYZ"),
        ("bearer : : 值abcXYZ", "值abcXYZ"),
        ("token : : 值abcXYZ", "值abcXYZ"),
        ('Basic : : "dXNlcjpwYXNz123"', "dXNlcjpwYXNz123"),
        ("authorization : : 值abcXYZ", "值abcXYZ"),
    ]
    bad33r3 = [(c, hp.sanitize(c)) for c, n in leak33r3
               if n in hp.sanitize(c)]
    check("学习33返工3 引号值/双分隔符全打码不留尾",
          not bad33r3)
    if bad33r3:
        print("  leak33r3:", bad33r3)
    keep33r3 = [
        'bearer "校验失败"', "bearer '校验失败'",
        'bearer "校验失败" 说明正常', 'Basic "setup 正常"',
        "比例 := 3:2 正常", "note := 说明正常",
        "时间::12:30 正常", 'bearer "校验失败 说明正常"',
        "Basic : : setup 正常",
    ] + keep33r2
    check("学习33返工3 引号正常近邻/锁死清单不误伤",
          all(hp.sanitize(c) == c for c in keep33r3))

    # --- 加速学习33返工4 (刑部终复核2 conditional): 转义引号
    # 值双端漏遮 + BASIC 大写 scheme 本体照显 + 引号收口粘尾。
    leak33r4 = [
        ('bearer \\"abcXYZ123\\"', "abcXYZ123"),
        ('BEARER \\"abcXYZ123\\"', "abcXYZ123"),
        ('bearer: \\"abcXYZ123\\"', "abcXYZ123"),
        ('{\\"bearer\\":\\"abcXYZ123\\"}', "abcXYZ123"),
        ("bearer \\'abcXYZ123\\'", "abcXYZ123"),
        ('bearer "值\\"abcXYZ"', "abcXYZ"),
        ('Basic \\"dXNlcjpwYXNz123\\"', "dXNlcjpwYXNz123"),
        ("BASIC dXNlcjpwYXNz123", "dXNlcjpwYXNz123"),
        ('BASIC \\"dXNlcjpwYXNz123\\"', "dXNlcjpwYXNz123"),
        ("BaSiC dXNlcjpwYXNz123", "dXNlcjpwYXNz123"),
        ('{\\"basic\\":\\"dXNlcjpwYXNz123\\"}', "dXNlcjpwYXNz123"),
        ('token: \\"abcXYZ123\\"', "abcXYZ123"),
        ('{\\"token\\":\\"abcXYZ123\\"}', "abcXYZ123"),
        ('token: "abc"XYZ123', "XYZ123"),
        ('token: \\"abc\\"XYZ123', "XYZ123"),
        ('password: \\"abcXYZ123\\"', "abcXYZ123"),
        ('authorization: \\"abcXYZ123\\"', "abcXYZ123"),
        ('{\\"authorization\\":\\"Bearer abcXYZ123\\"}', "abcXYZ123"),
        ('authorization \\"Bearer abcXYZ123\\"', "abcXYZ123"),
        ("authorization BASIC dXNlcjpwYXNz123", "dXNlcjpwYXNz123"),
        ('cookie: \\"session=abcXYZ123\\"', "abcXYZ123"),
        ('{\\"cookie\\":\\"session=abcXYZ123\\"}', "abcXYZ123"),
        ('token: bearer \\"abcXYZ123\\"', "abcXYZ123"),
        ('bearer "abcXYZ123"XYZ789', "XYZ789"),
        ('Basic "dXNlcjpwYXNz123"XYZ789', "XYZ789"),
        ('token: abc"XYZ123', "XYZ123"),
    ]
    bad33r4 = [(c, hp.sanitize(c)) for c, n in leak33r4
               if n in hp.sanitize(c)]
    check("学习33返工4 转义引号/BASIC大写/收口粘尾全打码不留尾",
          not bad33r4)
    if bad33r4:
        print("  leak33r4:", bad33r4)
    keep33r4 = [
        'bearer \\"校验失败\\"', 'bearer \\"校验失败\\" 401 说明正常',
        'bearer \\"校验失败 说明正常\\"', "BASIC setup 正常",
        'Basic "setup 正常"', 'BASIC "setup 正常"',
    ] + keep33r3
    check("学习33返工4 转义引号正常近邻/锁死清单不误伤",
          all(hp.sanitize(c) == c for c in keep33r4))

    # --- 加速学习34 (33残余explore四类): 全角键名/scheme、
    # \u0022键引号、裸Digest、camelCase复合键双端同口径 ---
    leak34 = [
        ("ｔｏｋｅｎ：abcXYZ123", "abcXYZ123"),
        ("ＴＯＫＥＮ＝abcXYZ123", "abcXYZ123"),
        ("ｐａｓｓｗｏｒｄ: abcXYZ123", "abcXYZ123"),
        ("tｏｋen: abcXYZ123", "abcXYZ123"),
        ("ａｐｉ＿ｋｅｙ=abcXYZ123", "abcXYZ123"),
        ("api＿key=abcXYZ123", "abcXYZ123"),
        ("ａｃｃｅｓｓＴｏｋｅｎ=abcXYZ123", "abcXYZ123"),
        ("ｓｅｓｓｉｏｎｔｏｋｅｎ=abcXYZ123", "abcXYZ123"),
        ("ｃｏｏｋｉｅ 中文键=abcXYZ123", "abcXYZ123"),
        ("ａｕｔｈｏｒｉｚａｔｉｏｎ Ｂｅａｒｅｒ abcXYZ123", "abcXYZ123"),
        ("Ｂｅａｒｅｒ abcXYZ123", "abcXYZ123"),
        ("ｂｅａｒｅｒ：abcXYZ123", "abcXYZ123"),
        ("ＢＡＳＩＣ dXNlcjpwYXNz123", "dXNlcjpwYXNz123"),
        ("ｂａｓｉｃ dXNlcjpwYXNz123", "dXNlcjpwYXNz123"),
        ("Ｄｉｇｅｓｔ username=\"u1\", response=\"abcXYZ123\"", "abcXYZ123"),
        ("ｈｔｔｐｓ：user1:abcXYZ123@host.example", "abcXYZ123"),
        ("Ｃ：\\someone\\file.txt", "someone"),
        ('{\\u0022token\\u0022:\\u0022abcXYZ123\\u0022}', "abcXYZ123"),
        ("token\\u0022:\\u0022abcXYZ123", "abcXYZ123"),
        ("\\u0022token\\u0022: abcXYZ123", "abcXYZ123"),
        ("bearer \\u0022abcXYZ123\\u0022", "abcXYZ123"),
        ("Basic \\u0022dXNlcjpwYXNz123\\u0022", "dXNlcjpwYXNz123"),
        ('{\\u0027token\\u0027:\\u0027abcXYZ123\\u0027}', "abcXYZ123"),
        ("token\\u003dabcXYZ123", "abcXYZ123"),
        ("token\\u003a abcXYZ123", "abcXYZ123"),
        ("bearer\\u0020abcXYZ123", "abcXYZ123"),
        ("“token”: “abcXYZ123”", "abcXYZ123"),
        ("`token`: `abcXYZ123`", "abcXYZ123"),
        ("Digest username=\"u1\", realm=\"r1\", nonce=\"n1\", "
         "uri=\"/x\", response=\"abcXYZ123\"", "abcXYZ123"),
        ("Digest response=abcXYZ123", "abcXYZ123"),
        ("digest: abcXYZ123", "abcXYZ123"),
        ("DIGEST username=u1, response=abcXYZ123", "abcXYZ123"),
        ("Digest \"abcXYZ123\"", "abcXYZ123"),
        ("Negotiate TlRMTVNTUAABAAAAB4IIogAAAAAAAAAA"
         "AAAAAAAAAAAbEdAAAADw==", "TlRMTVNT"),
        ("NTLM TlRMTVNTUAABAAAAB4IIogAAAAAAAAAA"
         "AAAAAAAAAAAbEdAAAADw==", "TlRMTVNT"),
        ("Token abcXYZ123", "abcXYZ123"),
        ("sessionToken=abcXYZ123", "abcXYZ123"),
        ("authToken=abcXYZ123", "abcXYZ123"),
        ("secretKey=abcXYZ123", "abcXYZ123"),
        ("csrfToken=abcXYZ123", "abcXYZ123"),
        ("bearerToken=abcXYZ123", "abcXYZ123"),
        ("accessKey=abcXYZ123", "abcXYZ123"),
        ("encryptionKey=abcXYZ123", "abcXYZ123"),
        ("appSecret=abcXYZ123", "abcXYZ123"),
        ("userPassword=abcXYZ123", "abcXYZ123"),
        ("passwordHash=abcXYZ123", "abcXYZ123"),
        ("SessionToken=abcXYZ123", "abcXYZ123"),
        ("session_token=abcXYZ123", "abcXYZ123"),
        ("secret_key=abcXYZ123", "abcXYZ123"),
        ("auth_token_value=abcXYZ123", "abcXYZ123"),
        ("tokenValue=abcXYZ123", "abcXYZ123"),
        ("SESSIONTOKEN=abcXYZ123", "abcXYZ123"),
        ("oauth2Token=abcXYZ123", "abcXYZ123"),
        ("\"sessionToken\": \"abcXYZ123\"", "abcXYZ123"),
    ]
    bad34 = [(c, hp.sanitize(c)) for c, n in leak34
             if n in hp.sanitize(c)]
    check("学习34 全角/\\u0022/裸Digest/camel复合键全打码不留尾",
          not bad34)
    if bad34:
        print("  leak34:", bad34)
    keep34 = [
        "ｔｏｋｅｎ 说明正常", "ｂｅａｒｅｒ 校验失败",
        "ＢＡＳＩＣ setup 正常", "Digest 校验失败", "digest 说明正常",
        "message digest 计算完成", "Digest \"校验失败\"",
        "NTLM 认证失败", "Negotiate 认证失败", "token expired 说明",
        "tokenCount=3", "secretCount=2", "passwordPolicy=严格",
        "authMode=oauth", "sessionCount=5", "monkey=banana",
        "keyboard=us", "hotkey=ctrl", "sort-key=name",
        "primary-key=id 说明", "publicKey=abc123", "public_key=abc123",
        "tokenizer：说明正常", "secretary：说明正常",
        "Ｃ：盘说明", "clientId=abc123", "username=u1",
        "说明：全角文字照显１２３",
    ] + keep33r4
    check("学习34 正常近邻/锁死清单不误伤",
          all(hp.sanitize(c) == c for c in keep34))

    # --- 加速学习34返工 (刑部conditional): 分隔敏感词前置形
    # password_hash/token_value/secret-value + apisecret/
    # credentials/otpCode 双端同漏; 切段首段+值义尾段遮,
    # 元数据尾段照显; saltValue/hashValue 同批闭 ---
    leak34r = [
        (c + "abcXYZ123", "abcXYZ123") for c in [
            "password_hash:", "password-hash=", "token_value=",
            "token-value=", "secret_value=", "secret-value=",
            "apisecret=", "credentials=", "otpCode=",
            "passwd_hash=", "auth_value=", "credential_value=",
            "token_hash=", "password_digest=", "password_salt=",
            "password_plaintext=", "password_hash_value=",
            "passwordHashValue=", "passwordSalt=", "secretvalue=",
            "tokenhash=", "authsecret=", "jwtsecret=", "apitoken=",
            "adminpassword=", "sessionkey=", "licensekey=",
            "user_credentials=", "credentialsValue=",
            "userCredentials=", "otp_code=", "otpcode=",
            "totpCode=", "otp_value=", "mfaCode=",
            "verificationCode=", "saltValue=", "hashValue=",
            "salt_value=", "hash_value=", "apisecret_value=",
            "apikey_value=", "passcode=", "pass_code=", "passCode=",
            "creds=", "userCreds=", "apicredentials=",
            "TOKEN_VALUE=", "Password_Hash=",
            "ｐａｓｓｗｏｒｄ＿ｈａｓｈ＝",
        ]
    ] + [("password%5fhash%3dabcXYZ123", "abcXYZ123")]
    bad34r = [(c, hp.sanitize(c)) for c, n in leak34r
              if n in hp.sanitize(c)]
    check("学习34返工 分隔前置/apisecret/credentials/otpCode全打码",
          not bad34r)
    if bad34r:
        print("  leak34r:", bad34r)
    keep34r = [
        "token_count=3", "password_policy=严格", "secret_count=2",
        "token_type=bearer", "password_length=12",
        "secret_name=说明", "token_name=说明", "otp_enabled=true",
        "credentials_file=说明", "credential_count=2",
        "credentials_count=2", "totp_enabled=true", "otp_type=totp",
        "otp_length=6", "hash_count=2", "salt_length=16",
        "password_hash_count=2", "token_value_count=2",
        "token_data_type=说明", "pass_value=说明", "passValue=说明",
        "verify_value=说明", "key_value=说明", "publickey=abc123",
    ] + keep34
    check("学习34返工 元数据尾段/正常近邻照显不误伤",
          all(hp.sanitize(c) == c for c in keep34r))

    # --- 加速学习34返工2 (刑部复审conditional): 点/斜杠/转义
    # 分隔三形双端同漏; 切段分隔扩标点/空格/转义标点运行,
    # 元数据尾段点形与正常清单照显 ---
    leak34r2 = [(c + "abcXYZ123", "abcXYZ123") for c in [
            'token.value=',
            'password.hash=',
            'secret.value=',
            'otp.code=',
            'salt.value=',
            'credentials.value=',
            'auth.code=',
            'session.value=',
            'hash.value=',
            'password/hash=',
            'token/value=',
            'secret/key=',
            'api.key=',
            'api/key=',
            'private.key=',
            'session.id=',
            'password\\u005fhash=',
            'token\\u002dvalue=',
            'secret\\u005fvalue=',
            'token\\u002evalue=',
            'password\\u002ehash=',
            'token\\u002fvalue=',
            'password\\u002fhash=',
            'token value=',
            'password hash=',
            'api key=',
            'api:key=',
            'private:key=',
            'token．value=',
            'token／value=',
            'password\\hash=',
            'token..value=',
            'token//value=',
            'my.token.value=',
            'my/token/value=',
            'token+value=',
            'token|value=',
            'token(value)=',
            '[token]=',
            'token%2evalue%3d',
            'api%2ekey%3d',
            '\\u002etoken.value=',
            'my\\u002etoken.value=',
            'pass.code=',
            'apikey.value=',
            'TOKEN.VALUE=',
        ]]
    bad34r2 = [(c, hp.sanitize(c)) for c, n in leak34r2
               if n in hp.sanitize(c)]
    check("学习34返工2 点/斜杠/转义分隔全打码", not bad34r2)
    if bad34r2:
        print("  leak34r2:", bad34r2)
    keep34r2 = [
        'token.count=3',
        'password.policy=strict',
        'secret.name=main',
        'otp.enabled=true',
        'credentials.file=config',
        'hash.type=sha256',
        'token.type=bearer',
        'app.version=1.2.3',
        'config.file=app.json',
        '.env.example',
        'id_rsa.pub',
        '//host/path',
        'https://host/@user',
        'password.hash.count=2',
        'token.value.count=2',
        'key.value=说明',
        'public.key=abc123',
        'sort.key=name',
        'data.value=说明',
        'token count=3',
        'password policy: strict',
        'public key=abc123',
        'token value 说明',
        'my.token.count=3',
        'tokenCount=3',
        'monkey=banana',
        'keyboard=us',
        'publicKey=abc123',
        'public_key=abc123',
        'secretary：说明正常',
        'tokenizer：说明正常',
    ]
    check("学习34返工2 元数据点形/正常清单照显不误伤",
          all(hp.sanitize(c) == c for c in keep34r2))

    # --- 加速学习35 (34残余三类): 字母转义键名/scheme、
    # bearer无分隔引号形、全角路径根名/全角斜杠, 双端同口径 ---
    leak35 = [(c + "abcXYZ123", "abcXYZ123") for c in [
            'tok\\u0065n=', 'pass\\u0077ord=', '\\u0074oken=',
            'toke\\u006E=', '\\uff54oken=', 'sessionTok\\u0065n=',
            'sessi\\u006fnToken=', 'api_k\\u0065y=', 'ap\\u0069secret=',
            'token_valu\\u0065=', 'bear\\u0065r ', 'bear\\u0065r: ',
            'authoriz\\u0061tion: Bearer ', 'bas\\u0069c dXNlcjpwYXNz',
            'dig\\u0065st response=', 'bearer"', "bearer'",
            'bearer\\u0022', 'bearer[', 'token"', 'password"',
            'authorization"', 'Basic"dXNlcjpwYXNz', 'Digest"',
            '／home／user／', '／ｈｏｍｅ／user／', '/ｈｏｍｅ/user/',
            '／tmp／', '．／home／user／', '＼＼server＼share＼',
            '～／user／', '．．／outside／', 'secret／', 'ｓｅｃｒｅｔ／',
        ]]
    bad35 = [(c, hp.sanitize(c)) for c, n in leak35
             if n in hp.sanitize(c)]
    check("学习35 字母转义/引号粘连/全角路径全打码", not bad35)
    if bad35:
        print("  leak35:", bad35)
    keep35 = [
        'tok\\u0065n count=3', 'pass\\u0077ord policy: strict',
        'bear\\u0065r 校验失败', '字母转义 tok\\u0065n 表示 token',
        '\\u0065 表示字母 e', 'h\\u0065llo=world',
        'bearer"校验失败"', 'bearer[校验失败]', 'Basic"setup guide"',
        'token"说明"', '中文／英文对照', '说明／备注：正常',
        '比例 1／2', '访问／home页面', '／／host／path',
        '／／home／user／key', 'docs／keyboard.md',
        'config／.env.example', '好的～继续', '约～30 秒',
        '全角标点：，。！？',
    ] + keep34r2
    check("学习35 正常近邻/锁死清单照显不误伤",
          all(hp.sanitize(c) == c for c in keep35))

    # --- 加速学习35返工 (刑部conditional): 尖/花括号粘连 +
    # bearer/斜杠粘连同族 scheme/键/头名双端同闭, 值门不变 ---
    leak35r = [(c, n) for c, n in [
        ("bearer<FAKE35C3>", "FAKE35C3"), ("bearer{FAKE35C4}", "FAKE35C4"),
        ("bearer＜FAKE35X9＞", "FAKE35X9"), ("bearer｛FAKE35X9｝", "FAKE35X9"),
        ("password<FAKE35D1>", "FAKE35D1"),
        ("basic<FAKE35D2QUJDREVGR0hJSg==>", "FAKE35D2"),
        ("bearer/FAKE35D6", "FAKE35D6"), ("bearer／FAKE35X9", "FAKE35X9"),
        ("digest<FAKE35X9>", "FAKE35X9"), ("digest/FAKE35X9", "FAKE35X9"),
        ("authorization<FAKE35X9>", "FAKE35X9"),
        ("cookie{FAKE35X9}", "FAKE35X9"), ("cookie/FAKE35X9", "FAKE35X9"),
        ("token<FAKE35X9>", "FAKE35X9"), ("sessionToken{FAKE35X9}", "FAKE35X9"),
        ("negotiate<QUJDREVGR0hJSktMTU5PUFFSU1Q=>", "QUJDREVGR0h"),
        ("ntlm/QUJDREVGR0hJSktMTU5PUFFSU1Q=", "QUJDREVGR0h"),
        ("password/FAKE35X9", "FAKE35X9"),
        (r"bearer\u003cFAKE35X9\u003e", "FAKE35X9"),
        (r"bearer\u002fFAKE35X9", "FAKE35X9"),
    ]]
    bad35r = [(c, hp.sanitize(c)) for c, n in leak35r
              if n in hp.sanitize(c)]
    check("学习35返工 尖花括号/斜杠粘连全打码", not bad35r)
    if bad35r:
        print("  leak35r:", bad35r)
    keep35r = [
        "bearer<校验失败>", "bearer{校验失败}", "bearer/校验失败",
        "bearer／校验失败", r"bearer\u003c校验失败\u003e",
        "token<count>=3", "token{count}", "password<policy>",
        "password/reset", "basic<setup>", "basic/setup",
        "digest<说明>", "authorization<校验失败>",
        "sessionToken<count>", "说明<备注>", "中文{说明}文本",
    ] + keep35
    check("学习35返工 正常近邻/锁死清单照显不误伤",
          all(hp.sanitize(c) == c for c in keep35r))

    # --- 加速学习36 (35残余四类): 其他分隔符粘连/其余Unicode
    # 括号/空括号后粘连/新头名键名, 双端同口径, 值门不变 ---
    leak36 = [(c, n) for c, n in [
        ("bearer|abcXYZ123", "abcXYZ123"),
        ("bearer@abcXYZ123", "abcXYZ123"),
        ("password|abcXYZ123", "abcXYZ123"),
        ("bearer^abcXYZ123", "abcXYZ123"),
        ("bearer&abcXYZ123", "abcXYZ123"),
        ("bearer#abcXYZ123", "abcXYZ123"),
        ("bearer%abcXYZ123", "abcXYZ123"),
        ("bearer+abcXYZ123", "abcXYZ123"),
        ("bearer*abcXYZ123", "abcXYZ123"),
        ("bearer!abcXYZ123", "abcXYZ123"),
        ("bearer?abcXYZ123", "abcXYZ123"),
        ("bearer;abcXYZ123", "abcXYZ123"),
        ("bearer,abcXYZ123", "abcXYZ123"),
        ("token-abcXYZ123", "abcXYZ123"),
        ("digest|abcXYZ123", "abcXYZ123"),
        ("authorization@abcXYZ123", "abcXYZ123"),
        ("cookie|session=abcXYZ123", "abcXYZ123"),
        ("basic|dXNlcjpwYXNzMTIz", "dXNlcjpwYXNz"),
        ("bearer〔abcXYZ123〕", "abcXYZ123"),
        ("bearer«abcXYZ123»", "abcXYZ123"),
        ("bearer‹abcXYZ123›", "abcXYZ123"),
        ("bearer〚abcXYZ123〛", "abcXYZ123"),
        ("bearer⟨abcXYZ123⟩", "abcXYZ123"),
        ("bearer［abcXYZ123］", "abcXYZ123"),
        (r"bearer\u3014abcXYZ123\u3015", "abcXYZ123"),
        ("bearer<>abcXYZ123", "abcXYZ123"),
        ("bearer{}abcXYZ123", "abcXYZ123"),
        ("bearer[]abcXYZ123", "abcXYZ123"),
        ('bearer""abcXYZ123', "abcXYZ123"),
        ("token<>abcXYZ123", "abcXYZ123"),
        ("bearer|<> abcXYZ123", "abcXYZ123"),
        ("www-authenticate<abcXYZ123>", "abcXYZ123"),
        ("www-authenticate: abcXYZ123", "abcXYZ123"),
        ("www-authenticate/abcXYZ123", "abcXYZ123"),
        ("jwt<abcXYZ123>", "abcXYZ123"),
        ("jwt/abcXYZ123", "abcXYZ123"),
        ("jwt=abcXYZ123", "abcXYZ123"),
        ("jwt abcXYZ123456", "abcXYZ123"),
        ("signature=abcXYZ123", "abcXYZ123"),
        ("signature|abcXYZ123", "abcXYZ123"),
        ("hmac<abcXYZ123>", "abcXYZ123"),
        ("passphrase=abcXYZ123", "abcXYZ123"),
        ("database-url=abcXYZ123", "abcXYZ123"),
        ("database-url<abcXYZ123>", "abcXYZ123"),
        ("connection-string/abcXYZ123", "abcXYZ123"),
        ("databaseUrl=abcXYZ123", "abcXYZ123"),
        ("connectionString=abcXYZ123", "abcXYZ123"),
        ("signature_value=abcXYZ123", "abcXYZ123"),
        ("tokenabcXYZ123456", "abcXYZ123"),
    ]]
    bad36 = [(c, hp.sanitize(c)) for c, n in leak36
             if n in hp.sanitize(c)]
    check("学习36 分隔/括号/空对/新键名粘连全打码", not bad36)
    if bad36:
        print("  leak36:", bad36)
    keep36 = [
        "token|count=3", "bearer@校验失败", "password/reset",
        "password|reset", "bearer, failed", "token, password 已轮换",
        "bearer-token 校验失败", "digest-auth 说明",
        "bearer«校验失败»", "token«count»=3", "bearer<>校验失败",
        "token<>count=3", "jwt 校验失败", "jwt expired",
        "signature policy", "hmac-sha256 校验", "jwt-hs256 算法",
        "signature<rs256>", "passphrase policy",
        "www-authenticate 缺失", "database-url 配置缺失",
        "connection-string 配置缺失", "callbackUrl=https://host/cb",
        "authorization%20failed", "token.count=3",
    ] + keep35r
    check("学习36 正常近邻/锁死清单照显不误伤",
          all(hp.sanitize(c) == c for c in keep36))

    # --- 条件3: quota degraded 接控制台读取方 (第二源派生) ---
    def build_with(live):
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td)
            write_both(td, live)
            return hp.build(td, NOW)

    doc = build_with(good_live())
    check("条件3 pending不算降级 空名单已知无失败 state=ok",
          doc["readFailedProviders"] == [] and doc["state"] == "ok"
          and doc["reasons"] == [])
    doc = build_with(good_live({
        "step": "quota", "ok": True,
        "err": "token=supersecretvalue /home/someone/key",
        "providers": {"glm": False},
        "providerStatus": {"minimax": "read_failed", "glm": "read_failed",
                           "deepseek": "ok",
                           "kimi": "pending_registration"},
        "readFailedProviders": ["glm", "minimax"], "degraded": True}))
    text = json.dumps(doc, ensure_ascii=False)
    check("条件3 read_failed派生排序 degraded 点名 reason",
          doc["readFailedProviders"] == ["glm", "minimax"]
          and doc["state"] == "degraded"
          and any("quota单家读失败" in r and "glm" in r
                  and "minimax" in r for r in doc["reasons"]))
    check("条件3 原始err/providers/providerStatus不进投影",
          "supersecretvalue" not in text and "/home/" not in text
          and "providerStatus" not in doc and "providers" not in doc
          and "pending_registration" not in text)
    doc = build_with(good_live({
        "step": "quota",
        "readFailedProviders": ["minimax", "glm", "glm"]}))
    check("条件3 只剩名单无providerStatus 去重排序受理",
          doc["readFailedProviders"] == ["glm", "minimax"]
          and doc["state"] == "degraded")
    doc = build_with(good_live({"step": "quota",
                                "providerStatus": {}}))
    check("返工 providerStatus空表无信息 未知置null degraded",
          doc["readFailedProviders"] is None
          and doc["state"] == "degraded" and doc["reasons"])
    # 空表带名单/degraded 亦未知 (空表不被名单救活)
    doc = build_with(good_live({"step": "quota",
                                "providerStatus": {},
                                "readFailedProviders": [],
                                "degraded": False}))
    check("返工 providerStatus空表带空名单仍未知",
          doc["readFailedProviders"] is None
          and doc["state"] == "degraded")

    unknown_lives = [
        ("第二源文件缺失", None),
        ("第二源坏JSON", "{bad"),
        ("第二源非对象", '["x"]'),
        ("第二源坏UTF-8", b'{"steps": "\xff"}'),
        ("无quota步", {**good_live(),
                       "steps": [{"step": "realtime", "ok": True}]}),
        ("多quota步", {**good_live(),
                       "steps": [good_live()["steps"][1],
                                 good_live()["steps"][1]]}),
        ("steps非数组", {**good_live(), "steps": {}}),
        ("旧步形只有providers (未重启)",
         good_live({"step": "quota", "ok": True,
                    "providers": {"glm": True}})),
    ]
    bad_unknown = []
    for name, live in unknown_lives:
        d = build_with(live)
        if not (d["readFailedProviders"] is None
                and d["state"] == "degraded" and d["reasons"]):
            bad_unknown.append(name)
    check("条件3 文件/步/字段缺失置null degraded明标未知",
          not bad_unknown)
    if bad_unknown:
        print("  unknown漏:", bad_unknown)

    bad_steps = [
        {"step": "quota", "readFailedProviders": ["/home/someone/x"]},
        {"step": "quota",
         "readFailedProviders": ["sk-fakefakefakefakefake"]},
        {"step": "quota",
         "readFailedProviders": ["ghp_fakefakefakefake"]},
        {"step": "quota",
         "readFailedProviders": ["Ab3dEf6hIjKlMnOpQr"]},
        {"step": "quota", "readFailedProviders": [123]},
        {"step": "quota", "readFailedProviders": "glm"},
        {"step": "quota",
         "readFailedProviders": [f"p{i}" for i in range(17)]},
        {"step": "quota",
         "readFailedProviders": ["glm"] * 33},
        {"step": "quota",
         "providerStatus": {"sk-fakefakefakefakefake": "read_failed"}},
        {"step": "quota", "providerStatus": {"glm": 1}},
        {"step": "quota", "providerStatus": []},
    ]
    bad_shape = []
    for st in bad_steps:
        d = build_with(good_live(st))
        t = json.dumps(d, ensure_ascii=False)
        if not (d["readFailedProviders"] is None
                and d["state"] == "degraded"
                and "abcdefgh12345678" not in t
                and "/home/" not in t):
            bad_shape.append(st)
    check("条件3 坏名/token形/路径形/超上限置null且不回显",
          not bad_shape)
    if bad_shape:
        print("  shape漏:", bad_shape)

    mismatch_steps = [
        {"step": "quota",
         "providerStatus": {"glm": "read_failed"},
         "readFailedProviders": []},
        {"step": "quota",
         "providerStatus": {"glm": "read_failed"},
         "readFailedProviders": ["glm"], "degraded": False},
        {"step": "quota",
         "providerStatus": {"glm": "ok"}, "degraded": True},
        {"step": "quota", "readFailedProviders": ["glm"],
         "degraded": "yes"},
    ]
    check("条件3 providerStatus/名单/degraded对账不一致置null",
          all(build_with(good_live(st))["readFailedProviders"] is None
              and build_with(good_live(st))["state"] == "degraded"
              for st in mismatch_steps))
    doc = project(good_source(), read_failed=None)
    check("条件3 Projector未接第二源默认未知不假绿",
          doc["readFailedProviders"] is None
          and doc["state"] == "degraded")

    # --- 返工三洞: 年龄门 / status 白名单 (空表见上) ---
    def live_mut(mut):
        live = good_live()
        mut(live)
        return live

    stale_lives = [
        ("at过期181s", live_mut(
            lambda l: l.update(at="2026-12-19T15:56:59Z"))),
        ("at缺失", live_mut(lambda l: l.pop("at"))),
        ("at未来", live_mut(
            lambda l: l.update(at="2026-12-19T16:00:01Z"))),
        ("at不可解析", live_mut(lambda l: l.update(at="2020年"))),
        ("at非字符串", live_mut(lambda l: l.update(at=123))),
        ("quota过期121s", live_mut(lambda l: l.update(
            generatedAt={"quota": "2026-12-19T15:57:59Z"}))),
        ("quota缺失", live_mut(lambda l: l.update(generatedAt={}))),
        ("generatedAt缺失", live_mut(lambda l: l.pop("generatedAt"))),
        ("generatedAt非对象", live_mut(
            lambda l: l.update(generatedAt="2026-12-19T15:59:40Z"))),
        ("quota未来", live_mut(lambda l: l.update(
            generatedAt={"quota": "2026-12-19T16:00:01Z"}))),
        ("quota不可解析", live_mut(lambda l: l.update(
            generatedAt={"quota": "not-a-time"}))),
        ("schema不符", live_mut(
            lambda l: l.update(schema="live-producers-loop/v1"))),
        ("schema缺失", live_mut(lambda l: l.pop("schema"))),
        # 非空旧名单过期亦未知, 不冒充现状
        ("非空名单at过期", {**good_live({
            "step": "quota",
            "providerStatus": {"glm": "read_failed"},
            "readFailedProviders": ["glm"], "degraded": True}),
            "at": "2020-01-01T00:00:00Z",
            "generatedAt": {"quota": "2020-01-01T00:00:00Z"}}),
        ("只剩非空名单quota过期", {**good_live({
            "step": "quota", "readFailedProviders": ["glm"]}),
            "generatedAt": {"quota": "2026-12-19T15:00:00Z"}}),
    ]
    bad_stale = [name for name, live in stale_lives
                 if not (build_with(live)["readFailedProviders"]
                         is None
                         and build_with(live)["state"] == "degraded"
                         and build_with(live)["reasons"])]
    check("返工 第二源年龄门过期/缺失/未来/不可解析/schema置null",
          not bad_stale)
    if bad_stale:
        print("  stale漏:", bad_stale)
    # 边界恰 180s/120s 放行; now 不可解析置未知不放行
    doc = build_with(live_mut(lambda l: l.update(
        at="2026-12-19T15:57:00Z",
        generatedAt={"quota": "2026-12-19T15:58:00Z"})))
    check("返工 年龄门边界at180s/quota120s放行 state=ok",
          doc["readFailedProviders"] == [] and doc["state"] == "ok")
    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        write_both(td, good_live())
        doc = hp.build(td, "not-a-time")
    check("返工 now不可解析置null未知不放行",
          doc["readFailedProviders"] is None
          and doc["state"] == "degraded")

    bad_status = ["unknown", "exploded", "Read_Failed", "OK", "",
                   "pending", None, 1, ["ok"]]
    bad_status_leak = []
    for v in bad_status:
        d = build_with(good_live({
            "step": "quota",
            "providerStatus": {"glm": v, "deepseek": "ok"}}))
        t = json.dumps(d, ensure_ascii=False)
        if not (d["readFailedProviders"] is None
                and d["state"] == "degraded"
                and "exploded" not in t and "Read_Failed" not in t):
            bad_status_leak.append(v)
    check("返工 未知status值整字段null不回显",
          not bad_status_leak)
    if bad_status_leak:
        print("  status漏:", bad_status_leak)

    failed = [n for n, ok in CHECKS if not ok]
    print(f"heartbeat_projection test {len(CHECKS)-len(failed)}"
          f"/{len(CHECKS)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

"""Synthetic questions through the built page and the real loopback owner service."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import threading

from playwright.sync_api import expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/orca"))
import goal_web as web
from test_mobile_goal import MobileTests


def check_reply(browser, width):
    case = MobileTests()
    case.setUp()
    other = MobileTests()
    other.setUp()
    server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    origin = f"http://127.0.0.1:{server.server_port}/"
    server.dist = ROOT / "dist"
    server.policy = server.repository = None
    server.auth = b"Bearer fixture-key"
    def use_project(prj):
        server.config = prj.file
        server.owner_session = web.owner_session.Session(web.mobile.wake.read_config(prj.file))
    def question(prj, title):
        return web.mobile.ChannelTasks(prj.db).add_attention("question", title, task_id=prj.ids["a"])
    use_project(case)
    q1, q2 = (question(case, t) for t in ("合成问题甲", "合成问题乙"))
    question(other, "另一项目的首问")
    other_q = question(other, "另一项目的问题")
    assert other.id == case.id and other_q["id"] == q2["id"]  # strong cross-project negative
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ctx = browser.new_context(viewport=dict(width=width, height=844 if width==390 else 900),
                              is_mobile=width==390, has_touch=width==390, service_workers="block")
    pg = ctx.new_page()
    pg.set_default_timeout(10000)
    errors, commands, diagnoses = [], [], []
    fault = {"detail": False, "command": False}
    def intercept(route):
        req = route.request
        if not req.url.startswith(origin):
            errors.append("external request")
            return route.abort()
        if req.url == origin+"api/goal-control" and req.method=="POST":
            action = req.post_data_json["action"]
            if action=="command":
                commands.append(req.post_data_json["command"].split()[0])
            if fault.get(action):
                failure = fault[action]
                fault[action] = False
                if failure == 500:
                    diagnoses.append("detail_500")
                    return route.fulfill(status=500, content_type="application/json", body='{"error":"internal_error"}')
                if action=="command":  # host commits; only the response is lost
                    response = route.fetch()
                    assert response.status==200
                    response.dispose()
                diagnoses.append(action)
                return route.fulfill(status=200, content_type="application/json", body='{"result":')
        return route.continue_()
    pg.route("**/*", intercept)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("dialog", lambda dialog: dialog.accept())
    def button(name): return pg.get_by_role("button", name=name, exact=True)
    def box(title): return pg.locator("article").filter(has=pg.get_by_text(title, exact=True)).get_by_placeholder("填写回复")
    def connect():
        pg.get_by_label("主机控制密钥").fill("fixture-key")
        button("连接主机").click()
        button("沟通").click()
    def interrupt():
        fault["detail"] = True
        button("刷新").click()
        expect(pg.get_by_text("这一页数据读取失败", exact=False)).to_be_visible()
        expect(pg.get_by_placeholder("填写回复")).to_have_count(0)
        expect(button("提交回复")).to_have_count(0)
    def no_persistence():
        state = json.dumps([ctx.storage_state(indexed_db=True),pg.evaluate("Object.entries(sessionStorage)")],ensure_ascii=False)
        assert draft1 not in state and draft2 not in state
    draft1, draft2 = "甲的未发原文（仅内存）", "乙的未发原文"
    try:
        pg.goto(origin)
        connect()
        a,b = box(q1["title"]),box(q2["title"])
        a.fill(draft1); b.fill(draft2)
        before = case.owner("inbox")
        interrupt(); no_persistence()
        button("重试").click()
        expect(a).to_have_value(draft1); expect(b).to_have_value(draft2)
        assert case.owner("inbox")==before and not commands
        # Temporary internal failures are not evidence of a changed grant.
        fault["detail"] = 500
        button("刷新").click()
        expect(pg.get_by_placeholder("填写回复")).to_have_count(0)
        button("重试").click()
        expect(a).to_have_value(draft1); expect(b).to_have_value(draft2)
        # ABA: a real detail rejection after revocation invalidates the old draft
        # even if the exact former grant and inbox later become readable again.
        interrupt()
        grant = case.file.read_bytes()
        config = json.loads(grant)
        config["goals"] = []
        case.file.write_text(json.dumps(config))
        with pg.expect_response(lambda r:r.url==origin+"api/goal-control" and r.status==409
                               and r.request.post_data_json["action"]=="detail") as denied:
            button("重试").click()
        assert "application/json" in denied.value.headers["content-type"]
        expect(pg.locator(".gc-banner[role=alert]")).to_contain_text("未确认，请刷新重试。")
        expect(pg.get_by_placeholder("填写回复")).to_have_count(0)
        expect(button("提交回复")).to_have_count(0)
        case.file.write_bytes(grant)
        assert case.owner("inbox")==before
        button("重试").click()
        expect(a).to_have_value(""); expect(b).to_have_value("")
        assert not commands
        a.fill(draft1); b.fill(draft2)
        # Same IDs, but the verified snapshot changed before recovery.
        interrupt()
        question(case, "新到的问题")
        assert case.owner("inbox")["token"] != before["token"]
        button("重试").click()
        expect(a).to_have_value(""); expect(b).to_have_value("")
        # A committed answer with a lost acknowledgement must never be replayed.
        a.fill(draft1); fault["command"] = True
        a.locator("..").get_by_role("button", name="提交回复").click()
        expect(pg.locator(".gc-banner[role=alert]")).to_contain_text("操作结果未知")
        receipt = web.mobile.ChannelTasks(case.db).get_attention(q1["id"])
        assert receipt["state"]=="resolved" and receipt["resolution"]==draft1
        button("刷新").click()
        expect(a).to_have_count(0); expect(b).to_have_value("")
        assert commands==["answer"]
        # Same goal and item identifiers even though the real workspace, session and grant differ.
        b.fill(draft2)
        interrupt()
        use_project(other)
        with pg.expect_response(lambda r:r.url==origin+"api/goal-control" and r.status==412):
            button("重试").click()
        expect(pg.get_by_label("主机控制密钥")).to_have_value("")
        expect(pg.get_by_placeholder("填写回复")).to_have_count(0)
        connect()
        n=box(other_q["title"])
        expect(n).to_have_value("")
        # Expiry is the actual lease deadline; only the view clock is advanced.
        n.fill(draft1); interrupt()
        expires_at = datetime.fromtimestamp(other.contract["expiresAt"]+1, tz=timezone.utc)
        pg.clock.set_fixed_time(expires_at)
        button("重试").click()
        expect(pg.locator("article").filter(has=pg.get_by_text(other_q["title"], exact=True)).get_by_text("已过期，请刷新核对。", exact=True)).to_be_visible()
        expect(n).to_have_count(0); expect(button("提交回复")).to_have_count(0)
        no_persistence()
        assert commands==["answer"] and diagnoses==["detail","detail_500","detail","detail","command","detail","detail"] and not errors
    finally:
        ctx.close()
        server.shutdown()
        server.server_close()
        case.doCleanups()
        other.doCleanups()

"""Offline Chromium checks for all five authenticated goal-control entry modes."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import subprocess
import tempfile

spec = importlib.util.spec_from_file_location("drafts", Path(__file__).with_name("test-orca-goal-drafts-browser.py"))
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


def exercise(browser, url, width, height):
    page = browser.new_page(viewport={"width": width, "height": height})
    page.set_default_timeout(5000)
    errors, calls = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda dialog: dialog.accept())
    detail = deepcopy(base.DETAILS["goal-a"])
    detail["status"]["phase"] = "ready"
    detail["brain"] = {
        "original": "保留每个原始要求", "waiting": "等待独立核对", "decisions": ["先做周末班次"],
        "activity": {"seats": ["bing.1"], "workers": 1, "released": 2, "remoteStopped": False},
        "memories": [{"source": "本人确认", "scope": "排班", "id": "pref", "version": 1, "text": "周末优先"}],
        "spend": {"unit": "CREDIT", "capMicros": "500000", "actualMicros": None},
    }
    item = dict(id="ask", type="approval", title="是否发布", body="需要确认", items=[],
                recommendation="保留草案", reason="未核对", consequence="仅供内部阅读")
    detail["inbox"] = {"token": "token", "items": [item, item, dict(item, id="old", expiresAt=1)]}
    deny = False

    def api(route):
        nonlocal deny
        assert route.request.headers["authorization"] == "Bearer fixture-key"
        payload = route.request.post_data_json
        calls.append(payload)
        action = payload["action"]
        if deny:
            return route.fulfill(status=403, json={})
        if action == "list":
            return route.fulfill(json={"goals": base.GOALS[:1]})
        if action == "detail":
            return route.fulfill(json=detail)
        if action == "memory-correct":
            assert payload == dict(action=action, id="goal-a", ref="pref", version=1, text="周一优先")
            detail["brain"]["memories"][0].update(version=2, text="周一优先")
        elif action == "memory-withdraw":
            assert payload == dict(action=action, id="goal-a", ref="pref", version=2)
            detail["brain"]["memories"] = []
        elif action == "command":
            assert payload["command"] == "reject token ask"
            detail["inbox"]["items"] = []
        else:
            raise AssertionError(action)
        route.fulfill(json={"ok": True})

    page.route("**/api/goal-control", api)
    for focus in ("总览", "沟通", "任务", "动态", "更多"):
        page.goto(url + "?focus=" + focus, wait_until="networkidle")
        page.get_by_role("button").first.click()
        page.get_by_label("主机控制密钥").fill("fixture-key")
        page.get_by_role("button", name="连接主机").click()
        page.get_by_label("选择目标").wait_for()
        if focus == "总览":
            page.get_by_text("等待独立核对", exact=True).wait_for()
            page.get_by_text("先做周末班次").wait_for()
            detail["brain"]["waiting"] = "已重新核对"
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            page.get_by_text("已重新核对").wait_for()
            before = len(calls)
            detail["brain"]["waiting"] = "已收到新快照"
            page.evaluate("""async () => {
                const {startSse} = await import("/src/sse.ts")
                let stream
                window.EventSource = class extends EventTarget {
                    constructor(){super(); stream=this}
                    close(){}
                }
                const stop=startSse(()=>{})
                for(let i=0;i<25;i++)stream.dispatchEvent(new MessageEvent("STATE_SNAPSHOT", {
                    data:'{"channel":"channel"}',lastEventId:"1"
                }))
                stop()
            }""")
            page.get_by_text("已收到新快照").wait_for()
            assert len(calls) == before + 1
        elif focus == "沟通":
            page.get_by_text("已过期，请刷新核对。").wait_for()
            assert page.get_by_text("全部同意").count() == 1
            page.get_by_text("拒绝", exact=True).click()
            page.get_by_text("当前目标没有待审批或待回复的事项。").wait_for()
        elif focus == "任务":
            page.get_by_text("原始要求", exact=True).click()
            page.get_by_text("保留每个原始要求").wait_for()
            page.get_by_text("暂停目标", exact=True).wait_for()
        elif focus == "动态":
            page.get_by_text("临时执行者 1 人 · 已释放 2 人").wait_for()
            page.get_by_text("外部是否停止尚未核实。").wait_for()
        else:
            page.get_by_text("上限 0.5 额度 · 实际支出 待核对").wait_for()
            page.get_by_label("记忆内容").fill("周一优先")
            page.get_by_text("保存更正", exact=True).click()
            page.get_by_text("个人记忆已更新。").wait_for()
            page.get_by_text("撤回记忆", exact=True).click()
            page.get_by_text("暂无可用记忆。").wait_for()
            deny = True
            page.get_by_role("button", name="刷新", exact=True).first.click()
            page.get_by_label("主机控制密钥").wait_for()
            assert not page.get_by_text("暂无可用记忆。").count()
        base.assert_no_overflow(page, focus)
        assert not errors, errors
    print(f"{width}×{height}: all five goal views, authorization and mobile layout passed")
    page.close()


def exercise_owner(browser, url):
    """Use the real loopback handler, isolated ledger and one owner session."""
    import sys
    import threading
    sys.path.insert(0, str(base.ROOT / "backend/orca"))
    import goal_web
    import owner_memory
    from test_mobile_goal import MobileTests
    case = MobileTests()
    case.setUp()
    server = goal_web.ThreadingHTTPServer(("127.0.0.1", 0), goal_web.Handler)
    server.config, server.auth = case.file, b"Bearer fixture-key"
    server.policy = server.repository = None
    origin = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = browser.new_page()
    page.set_default_timeout(6000)
    page.on("dialog", lambda dialog: dialog.accept())
    def forward(route):
        # Vite and the temporary owner service have different loopback ports.
        import http.client
        conn = http.client.HTTPConnection(*server.server_address, timeout=4)
        try:
            req = route.request
            assert req.headers["origin"] == url.split("/scripts/")[0]
            conn.request(req.method, "/api/goal-control", req.post_data_buffer, {
                "Origin": origin, "Authorization": req.headers["authorization"],
                "Content-Type": req.headers["content-type"]})
            response = conn.getresponse()
            route.fulfill(status=response.status, body=response.read(), content_type="application/json")
        finally:
            conn.close()
    page.route("**/api/goal-control", forward)
    try:
        owner_memory.import_item(case.db, case.id, "pref", source="本人确认", scope="研究",
                                 text="原始选择", authorized=True)
        page.goto(url + "?focus=更多", wait_until="networkidle")
        page.get_by_role("button").first.click()
        page.get_by_label("主机控制密钥").fill("fixture-key")
        page.get_by_role("button", name="连接主机").click()
        page.get_by_label("记忆内容").fill("真实接口更正")
        page.get_by_text("保存更正", exact=True).click()
        page.get_by_text("个人记忆已更新。").wait_for()
        assert owner_memory.list_items(case.db, case.id)[0]["text"] == "真实接口更正"
        page.get_by_text("撤回记忆", exact=True).click()
        page.get_by_text("暂无可用记忆。").wait_for()
        assert owner_memory.list_items(case.db, case.id) == []
        print("Authenticated loopback owner changes persisted")
    finally:
        page.close()
        server.shutdown()
        server.server_close()
        case.doCleanups()


def main():
    port = base.free_port()
    url = f"http://127.0.0.1:{port}/scripts/fixtures/goal-brief.html"
    with tempfile.TemporaryFile() as log:
        server = subprocess.Popen([base.ROOT / "node_modules/.bin/vite", "--host", "127.0.0.1",
                                   "--port", str(port), "--strictPort"], cwd=base.ROOT,
                                  stdout=log, stderr=subprocess.STDOUT)
        try:
            base.wait_server(url, server)
            with base.sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True, executable_path=base.CHROMIUM)
                exercise_owner(browser, url)
                exercise(browser, url, 390, 844)
                exercise(browser, url, 1440, 900)
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)


if __name__ == "__main__":
    main()

"""Offline Chromium checks for all five authenticated goal-control entry modes."""
from copy import deepcopy
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile

spec = importlib.util.spec_from_file_location("drafts", Path(__file__).with_name("test-orca-goal-drafts-browser.py"))
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


def room_fixture():
    options = ["固定班次", "轮换班次"]
    pro = dict(recommendation=options[1], alternative=options[0], reason="stable", feasible=options,
               weights=[5000, 8000], boundaries=[dict(weight="2/5", before=options[0], after=options[1])],
               assessments=[dict(name=name, short=short, long=long, eligible=True, reversible=True,
                                 evidence=["模拟排班表"], failure=risk, reopen="志愿者可用时间变化")
                            for name, short, long, risk in ((options[0], 5, 2, "长期负担不均"),
                                                            (options[1], 3, 5, "交接易遗漏"))])
    return dict(personal=options[0], professional=pro, consultation=dict(reason="stable", extra=0,
                planned=0, independent_families=0), culture=dict(views=[dict(method="节令习俗",
                source="模拟访谈记录", version=3, basis="志愿者提及节日团聚", interpretation="节日前保留换班余地。",
                limitations="个人观点，需核对实际出勤。", disagreement="有人偏好固定班次。")]),
                options=options, version="decision-1", responded=False)


def exercise_rooms(page, detail, width):
    page.get_by_text("我的选择", exact=True).wait_for()
    assert page.get_by_text("选择与取舍研究室", exact=True).count() == 0
    page.get_by_role("button", name="先看建议").click()
    page.get_by_text("预测与专业建议有分歧").wait_for()
    page.get_by_text("玄学咨询室", exact=True).wait_for()
    base.assert_no_overflow(page, "两室")
    if directory := os.environ.get("GOAL_SCREEN_DIR"):
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        page.locator(".gc-rooms").evaluate("el=>el.scrollIntoView({block:'start'})")
        page.wait_for_timeout(350)
        page.screenshot(path=target / f"rooms-{width}.png")
    page.get_by_text("查看依据、风险与改选条件").click()
    page.get_by_text("长期权重跨过 2/5", exact=False).wait_for()
    page.get_by_role("button", name="不支持", exact=True).click()
    page.get_by_text("已记录你的反馈。").wait_for()
    page.get_by_role("button", name="有帮助", exact=True).click()
    page.get_by_text("玄学咨询室", exact=True).wait_for(state="detached")
    page.get_by_label("我的方案").select_option("轮换班次")
    if width < 500:
        page.get_by_label("记入本项目", exact=False).check()
    page.get_by_role("button", name="记录选择", exact=True).click()
    page.get_by_text("已记录本次选择。").wait_for()
    detail["brain"]["rooms"] = dict(blind=True, options=room_fixture()["options"],
                                     version="decision-2", responded=False)
    page.get_by_role("button", name="刷新", exact=True).first.click()
    page.get_by_label("我的方案").select_option("固定班次")
    page.get_by_label("记入本项目", exact=False).check()
    page.get_by_role("button", name="记录选择", exact=True).click()
    page.get_by_text("已记录本次选择。").wait_for()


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
        "rooms": dict(blind=True, options=room_fixture()["options"], version="decision-1", responded=False),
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
        rooms = detail["brain"]["rooms"]
        if action == "decision-reveal":
            assert payload == dict(action=action, id="goal-a", version="decision-1")
            detail["brain"]["rooms"] = room_fixture()
        elif action == "decision-feedback":
            culture = payload["track"] == "culture"
            assert payload == dict(action=action, id="goal-a", version="decision-1",
                                   track="culture" if culture else "professional",
                                   source="模拟访谈记录" if culture else "professional",
                                   sourceVersion=3 if culture else 1, outcome="helpful" if culture else "refuted")
            if culture:
                del rooms["culture"]  # Simulate source withdrawal before next snapshot.
        elif action == "decision-choice":
            blind = rooms.get("blind", False)
            assert payload == dict(action=action, id="goal-a", version=rooms["version"],
                                   choice="固定班次" if blind else "轮换班次", once=not blind and width >= 500)
            if blind:
                detail["brain"]["memories"].append(dict(source="本人明确选择", scope="当前项目",
                    id="choice", version=1, text=payload["choice"], options=rooms["options"]))
            rooms.update(responded=True)
        elif action == "memory-correct":
            choice = payload["ref"] == "choice"
            assert payload == dict(action=action, id="goal-a", ref="choice" if choice else "pref",
                                   version=1, text="轮换班次" if choice else "周一优先")
            detail["brain"]["memories"][int(choice)].update(version=2, text=payload["text"])
        elif action == "memory-withdraw":
            assert payload == dict(action=action, id="goal-a", ref=payload["ref"], version=2)
            detail["brain"]["memories"] = [m for m in detail["brain"]["memories"] if m["id"] != payload["ref"]]
        elif action == "command" and payload["command"] == "results":
            return route.fulfill(json=dict(verified=False, token="denied",
                results=[dict(step="step-1", output="未核实的产物", sha256="0"*64)],
                checks=[dict(line=1, step="step-1", criterion="排班表", verified=False)]))
        elif action == "command" and payload["command"] == "files":
            return route.fulfill(json={"files": []})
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
            exercise_rooms(page, detail, width)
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
            detail.update(delegated=True)
            detail["status"]["phase"] = "waiting_user_acceptance"
            page.get_by_role("button", name="成果", exact=True).click()
            page.get_by_text("独审证据未通过核验", exact=False).wait_for()
            assert page.get_by_text("确认最终验收", exact=True).count() == 0
            assert page.get_by_text("独审通过的成果", exact=False).count() == 0
            assert not page.get_by_text("未核实的产物", exact=True).count()
            assert not page.get_by_text("查看成果", exact=False).count()
            detail.update(delegated=False)
            detail["status"]["phase"] = "ready"
        elif focus == "动态":
            page.get_by_text("临时执行者 1 人 · 已释放 2 人").wait_for()
            page.get_by_text("外部是否停止尚未核实。").wait_for()
        else:
            page.get_by_text("上限 0.5 额度 · 实际支出 待核对").wait_for()
            selected = page.get_by_label("已记住的选择")
            assert selected.input_value() == "固定班次"
            selected.select_option("轮换班次")
            article = page.locator("article").filter(has=selected)
            article.get_by_text("保存更正", exact=True).click()
            page.get_by_text("个人记忆已更新。").wait_for()
            assert selected.input_value() == "轮换班次"
            article.get_by_text("撤回记忆", exact=True).click()
            selected.wait_for(state="detached")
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
    server.owner_session = goal_web.owner_session.Session(goal_web.mobile.wake.read_config(case.file))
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
                "Content-Type": req.headers["content-type"],
                **({"X-Owner-Session": req.headers["x-owner-session"]} if "x-owner-session" in req.headers else {})})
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
        store = goal_web.mobile.ChannelTasks(case.db)
        store.add_attention("approval", "发布排班表", task_id=case.ids["a"], items=["公告栏"])
        page.get_by_role("button", name="待办", exact=True).click()
        page.get_by_text("建议 · 先逐项核对授权范围，有疑问请暂缓决定。").wait_for()
        page.get_by_text("依据 · 目标授权范围：" + case.contract["boundaries"]).wait_for()
        page.get_by_text("影响 · 同意将批准全部事项。拒绝会关闭申请并暂停相关任务，继续执行需重新授权。").wait_for()
        page.get_by_role("button", name="拒绝", exact=True).click()
        page.get_by_text("当前目标没有待审批或待回复的事项。").wait_for()
        page.get_by_role("button", name="进度", exact=True).click()
        page.get_by_text("审批已拒绝，相关任务已暂停。", exact=False).wait_for()
        page.get_by_role("button", name="暂停目标").click()
        page.get_by_role("heading", name="已暂停", exact=True).wait_for()
        assert not page.get_by_role("button", name="恢复执行").count()
        assert not page.get_by_role("button", name="请 Muse 重排").count()
        print("Rejected approval remains paused without a resume or replan action")
        other = MobileTests()
        try:
            other.setUp()
            assert case.id == other.id
            case.file.write_text(other.file.read_text())
            page.get_by_role("button", name="刷新", exact=True).first.click()
            page.get_by_text("项目或授权已变更，请重新连接。").wait_for()
            assert page.get_by_label("主机控制密钥").input_value() == ""
            assert not page.get_by_label("选择目标").count()
            print("Workspace change disconnected the old page")
        finally:
            other.doCleanups()
        from test_decision_host import Chain
        from decision_host import _ids
        from decision_record import room_outcomes
        import time
        chain = Chain()
        try:
            chain.setUp()
            from functools import partial
            from unittest.mock import patch
            import json
            chain.rule["repairLimit"] = 1
            chain.policy_path.write_text(json.dumps(chain.policy))
            server.config, server.policy = chain.path, chain.policy_path
            server.owner_session = goal_web.owner_session.Session(goal_web.mobile.wake.read_config(chain.path))
            original = goal_web.goal_intake.process
            chain.enterContext(patch.object(goal_web.goal_intake, "process", partial(original, factory=chain.factory)))
            page.goto(url + "?focus=总览", wait_until="networkidle")
            page.get_by_role("button").first.click()
            page.get_by_label("主机控制密钥").fill("fixture-key")
            page.get_by_role("button", name="连接主机").click()
            page.get_by_role("button", name="新目标", exact=True).click()
            page.get_by_placeholder("完整输入任务原文").fill(chain.envelope["originalInput"])
            page.get_by_role("button", name="生成计划提案").click()
            start = page.get_by_role("button", name="确认委托并开始规划")
            start.wait_for()
            page.get_by_text("允许的操作 · 调研、编写文档", exact=True).wait_for()
            page.get_by_text("独审驳回后可自动返工，整份委托最多 1 次，费用计入原上限。", exact=True).wait_for()
            assert not chain.prompts()
            if directory := os.environ.get("GOAL_SCREEN_DIR"):
                target = Path(directory)
                target.mkdir(parents=True, exist_ok=True)
                start.locator("..").screenshot(path=target / "mandate.png")
            start.click()
            page.get_by_label("我的方案").wait_for()
            page.get_by_text("独审驳回后可自动返工，整份委托已用 0/1 次。", exact=True).wait_for()
            assert len(chain.prompts()) == 1
            chain.goal = page.get_by_label("选择目标").input_value()
            chain.version = chain.api("detail")["brain"]["rooms"]["version"]
            from owner_chain_browser import check_evidence, expired_memory, hidden_culture, interrupt_choice, stale_recovery
            interrupt_choice(page, chain)
            page.get_by_text("文化注解", exact=True).wait_for()
            page.get_by_role("button", name="有帮助", exact=True).click()
            page.get_by_text("已记录你的反馈。").wait_for()
            notes = owner_memory.list_items(chain.db, chain.goal)
            assert any(item.get("options") and item["text"] == "干净重建" for item in notes)
            feedback = room_outcomes(chain.db, **_ids(chain.rule, chain.version), track="culture",
                                     source="传统资料", source_version=2, now=int(time.time()))
            assert [item["outcome"] for item in feedback] == ["helpful"]
            hidden_culture(page, url, chain)
            expired_memory(page, url, chain)
            base.assert_no_overflow(page, "过期记忆")
            stale_recovery(page, url, server)
            print("Hidden source withdrawn, stale recovery rejected")
            check_evidence(page, url, server)
            base.assert_no_overflow(page, "证据异常")
            from owner_diff_browser import check_diff, check_restricted_queue
            check_diff(page, url, server, base.assert_no_overflow)
            check_restricted_queue(page, url, server, base.assert_no_overflow)
            print("Mobile engineering cache cleared and independent step advanced with restricted review")
            print("Owner feedback recovered, expired memory withdrawn, signed evidence rechecked")
        finally:
            chain.doCleanups()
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
    import sys
    if sys.platform == "linux":
        from offline_processes import adopt_orphans, collect_orphans
        adopt_orphans()
        try:
            main()
        finally:
            collect_orphans()
    else:
        main()

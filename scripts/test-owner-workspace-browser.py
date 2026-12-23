"""Exercise the real workspace root and synthetic owner ledger entirely offline."""
from copy import deepcopy
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("drafts", Path(__file__).with_name("test-orca-goal-drafts-browser.py"))
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

ENTRIES = {
    "总览": ("chat", "目标与决定"),
    "沟通": ("decision", "目标待办"),
    "任务": ("tasks", "目标指挥台"),
    "动态": ("agents", "目标执行情况"),
    "更多": ("more", "个人记忆与费用"),
}


def fixture():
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
    expired = dict(id="old", type="approval", title="上周排班", body="过期申请", items=[], expiresAt=1)
    detail["inbox"] = {"token": "token", "items": [item, item, expired]}
    return detail


def capture(page, name):
    if out := os.getenv("GOAL_SCREEN_DIR"):
        Path(out).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=Path(out) / f"{page.viewport_size['width']}-{name}.png", animations="disabled")


def visible_at_center(locator):
    locator.wait_for()
    locator.scroll_into_view_if_needed()
    assert locator.evaluate("""node => {
        const r = node.getBoundingClientRect()
        const hit = document.elementFromPoint(r.left+r.width/2, r.top+r.height/2)
        return node.contains(hit) && r.left >= -1 && r.right <= innerWidth+1 &&
            r.top >= -1 && r.bottom <= innerHeight+1 && node.scrollWidth <= node.clientWidth+1
    }"""), locator


def verify(dialog, focus):
    def read(label):
        visible_at_center(dialog.get_by_text(label, exact=True))

    assert dialog.get_by_label("选择目标").input_value() == "goal-a"
    active = {"总览": "总览", "沟通": "待办 1", "任务": "进度", "动态": "动态", "更多": "记忆与费用"}
    current = dialog.locator('nav button[aria-current="page"]')
    base.expect(current).to_have_text(active[focus])
    visible_at_center(current)
    assert "goal-a" not in dialog.inner_text() and "bing.1" not in dialog.inner_text()
    if focus == "总览":
        read(base.GOALS[0]["title"])
        read("等待独立核对")
        read("先做周末班次")
    elif focus == "沟通":
        read("需要你处理 · 1")
        read("建议 · 保留草案")
        read("依据 · 未核对")
        read("影响 · 仅供内部阅读")
        read("已过期，请刷新核对。")
        read("全部同意")
        assert dialog.get_by_text("是否发布", exact=True).count() == 1
        assert not dialog.locator("article").filter(has_text="过期申请").get_by_role("button").count()
    elif focus == "任务":
        dialog.get_by_text("原始要求", exact=True).click()
        read("保留每个原始要求")
        read("暂停目标")
    elif focus == "动态":
        read("活动席位 · 兵部 · 1 席")
        read("临时执行者 1 人 · 已释放 2 人")
        read("外部是否停止尚未核实。")
    else:
        read("上限 0.5 额度 · 实际支出 待核对")
        read("本人确认")
        read("适用范围 · 排班")
        assert dialog.get_by_label("记忆内容").input_value() == "周末优先"
        read("保存更正")
        read("撤回记忆")


def exercise(browser, dist, width, height):
    url = "http://127.0.0.1/"
    mobile = width == 390
    ctx = browser.new_context(viewport={"width": width, "height": height}, is_mobile=mobile,
                              has_touch=mobile, service_workers="block")
    errors, detail = [], fixture()
    goals = list(base.GOALS)
    other = deepcopy(base.DETAILS["goal-b"])
    other["brain"] = {"waiting": "等待香草复核", "memories": [], "decisions": []}
    pending = []
    hold_snapshot = True

    def serve(route):
        request = route.request
        if not request.url.startswith(url):
            errors.append("external request")
            return route.abort()
        path = urlsplit(request.url).path
        if path == "/console-snapshot.json" and hold_snapshot:
            pending.append(route)
            return
        if path == "/api/goal-control":
            assert request.headers.get("authorization") == "Bearer fixture-key"
            payload = request.post_data_json
            if payload["action"] == "list":
                return route.fulfill(json={"goals": goals})
            assert payload["action"] == "detail" and payload["id"] in {g["id"] for g in goals}, payload
            return route.fulfill(json=detail if payload["id"] == "goal-a" else other)
        if path == "/" or re.fullmatch(r"/assets/[\w.-]+\.(js|css)", path):
            return route.fulfill(path=dist / (path[1:] or "index.html"))
        return route.fulfill(status=404)

    ctx.route("**/*", serve)
    ctx.route_web_socket("**/*", lambda ws: ws.close())
    page = ctx.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(8000)
    # The owner's authenticated goal entry must work before team data arrives.
    with page.expect_request("**/console-snapshot.json"):
        page.goto(url + "?team=1")
    first = "总览" if mobile else "任务"
    first_entry = page.locator("main").get_by_role("button", name=re.compile("^" + ENTRIES[first][1] + "："))
    first_entry.wait_for()
    assert page.locator("main").get_by_text("读取中…", exact=True).is_visible()
    first_entry.click()
    early_dialog = page.get_by_role("dialog", name=ENTRIES[first][1], exact=True)
    early_dialog.get_by_label("主机控制密钥").wait_for()
    assert pending and not page.evaluate("!!window.__bootMarks?.['live-rendered']")
    hold_snapshot = False
    for request in pending:
        request.fulfill(status=404)
    page.wait_for_function("() => !!window.__bootMarks?.['live-rendered']")
    # Completing the failed dashboard fetch must not unmount an open owner dialog.
    early_dialog.get_by_label("主机控制密钥").wait_for()
    capture(page, "unconnected")
    early_dialog.get_by_role("button", name="返回" + ENTRIES[first][1] + "的上一级").click()
    early_dialog.wait_for(state="detached")
    capture(page, "root")
    nav = page.locator('nav[aria-label="主导航"]' if mobile else "aside")
    if mobile:
        assert nav.get_by_role("button").all_text_contents() == list(ENTRIES)

    def activate(locator):
        locator.tap() if mobile else locator.click()

    for focus, (view, title) in ENTRIES.items():
        try:
            tab = nav.get_by_role("button", name=focus if mobile else "打开"+focus, exact=True)
            visible_at_center(tab)
            activate(tab)
            main = page.locator(f'main[data-view="{view}"]')
            entry = main.get_by_role("button", name=re.compile("^" + title + "："))
            visible_at_center(entry)
            assert tab.get_attribute("aria-current") == "true"
            base.assert_no_overflow(page, focus)
            capture(page, view + "-entry")
            activate(entry)
            dialog = page.get_by_role("dialog", name=title, exact=True)
            key = dialog.get_by_label("主机控制密钥")
            assert key.input_value() == ""
            assert not dialog.get_by_label("选择目标").count()
            key.fill("fixture-key")
            activate(dialog.get_by_role("button", name="连接主机", exact=True))
            dialog.get_by_label("选择目标").wait_for()
            verify(dialog, focus)
            base.assert_no_overflow(page, focus)
            capture(page, view)
            # Modal subpages must cover the underlying workspace, including desktop actions.
            assert dialog.evaluate("""node => {
                const box = node.getBoundingClientRect()
                return box.width >= innerWidth-1 && box.height >= innerHeight-1 &&
                    node.contains(document.elementFromPoint(innerWidth-20, innerHeight/2))
            }"""), (width, focus, dialog.bounding_box())
            if focus == "总览":
                # Stay in one authenticated session across all entry modes.
                workspace = page.locator("[data-home-subpage]")
                for section, mode in (("待办 1", "沟通"), ("进度", "任务"), ("动态", "动态"),
                                      ("记忆与费用", "更多"), ("总览", "总览")):
                    activate(workspace.get_by_role("button", name=section, exact=True))
                    target = page.get_by_role("dialog", name=ENTRIES[mode][1], exact=True)
                    target.wait_for()
                    verify(target, mode)
                    base.assert_no_overflow(page, section)
                chooser = dialog.get_by_label("选择目标")
                chooser.select_option("goal-b")
                dialog.get_by_text("等待香草复核", exact=True).wait_for()
                assert "先做周末班次" not in dialog.inner_text()
                # Losing the selected goal on refresh cannot silently switch projects.
                goals.pop()
                activate(dialog.get_by_role("button", name="刷新", exact=True))
                dialog.get_by_text("原目标已不可用，请重新选择。").wait_for()
                assert not chooser.input_value() and "等待香草复核" not in dialog.inner_text()
                chooser.select_option("goal-a")
                dialog.get_by_text("先做周末班次", exact=True).wait_for()
                print(width, "同一连接切换与项目失效", "passed", flush=True)
            if focus == "沟通":
                # Let a visible, actionable approval expire with the page still open.
                pending_item = detail["inbox"]["items"][0]
                pending_item.update(title="限时发布", expiresAt=page.evaluate("Date.now()/1000 + 2"))
                activate(dialog.get_by_role("button", name="刷新", exact=True))
                card = dialog.locator("article").filter(has_text="限时发布")
                card.get_by_role("button", name="全部同意", exact=True).wait_for()
                card.get_by_text("已过期，请刷新核对。", exact=True).wait_for()
                dialog.get_by_text("需要你处理 · 0", exact=True).wait_for()
                assert not card.get_by_role("button").count()
                assert not dialog.locator(".gw-badge").count()
                capture(page, "decision-expired")
            if focus == "更多":
                activate(dialog.get_by_role("button", name="断开", exact=True))
                key.wait_for()
                assert key.input_value() == "" and not dialog.get_by_label("记忆内容").count()
            if focus == "总览":
                page.go_back()
            elif not mobile and focus == "动态":
                page.keyboard.press("Escape")
            else:
                activate(dialog.get_by_role("button", name="返回" + title + "的上一级"))
            dialog.wait_for(state="detached")
            visible_at_center(entry)
            assert not errors, errors
            print(width, focus, "passed", flush=True)
        except Exception:
            capture(page, view + "-failure")
            print(width, focus, errors, flush=True)
            raise
    ctx.close()
    assert not errors, errors


def main():
    with tempfile.TemporaryDirectory() as private:
        os.environ.update(HOME=private, TMPDIR=private, NO_PROXY="127.0.0.1")
        tempfile.tempdir = private
        dist = Path(private) / "dist"
        # Build isolated test assets only. The packaging and licence gate runs separately.
        vite = """
            import {build} from "vite"
            import tailwind from "@tailwindcss/vite"
            await build({configFile:false, plugins:[tailwind()], base:"./", logLevel:"error",
              build:{outDir:process.argv[1],copyPublicDir:false,target:"es2022"}})
        """
        subprocess.run(["node", "--input-type=module", "-e", vite, dist], check=True, cwd=base.ROOT)
        with base.sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=base.CHROMIUM, args=[
                "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
            for width, height in [(390, 844), (1440, 900)]:
                exercise(browser, dist, width, height)
            browser.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("This regression test requires assertions enabled.")
    if sys.platform == "linux":
        from offline_processes import adopt_orphans, collect_orphans
        adopt_orphans()
        try:
            main()
        finally:
            collect_orphans()
    else:
        main()

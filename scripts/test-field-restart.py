"""Exercise built assets and a real restarting loopback host, with a single injected truncated response."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from field_reply_recovery import check_reply

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def host(folder, port=0):
    config = folder / "host.json"
    if not config.exists():
        config.write_text(json.dumps(dict(version=1, goals=[], db=str(folder/"tasks.json"),
                                          dataDir=str(folder))))
    cmd = [sys.executable, "-IB", str(ROOT/"backend/orca/goal_web.py"), str(config), "--port", str(port)]
    with subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, text=True,
                          env=dict(PATH=os.environ["PATH"], HOME=str(folder),
                                   CONSOLE_DATA_DIR=str(folder))) as child:
        try:
            with selectors.DefaultSelector() as ready:
                ready.register(child.stdout, selectors.EVENT_READ)
                if not ready.select(15):
                    raise TimeoutError("host did not start")
            url = child.stdout.readline().split()[0]
            assert urlsplit(url).hostname == "127.0.0.1"
            yield url
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)


def check(browser, folder, width):
    page = browser.new_page(viewport={"width": width, "height": 844 if width == 390 else 900})
    errors, tokens = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    def listing(response):
        return (response.url == url + "/api/goal-control" and response.request.method == "POST"
                and response.request.post_data_json.get("action") == "list")

    def private():
        state = json.dumps([page.context.storage_state(indexed_db=True),
                            page.evaluate("() => Object.entries(sessionStorage)")], ensure_ascii=False)
        if any(value in state for value in [key.read_text(), draft, *tokens]):
            raise AssertionError("unexpected persistent session data")
    page.set_default_timeout(10000)
    key = folder/".goal-web-key"
    secret = page.get_by_label("主机控制密钥")
    nav = page.get_by_role("navigation", name="主导航")
    draft = "周末排班，只讨论，不执行"
    def connect():
        secret.fill(key.read_text())
        with page.expect_response(listing) as reply:
            page.get_by_role("button", name="连接主机").click()
        assert reply.value.status == 200
        token = reply.value.json()["ownerSession"]
        if not token or token in tokens:
            raise AssertionError("missing or reused owner session")
        tokens.append(token)
        expect(nav).to_be_visible()
        expect(page.locator(".gw-session")).to_contain_text("已连接")
    with host(folder) as url:
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url+"/")
                   else route.abort())
        page.goto(url)
        expect(page.get_by_label("本地草稿")).to_be_visible()
        assert key.stat().st_mode & 0o777 == 0o600
        page.get_by_label("本地草稿").fill(draft)
        page.get_by_label("带入新目标", exact=False).check()
        connect()
        expect(page.get_by_role("textbox").first).to_have_value(draft)
        private()
        page.route("**/api/goal-control", lambda r: r.fulfill(
            status=200, content_type="application/json", body='{"goals":['), times=1)
        page.get_by_role("button", name="刷新", exact=True).click()
        expect(page.locator(".gc-banner[role=alert]")).to_contain_text("连接中断")
        expect(page.locator(".gw-session")).to_contain_text("连接待核对")
        expect(page.get_by_role("textbox").first).to_have_value(draft)
        page.get_by_role("button", name="刷新", exact=True).click()
        expect(page.locator(".gw-session")).to_contain_text("已连接")
    # The first process has exited. A failed read must preserve the draft
    # without implying the user should repeat a possibly committed action.
    refresh = page.get_by_role("button", name="刷新", exact=True)
    refresh.focus()
    page.keyboard.press("Enter")
    alert = page.locator(".gc-banner[role=alert]")
    expect(alert).to_contain_text("连接中断")
    expect(page.get_by_role("textbox").first).to_have_value(draft)
    expect(refresh).to_be_enabled()
    expect(page.locator(".gw-session")).to_contain_text("连接待核对")
    for element in (alert, nav, page.locator("html")):
        if element.evaluate("el => el.scrollWidth > el.clientWidth + 1"):
            raise AssertionError("offline banner or navigation overflow")
    if output := os.getenv("GOAL_SCREEN_DIR"):
        Path(output).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(output)/f"offline-{width}.png"), full_page=True)
    page.get_by_label("关闭错误提示").click()
    expect(page.locator(".gw-session")).not_to_contain_text("已连接")
    private()
    with host(folder, urlsplit(url).port) as restarted:
        assert restarted == url
        with page.expect_response(listing) as reply:
            page.get_by_role("button", name="刷新", exact=True).click()
        assert reply.value.status == 412
        if reply.value.request.headers.get("x-owner-session") != tokens[0]:
            raise AssertionError("refresh did not use the previous session")
        expect(secret).to_be_visible()
        expect(secret).to_have_value("")
        expect(page.get_by_label("本地草稿")).to_have_value("")
        expect(nav).to_have_count(0)
        private()
        connect()
        private()
        assert not errors
        page.close()
    print(width, "restart 412, cleared, reconnected", flush=True)


if __name__ == "__main__":
    with sync_playwright() as engine:
        browser = engine.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"))
        try:
            for width in (390, 1440):
                check_reply(browser, width)
                print(f"{width} reply draft recovered and isolated", flush=True)
                with tempfile.TemporaryDirectory() as temp:
                    check(browser, Path(temp), width)
        finally:
            browser.close()

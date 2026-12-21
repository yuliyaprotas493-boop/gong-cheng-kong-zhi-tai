#!/usr/bin/env python3
"""Verify that chat search respects the selected work filter on mobile and desktop."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import shutil
import socket
import subprocess
import time

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
CHROMIUM = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("google-chrome")
if not CHROMIUM:
    raise RuntimeError("Install Chromium or set CHROMIUM_PATH to its executable")

NOW = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
FIXTURE = {
    "demo": True,
    "schema": "console-snapshot/v2",
    "generatedAt": NOW,
    "generatedAtMs": int(time.time() * 1000),
    "working": {"activeWorking": 1},
    "firstScreen": {
        "sessionsLive": {
            "generatedAt": NOW,
            "counts": {"sessions": 2, "running": 1, "waiting": 0},
            "sessions": [
                {
                    "sessionId": "fixture:chat-filter-running",
                    "displayName": "测试执行甲",
                    "seatName": "测试执行甲",
                    "agent": "fixture",
                    "fn": "工部",
                    "model": "fixture",
                    "title": "会话筛选回归夹具",
                    "state": "running",
                    "lastActivityAt": NOW,
                },
                {
                    "sessionId": "fixture:chat-filter-idle",
                    "displayName": "测试待办乙",
                    "seatName": "测试待办乙",
                    "agent": "fixture",
                    "fn": "工部",
                    "model": "fixture",
                    "title": "空闲会话回归夹具",
                    "state": "unverified",
                    "lastActivityAt": NOW,
                },
            ],
        }
    },
}


def run_case(browser, base_url, label, width, height, mobile):
    context = browser.new_context(
        viewport={"width": width, "height": height},
        is_mobile=mobile,
        has_touch=mobile,
    )
    context.route(
        "**/console-snapshot.json",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(FIXTURE, ensure_ascii=False),
        ),
    )
    page = context.new_page()
    try:
        page.goto(base_url, wait_until="domcontentloaded")
        if not mobile:
            page.set_viewport_size({"width": 390, "height": 844})
            nav = page.get_by_role("navigation", name="主导航", exact=True)
            expect(nav).to_be_visible(timeout=10_000)
            nav.get_by_role("button", name="总览", exact=True).click()
            page.set_viewport_size({"width": width, "height": height})
        tabs = page.get_by_role("group", name="工作筛选", exact=True)
        expect(tabs).to_be_visible(timeout=10_000)
        pending = tabs.get_by_role("button", name="待处理，0 件", exact=True)
        pending.tap() if mobile else pending.click()
        expect(pending).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_role("button", name="跟测试待办乙单聊", exact=True)).to_have_count(0)

        page.get_by_role("button", name="搜索工作会话", exact=True).click()
        search = page.get_by_role("searchbox", name="搜索会话或联系人", exact=True)
        search.fill("测试待办乙")
        expect(pending).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_role("button", name="跟测试待办乙单聊", exact=True)).to_have_count(0)
        expect(page.get_by_text("没有找到相关会话或联系人。", exact=True)).to_be_visible()

        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{label}: horizontal overflow"
        screenshot_dir = os.environ.get("CHAT_FILTER_SCREENSHOT_DIR")
        if screenshot_dir:
            target = Path(screenshot_dir)
            target.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(target / f"chat-filter-pending-{label.replace(' ', '-')}.png"))

        all_tab = tabs.get_by_role("button", name="全部，1 件", exact=True)
        all_tab.tap() if mobile else all_tab.click()
        expect(all_tab).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_role("button", name="跟测试待办乙单聊", exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{label}: horizontal overflow after switching to all"
        print(f"{label}: pending filter excludes idle search match, all filter restores it, no horizontal overflow PASS", flush=True)
    finally:
        context.close()


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen(
        [str(ROOT / "node_modules/.bin/vite"), "--host", "127.0.0.1", "--port", str(port), "--strictPort"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError("Vite exited before becoming ready; run npm install first")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("Vite did not start within 10 seconds")
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROMIUM, headless=True, args=["--no-sandbox"])
            try:
                base_url = f"http://127.0.0.1:{port}/"
                run_case(browser, base_url, "mobile-390x844", 390, 844, True)
                run_case(browser, base_url, "desktop-1280x900", 1280, 900, False)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

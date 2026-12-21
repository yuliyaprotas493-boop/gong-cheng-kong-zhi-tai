#!/usr/bin/env python3
"""Verify keyboard focus stays in the group picker on mobile and desktop."""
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
                    "sessionId": "fixture:group-picker-running",
                    "displayName": "测试执行甲",
                    "seatName": "测试执行甲",
                    "agent": "fixture",
                    "fn": "工部",
                    "model": "fixture",
                    "title": "拉群焦点回归夹具",
                    "state": "running",
                    "lastActivityAt": NOW,
                },
                {
                    "sessionId": "fixture:group-picker-idle",
                    "displayName": "测试待办乙",
                    "seatName": "测试待办乙",
                    "agent": "fixture",
                    "fn": "工部",
                    "model": "fixture",
                    "title": "联系人焦点回归夹具",
                    "state": "unverified",
                    "lastActivityAt": NOW,
                },
            ],
        }
    },
}


def assert_focus_inside(dialog, label):
    inside = dialog.evaluate("element => element.contains(document.activeElement)")
    assert inside, f"{label}: keyboard focus escaped the aria-modal dialog"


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

        trigger = page.get_by_role("button", name="拉群", exact=True)
        expect(trigger).to_be_visible(timeout=10_000)
        trigger.tap() if mobile else trigger.click()
        dialog = page.get_by_role("dialog", name="选择联系人", exact=True)
        expect(dialog).to_be_visible()
        expect(dialog).to_be_focused()

        # Start at the dialog container so opening on a phone does not summon
        # the soft keyboard; Tab and Shift+Tab must still wrap at both ends.
        page.keyboard.press("Shift+Tab")
        assert_focus_inside(dialog, f"{label} Shift+Tab from dialog start")
        page.keyboard.press("Tab")
        cancel = dialog.get_by_role("button", name="取消", exact=True)
        expect(cancel).to_be_focused()
        page.keyboard.press("Shift+Tab")
        assert_focus_inside(dialog, f"{label} Shift+Tab from first control")
        page.keyboard.press("Tab")
        expect(cancel).to_be_focused()
        page.keyboard.press("Tab")
        expect(dialog.get_by_role("searchbox", name="搜索待选成员", exact=True)).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{label}: horizontal overflow while open"

        page.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        expect(trigger).to_be_focused()

        trigger.tap() if mobile else trigger.click()
        expect(dialog).to_be_visible()
        expect(dialog).to_be_focused()
        dialog.get_by_role("button", name="取消", exact=True).tap() if mobile else dialog.get_by_role("button", name="取消", exact=True).click()
        expect(dialog).to_have_count(0)
        expect(trigger).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{label}: horizontal overflow after close"
        print(f"{label}: dialog focus, Tab/Shift+Tab containment, Escape/cancel focus return PASS", flush=True)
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

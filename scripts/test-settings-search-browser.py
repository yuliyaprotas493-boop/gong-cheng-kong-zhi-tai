#!/usr/bin/env python3
"""Verify Settings search feedback at mobile and desktop viewport sizes."""
import json
import shutil
import socket
import subprocess
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
CHROMIUM = shutil.which("chromium") or shutil.which("google-chrome")
if not CHROMIUM:
    raise RuntimeError("Install Chromium or set CHROMIUM_PATH to its executable")

FIXTURE = {
    "schema": "console-snapshot/v2",
    "firstScreen": {
        "sessionsLive": {
            "generatedAt": "2026-12-21T04:00:00Z",
            "counts": {"sessions": 1, "running": 1, "waiting": 0},
            "sessions": [
                {
                    "sessionId": "fixture:settings-search",
                    "displayName": "设置搜索回归助手",
                    "seatName": "设置搜索回归助手",
                    "agent": "fixture",
                    "fn": "测试",
                    "model": "fixture",
                    "title": "交互回归夹具",
                    "state": "running",
                }
            ],
        }
    },
}


def navigate_to_settings(page, base_url, mobile):
    page.goto(base_url, wait_until="domcontentloaded")
    if not mobile:
        # Settings is entered through the mobile menu; exercise its desktop
        # responsive layout after navigation without calling internal state.
        page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("button", name="打开菜单", exact=True).click()
    menu = page.get_by_role("dialog", name="菜单")
    menu.get_by_role("button", name="打开设置", exact=True).click()
    search = page.get_by_role("textbox", name="搜索设置", exact=True)
    expect(search).to_be_visible()
    if not mobile:
        page.set_viewport_size({"width": 1440, "height": 900})
        expect(search).to_be_visible()
    return search


def verify_search(page, search, label):
    no_results = page.get_by_text("设置里没有这个，换个词试试。", exact=True)
    account_card = page.locator(".wx3-settings .grp.grp-divide").first

    for query in ("账户", "我"):
        search.fill(query)
        expect(account_card).to_be_visible()
        expect(no_results).to_have_count(0)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{label}: horizontal overflow for {query!r}"

    search.fill("一个不存在的设置项")
    expect(no_results).to_be_visible()
    search.fill("")
    expect(no_results).to_have_count(0)
    expect(page.get_by_role("button", name="自定义控制台", exact=False)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{label}: horizontal overflow after clearing search"
    print(f"{label}: account searches show matching card without false empty state; unmatched query and clear work; no overflow PASS", flush=True)


def run_case(browser, base_url, label, mobile):
    context = browser.new_context(
        viewport={"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900},
        is_mobile=mobile,
        has_touch=mobile,
    )
    page = context.new_page()
    page.route(
        "**/console-snapshot.json",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(FIXTURE, ensure_ascii=False),
        ),
    )
    try:
        search = navigate_to_settings(page, base_url, mobile)
        verify_search(page, search, label)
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
                run_case(browser, base_url, "mobile 390x844", True)
                run_case(browser, base_url, "desktop 1440x900", False)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

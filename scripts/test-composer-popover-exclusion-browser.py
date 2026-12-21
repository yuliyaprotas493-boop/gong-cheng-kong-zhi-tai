#!/usr/bin/env python3
"""Verify the quick-actions and @-mention popovers never overlap."""
import json
import re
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

# A single isolated session supplies a real @-mention target without backend writes.
FIXTURE = {
    "schema": "console-snapshot/v2",
    "firstScreen": {
        "sessionsLive": {
            "generatedAt": "2026-12-21T02:37:00Z",
            "counts": {"sessions": 1, "running": 1, "waiting": 0},
            "sessions": [
                {
                    "sessionId": "fixture:popover-bot",
                    "displayName": "回归助手",
                    "seatName": "回归助手",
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


def open_chat(browser, base_url, mobile):
    context = browser.new_context(
        viewport={"width": 390, "height": 844} if mobile else {"width": 1280, "height": 900},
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
    page.goto(base_url, wait_until="domcontentloaded")
    if not mobile:
        page.get_by_role("button", name="打开大家的记录", exact=True).click()
    expect(page.locator(".wx-composer textarea")).to_be_visible()
    return context, page


def assert_mention_replaces_quick_menu(page, field):
    composer = page.locator(".wx-composer")
    popovers = composer.locator("xpath=..")
    toggle = composer.locator("button[aria-expanded]")
    quick_panel = popovers.locator("[data-collapse-panel]")
    suggestion = popovers.get_by_role("button", name=re.compile(r"^打开 .+ 的对话$"))

    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(quick_panel).to_be_visible()

    field.fill("@")
    expect(suggestion.first).to_be_visible()
    expect(quick_panel).to_have_count(0)
    expect(toggle).to_have_attribute("aria-expanded", "false")

    # The suggestion remains directly actionable after it replaces the menu.
    suggestion.first.click()
    expect(suggestion).to_have_count(0)


def run_case(browser, base_url, label, mobile):
    context, page = open_chat(browser, base_url, mobile)
    assert_mention_replaces_quick_menu(page, page.locator(".wx-composer textarea"))
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), f"{label}: horizontal overflow after send-mode mention"
    context.close()

    context, page = open_chat(browser, base_url, mobile)
    toggle = page.locator(".wx-composer button[aria-expanded]")
    toggle.click()
    page.get_by_role("button", name="找话", exact=True).click()
    search = page.get_by_role("searchbox", name="找这条对话里的话，或输入 @ 找人")
    expect(search).to_be_visible()
    assert_mention_replaces_quick_menu(page, search)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), f"{label}: horizontal overflow after search-mode mention"
    print(f"{label}: send and search @ mentions replace quick actions; target remains clickable; no overflow PASS", flush=True)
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
                run_case(browser, base_url, "desktop 1280x900", False)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

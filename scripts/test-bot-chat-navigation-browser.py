#!/usr/bin/env python3
"""Verify BotChat navigation semantics at mobile and desktop breakpoints.

Runs Vite against explicit demo-only JSON fixtures in isolated Chromium; it
never connects to a backend or modifies workspace data.
"""
import json
import os
import re
from pathlib import Path
import shutil
import socket
import subprocess
import time
from datetime import datetime, timezone

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
CHROMIUM = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("google-chrome")
if not CHROMIUM:
    raise RuntimeError("Install Chromium or set CHROMIUM_PATH to its executable")

now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
snapshot = {
    "demo": True, "schema": "console-snapshot/v2", "generatedAt": now,
    "generatedAtMs": int(time.time() * 1000), "working": {"activeWorking": 1},
    "firstScreen": {"sessionsLive": {"generatedAt": now, "counts": {"running": 1},
      "sessions": [{"sessionId": "demo-bot-1", "displayName": "工部一号（演示）", "fn": "前端",
                    "state": "running", "title": "演示会话", "lastActivityAt": now}]}},
}
tasks = {
    "demo": True, "schema": "console-tasks/v1", "state": "ok", "total": 1,
    "generatedAt": now, "tasks": [
      {"id": "demo-task", "title": "单聊入口回归示例", "status": "RUNNING",
       "owner": "工部一号（演示）", "dependsOn": [], "lastActivityAt": now},
    ],
}


def serve_demo(route):
    path = route.request.url.split("?", 1)[0]
    body = snapshot if path.endswith("/console-snapshot.json") else tasks if path.endswith("/tasks-live.json") else {"demo": True}
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))


def activate(locator, mobile):
    locator.tap() if mobile else locator.click()


def reach_bot_chat(page, mobile):
    activate(page.get_by_role("button", name="任务", exact=True), mobile) if mobile else None
    if mobile:
        activate(page.get_by_role("button", name="查看任务：单聊入口回归示例", exact=True), mobile)
        activate(page.get_by_role("button", name="打开完整页：单聊入口回归示例", exact=True), mobile)
    else:
        activate(page.get_by_role("button", name="打开任务 单聊入口回归示例", exact=True), mobile)
    expect(page.locator("main[data-view='task']")).to_be_visible(timeout=5000)
    activate(page.get_by_role("button", name=re.compile("^打开 .* 的对话$")), mobile)
    expect(page.locator("main[data-view='bot']")).to_be_visible(timeout=5000)


def run_mobile(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    context.route("**/*.json*", serve_demo)
    page = context.new_page()
    page.goto(base_url, wait_until="domcontentloaded")
    reach_bot_chat(page, True)
    nav = page.get_by_role("navigation", name="主导航", exact=True)
    expect(nav.get_by_role("button", name="总览", exact=True)).to_have_attribute("aria-current", "true")
    expect(nav.get_by_role("button", name="动态", exact=True)).not_to_have_attribute("aria-current", "true")
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("mobile 390x844: task owner opens BotChat; Overview selected, Dynamic not selected; no horizontal overflow PASS", flush=True)
    context.close()


def run_desktop(browser, base_url):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, is_mobile=False, has_touch=False)
    context.route("**/*.json*", serve_demo)
    page = context.new_page()
    page.goto(base_url, wait_until="domcontentloaded")
    reach_bot_chat(page, False)
    expect(page.get_by_role("navigation", name="主导航", exact=True)).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("desktop 1440x900: task owner opens BotChat; desktop layout visible and no horizontal overflow PASS", flush=True)
    context.close()


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen(
        [str(ROOT / "node_modules/.bin/vite"), "--host", "127.0.0.1", "--port", str(port), "--strictPort"],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError("Vite exited before becoming ready; run npm ci first")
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
                run_mobile(browser, f"http://127.0.0.1:{port}/")
                run_desktop(browser, f"http://127.0.0.1:{port}/")
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

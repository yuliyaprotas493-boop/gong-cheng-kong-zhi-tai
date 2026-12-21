#!/usr/bin/env python3
"""Run with Python Playwright and Chromium installed, after npm ci.

Starts Vite on an ephemeral loopback port and intercepts all JSON data with
clearly marked demo fixtures; no real backend or workspace data is modified.
"""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time
from datetime import datetime, timezone

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parent.parent
CHROMIUM = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("google-chrome")
if not CHROMIUM:
    raise RuntimeError("Install Chromium or set CHROMIUM_PATH to its executable")

now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
snapshot = {
    "demo": True, "schema": "console-snapshot/v2", "generatedAt": now,
    "generatedAtMs": int(time.time() * 1000), "working": {"activeWorking": 1},
    "firstScreen": {"sessionsLive": {"generatedAt": now, "counts": {"running": 1},
      "sessions": [{"sessionId": "demo-1", "displayName": "工部一号（演示）", "fn": "前端",
                    "state": "running", "title": "演示会话", "lastActivityAt": now}]}},
}
tasks = {
    "demo": True, "schema": "console-tasks/v1", "state": "ok", "total": 3,
    "generatedAt": now, "tasks": [
      {"id": "demo-a", "title": "回归示例任务A", "status": "RUNNING", "owner": "工部一号（演示）", "dependsOn": ["demo-b"], "lastActivityAt": now},
      {"id": "demo-b", "title": "回归示例任务B", "status": "RUNNING", "owner": "工部一号（演示）", "dependsOn": ["demo-c"], "lastActivityAt": now},
      {"id": "demo-c", "title": "回归示例任务C", "status": "RUNNING", "owner": "工部一号（演示）", "dependsOn": [], "lastActivityAt": now},
    ],
}


def serve_demo(route):
    path = route.request.url.split("?", 1)[0]
    body = snapshot if path.endswith("/console-snapshot.json") else tasks if path.endswith("/tasks-live.json") else {"demo": True}
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))


def activate(locator, mobile):
    locator.tap() if mobile else locator.click()


def heading(page, title):
    expect(page.locator(".moment h2").filter(has_text=title)).to_be_visible(timeout=5000)


def back_button(page, mobile):
    area = page.locator("header") if mobile else page.locator(".moment")
    return area.get_by_role("button", name="返回上一页", exact=True)


def run_case(browser, base_url, mobile):
    size = {"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900}
    context = browser.new_context(viewport=size, is_mobile=mobile, has_touch=mobile)
    context.route("**/*.json*", serve_demo)
    page = context.new_page()
    page.goto(base_url, wait_until="domcontentloaded")
    if mobile:
        activate(page.get_by_role("button", name="任务", exact=True), mobile)
        activate(page.get_by_role("button", name="查看任务：回归示例任务A", exact=True), mobile)
        activate(page.get_by_role("button", name="打开完整页：回归示例任务A", exact=True), mobile)
    else:
        activate(page.get_by_role("button", name="打开任务 回归示例任务A", exact=True), mobile)
    heading(page, "回归示例任务A")
    activate(page.get_by_role("button", name="回归示例任务B · 正在做", exact=True), mobile)
    heading(page, "回归示例任务B")
    activate(page.get_by_role("button", name="回归示例任务C · 正在做", exact=True), mobile)
    heading(page, "回归示例任务C")

    # Exercise two clicks before the asynchronous history traversal completes.
    back_button(page, mobile).evaluate("element => { element.click(); element.click(); }")
    heading(page, "回归示例任务B")
    page.wait_for_timeout(300)
    heading(page, "回归示例任务B")
    activate(back_button(page, mobile), mobile)
    heading(page, "回归示例任务A")
    page.go_forward(wait_until="commit")
    heading(page, "回归示例任务B")
    page.go_back(wait_until="commit")
    heading(page, "回归示例任务A")
    activate(back_button(page, mobile), mobile)
    task_name = "查看任务：回归示例任务A" if mobile else "打开任务 回归示例任务A"
    expect(page.get_by_role("button", name=task_name, exact=True)).to_be_visible(timeout=5000)
    print(f"{'mobile' if mobile else 'desktop'} {size}: full-page entry, A→B→C, fast double-back, browser forward/back, return to list PASS", flush=True)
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
                for mobile in (True, False):
                    run_case(browser, f"http://127.0.0.1:{port}/", mobile)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

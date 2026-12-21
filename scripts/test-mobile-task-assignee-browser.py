#!/usr/bin/env python3
"""Verify mobile task assignment can reach owners beyond the old 12-person cap.

Uses only in-memory fixture responses and the actual console UI; no backend or
workspace data is changed. Requires Python Playwright and Chromium after npm ci.
"""
import json
import os
import re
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
TASK_TITLE = "演示派活任务"
OWNER = "负责人01"
TARGET = "负责人15"

snapshot = {
    "demo": True,
    "schema": "console-snapshot/v2",
    "generatedAt": NOW,
    "generatedAtMs": int(time.time() * 1000),
    "working": {"activeWorking": 1},
    "firstScreen": {
        "sessionsLive": {
            "generatedAt": NOW,
            "counts": {"running": 15},
            "sessions": [
                {
                    "state": "running",
                    "sessionId": f"agent-{i:02}",
                    "displayName": f"负责人{i:02}",
                    "title": "岗位成员",
                    "fn": "岗位成员",
                    "lastActivityAt": NOW,
                }
                for i in range(1, 16)
            ],
        }
    },
}
tasks = {
    "demo": True,
    "schema": "console-tasks/v1",
    "state": "ok",
    "total": 1,
    "generatedAt": NOW,
    "tasks": [
        {
            "id": "assign-demo",
            "title": TASK_TITLE,
            "status": "READY",
            "owner": OWNER,
            "reviewer": "",
            "lastActivityAt": NOW,
            "dependsOn": [],
            "filesModified": [],
            "acceptance": "",
            "evidence": "",
            "statusNote": "",
        }
    ],
}


def serve_fixture(route):
    path = route.request.url.split("?", 1)[0]
    body = snapshot if path.endswith("/console-snapshot.json") else tasks if path.endswith("/tasks-live.json") else {"demo": True}
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))


def run_mobile(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    context.route("**/*.json*", serve_fixture)
    page = context.new_page()
    page.set_default_timeout(8000)
    page.goto(base_url, wait_until="domcontentloaded")
    page.get_by_role("button", name="任务", exact=True).click()
    expect(page.get_by_role("button", name=f"查看任务：{TASK_TITLE}", exact=True)).to_be_visible()

    page.get_by_role("button", name=f"查看任务：{TASK_TITLE}", exact=True).click()
    page.get_by_role("button", name=f"换人派：{TASK_TITLE}", exact=True).click()
    search = page.get_by_role("searchbox", name="搜索负责人", exact=True)
    expect(search).to_be_visible()

    # Existing owner stays unavailable; the fifteenth person is searchable and selectable.
    search.fill(OWNER)
    expect(page.get_by_role("status").filter(has_text="没有匹配的负责人")).to_be_visible()
    search.fill("岗位成员")
    target = page.locator('[role="group"][aria-label="匹配的负责人"] button[aria-label^="拟派给"]')
    expect(target).to_have_count(14)
    list_box = page.get_by_role("group", name="匹配的负责人", exact=True)
    scroll_metrics = list_box.evaluate("el => ({ overflowY: getComputedStyle(el).overflowY, clientHeight: el.clientHeight, scrollHeight: el.scrollHeight })")
    assert scroll_metrics["overflowY"] in ("auto", "scroll")
    assert scroll_metrics["scrollHeight"] > scroll_metrics["clientHeight"]

    search.fill(TARGET)
    expect(target).to_have_count(1)
    expect(target).to_be_visible()
    target_name = target.get_attribute("aria-label").removeprefix("拟派给").split("，", 1)[0]
    assert "岗位成员" in target.get_attribute("aria-label")
    search.fill(target_name)
    expect(target).to_have_count(1)
    search.fill(TARGET)
    assert target.get_attribute("aria-pressed") == "false"
    target.click()
    assert target.get_attribute("aria-pressed") == "true"
    page.get_by_role("button", name=f"确认派给{target_name}", exact=True).click()
    expect(page.get_by_role("button", name=f"派给谁：{TASK_TITLE}", exact=True)).to_have_count(0)
    expect(page.locator("textarea").last).to_have_value(re.compile(rf"把这件从.+改派给{re.escape(target_name)}"))
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("mobile 390x844: 15th owner searchable, current owner excluded, selection reaches confirmation, no horizontal overflow PASS", flush=True)
    context.close()


def run_desktop(browser, base_url):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, is_mobile=False, has_touch=False)
    context.route("**/*.json*", serve_fixture)
    page = context.new_page()
    page.set_default_timeout(8000)
    page.goto(base_url, wait_until="domcontentloaded")
    page.get_by_role("button", name="打开任务", exact=True).click()
    task_main = page.locator("main[data-view='tasks']")
    expect(task_main).to_be_visible()
    expect(task_main.get_by_text(TASK_TITLE, exact=True).first).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("desktop 1280x900: task board remains visible and has no horizontal overflow PASS", flush=True)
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

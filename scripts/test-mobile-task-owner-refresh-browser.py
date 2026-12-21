#!/usr/bin/env python3
"""Verify a stale mobile owner filter recovers when live tasks are reassigned.

Uses only in-memory fixture responses and the actual console UI; no backend or
workspace data is changed. Requires Python Playwright and Chromium after npm ci.
"""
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

OWNER_OLD = "前端甲"
OWNER_NEW = "后端乙"
OLD_TITLE = "原负责人任务"
NEW_TITLE = "改派后任务"
phase = {"value": "before"}


def snapshot():
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "demo": True,
        "schema": "console-snapshot/v2",
        "generatedAt": now,
        "generatedAtMs": int(time.time() * 1000),
        "working": {"activeWorking": 1},
        "firstScreen": {
            "sessionsLive": {
                "generatedAt": now,
                "counts": {"running": 1},
                "sessions": [],
            }
        },
    }


def tasks_live():
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    tasks = (
        [
            {"id": "task-old", "title": OLD_TITLE, "status": "RUNNING", "owner": OWNER_OLD,
             "dependsOn": [], "lastActivityAt": now},
            {"id": "task-other", "title": "另一负责人任务", "status": "RUNNING", "owner": OWNER_NEW,
             "dependsOn": [], "lastActivityAt": now},
        ]
        if phase["value"] == "before"
        else [{"id": "task-old", "title": NEW_TITLE, "status": "RUNNING", "owner": OWNER_NEW,
               "dependsOn": [], "lastActivityAt": now}]
    )
    return {
        "demo": True,
        "schema": "console-tasks/v1",
        "state": "ok",
        "total": len(tasks),
        "generatedAt": now,
        "tasks": tasks,
    }


def serve_fixture(route):
    path = route.request.url.split("?", 1)[0]
    if path.endswith("/console-snapshot.json"):
        body = snapshot()
    elif path.endswith("/tasks-live.json"):
        body = tasks_live()
    else:
        body = {"demo": True}
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))


def run_mobile(browser, base_url):
    phase["value"] = "before"
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    context.route("**/*.json*", serve_fixture)
    page = context.new_page()
    page.goto(base_url, wait_until="domcontentloaded")
    page.get_by_role("button", name="任务", exact=True).click()
    expect(page.get_by_text(OLD_TITLE, exact=True)).to_be_visible(timeout=8000)

    page.get_by_role("button", name=f"只看{OWNER_OLD}手上的任务，共 1 件", exact=True).click()
    expect(page.get_by_text(OLD_TITLE, exact=True)).to_be_visible()
    assert page.get_by_role("button", name=f"只看{OWNER_OLD}手上的任务，共 1 件", exact=True).get_attribute("aria-pressed") == "true"

    # Simulate the task owner changing at the data source, then use the normal
    # in-app refresh control. The selected owner now has no rows or filter chip.
    phase["value"] = "after"
    page.get_by_role("button", name="总览", exact=True).click()
    page.get_by_role("button", name="快捷功能：刷新、派活、找话、查预算、看制度", exact=True).click()
    with page.expect_response(lambda response: "/tasks-live.json" in response.url, timeout=8000):
        page.get_by_role("button", name="刷新", exact=True).click()
    page.get_by_role("button", name="任务", exact=True).click()
    expect(page.get_by_text(NEW_TITLE, exact=True)).to_be_visible(timeout=8000)
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("mobile 390x844: reassigned task becomes visible after refresh; stale owner filter clears; no horizontal overflow PASS", flush=True)
    context.close()


def run_desktop(browser, base_url):
    phase["value"] = "after"
    context = browser.new_context(viewport={"width": 1280, "height": 900}, is_mobile=False, has_touch=False)
    context.route("**/*.json*", serve_fixture)
    page = context.new_page()
    page.goto(base_url, wait_until="domcontentloaded")
    page.get_by_role("button", name="打开任务", exact=True).click()
    task_main = page.locator("main[data-view='tasks']")
    expect(task_main).to_be_visible()
    expect(task_main.get_by_text(NEW_TITLE, exact=True).first).to_be_visible(timeout=8000)
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("desktop 1280x900: reassigned task visible in desktop task list; no horizontal overflow PASS", flush=True)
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

#!/usr/bin/env python3
"""Verify task filter counts match owner/search results on mobile and desktop.

Uses isolated in-memory fixtures and the actual console UI; no backend or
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

NOW = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
OWNER_A = "负责人甲"
OWNER_B = "负责人乙"

snapshot = {
    "demo": True,
    "schema": "console-snapshot/v2",
    "generatedAt": NOW,
    "generatedAtMs": int(time.time() * 1000),
    "working": {"activeWorking": 1},
    "firstScreen": {"sessionsLive": {"generatedAt": NOW, "counts": {"running": 1}, "sessions": []}},
}
tasks = {
    "demo": True,
    "schema": "console-tasks/v1",
    "state": "ok",
    "total": 4,
    "generatedAt": NOW,
    "tasks": [
        {"id": "a-running", "title": "负责人甲正在处理", "status": "RUNNING", "owner": OWNER_A, "dependsOn": [], "lastActivityAt": NOW},
        {"id": "a-done", "title": "负责人甲已完成", "status": "DONE", "owner": OWNER_A, "dependsOn": [], "lastActivityAt": NOW},
        {"id": "b-done", "title": "负责人乙已完成", "status": "DONE", "owner": OWNER_B, "dependsOn": [], "lastActivityAt": NOW},
        {"id": "b-ready", "title": "负责人乙待派", "status": "READY", "owner": OWNER_B, "dependsOn": [], "lastActivityAt": NOW},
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
    expect(page.locator("main[data-view='tasks']")).to_be_visible()

    page.get_by_role("button", name=f"只看{OWNER_B}手上的任务，共 2 件", exact=True).click()
    expect(page.get_by_role("button", name="只看全部的任务，共 2 件", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="只看已完成的任务，共 1 件", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="只看还没开始的任务，共 1 件", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="只看进行中的任务，共 0 件", exact=True)).to_have_count(0)
    expect(page.get_by_text("负责人乙已完成", exact=True)).to_be_visible()
    expect(page.get_by_text("负责人乙待派", exact=True)).to_be_visible()
    expect(page.get_by_text("负责人甲正在处理", exact=True)).to_have_count(0)
    expect(page.get_by_text("负责人甲已完成", exact=True)).to_have_count(0)

    page.get_by_role("searchbox", name="找任务", exact=True).fill("已完成")
    expect(page.get_by_role("button", name="只看全部的任务，共 1 件", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="只看已完成的任务，共 1 件", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="只看还没开始的任务，共 0 件", exact=True)).to_have_count(0)
    expect(page.get_by_text("负责人乙已完成", exact=True)).to_be_visible()
    expect(page.get_by_text("负责人乙待派", exact=True)).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("mobile 390x844: status chips match owner+search intersection; zero-match states hide; no horizontal overflow PASS", flush=True)
    context.close()


def run_desktop(browser, base_url):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, is_mobile=False, has_touch=False)
    context.route("**/*.json*", serve_fixture)
    page = context.new_page()
    page.set_default_timeout(8000)
    page.goto(base_url, wait_until="domcontentloaded")
    page.get_by_role("button", name="打开任务", exact=True).click()
    expect(page.locator("main[data-view='tasks']")).to_be_visible()
    page.get_by_role("searchbox", name="找任务", exact=True).fill("负责人乙已完成")
    expect(page.get_by_role("button", name="已完成 1 个，展开", exact=True)).to_be_visible()
    task_list = page.locator("section[aria-label='任务列表']")
    page.get_by_role("button", name="已完成 1 个，展开", exact=True).click()
    expect(task_list.get_by_role("button", name="打开任务 负责人乙已完成", exact=True)).to_be_visible()
    expect(task_list.get_by_role("button", name="打开任务 负责人甲已完成", exact=True)).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("desktop 1280x900: search results and completed count remain aligned; no horizontal overflow PASS", flush=True)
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

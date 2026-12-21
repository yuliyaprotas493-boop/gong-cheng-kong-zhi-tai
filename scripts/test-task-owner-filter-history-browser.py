#!/usr/bin/env python3
"""Verify owner filtering remains available for completed task history.

Uses isolated in-memory fixtures only; no backend or workspace data is changed.
"""
import json
from datetime import datetime, timezone
from pathlib import Path
import os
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
OWNER_ACTIVE = "前端甲"
OWNER_DONE = "后端乙"
ACTIVE_TITLE = "前端甲仍在进行"
DONE_TITLE = "后端乙已完成"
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
    "total": 2,
    "generatedAt": NOW,
    "tasks": [
        {"id": "active-a", "title": ACTIVE_TITLE, "status": "RUNNING", "owner": OWNER_ACTIVE, "dependsOn": [], "lastActivityAt": NOW},
        {"id": "done-b", "title": DONE_TITLE, "status": "DONE", "owner": OWNER_DONE, "dependsOn": [], "lastActivityAt": NOW},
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
    page.goto(base_url, wait_until="domcontentloaded")
    page.get_by_role("button", name="任务", exact=True).click()
    expect(page.locator("main[data-view='tasks']")).to_be_visible()
    expect(page.get_by_text(ACTIVE_TITLE, exact=True)).to_be_visible()
    expect(page.get_by_text(DONE_TITLE, exact=True)).to_be_visible()

    # A completed-only owner must remain selectable in the owner filter rail.
    done_owner = page.get_by_role("button", name=f"只看{OWNER_DONE}手上的任务，共 1 件", exact=True)
    expect(done_owner).to_be_visible(timeout=5000)
    done_owner.click()
    page.get_by_role("button", name="只看已完成的任务，共 1 件", exact=True).click()
    expect(page.get_by_text(DONE_TITLE, exact=True)).to_be_visible()
    expect(page.get_by_text(ACTIVE_TITLE, exact=True)).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("mobile 390x844: completed-only owner is filterable; owner+completed filters show only the matching task; no horizontal overflow PASS", flush=True)
    context.close()


def run_desktop(browser, base_url):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, is_mobile=False, has_touch=False)
    context.route("**/*.json*", serve_fixture)
    page = context.new_page()
    page.goto(base_url, wait_until="domcontentloaded")
    page.get_by_role("button", name="打开任务", exact=True).click()
    expect(page.locator("main[data-view='tasks']")).to_be_visible()
    search = page.get_by_role("searchbox", name="找任务", exact=True)
    search.fill(OWNER_DONE)
    page.get_by_role("button", name="已完成 1 个，展开", exact=True).click()
    expect(page.get_by_role("button", name=f"打开任务 {DONE_TITLE}", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("desktop 1280x900: owner search can reveal completed history; no horizontal overflow PASS", flush=True)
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
                run_mobile(browser, f"http://127.0.0.1:{port}/")
                run_desktop(browser, f"http://127.0.0.1:{port}/")
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

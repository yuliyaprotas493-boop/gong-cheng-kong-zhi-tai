#!/usr/bin/env python3
"""Verify the sidebar's running-only filter includes the separately rendered chief.

Uses isolated console-snapshot fixtures and Chromium only; no workspace or backend writes.
"""
import json
import os
from datetime import datetime, timedelta, timezone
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

CHIEF = "总指挥"
WORKER = "前端甲"


def iso_minutes_ago(minutes):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def snapshot(chief_age_minutes, worker_age_minutes):
    now = datetime.now(timezone.utc)
    generated = now.isoformat().replace("+00:00", "Z")
    return {
        "demo": True,
        "schema": "console-snapshot/v2",
        "generatedAt": generated,
        "generatedAtMs": int(now.timestamp() * 1000),
        "working": {"activeWorking": 2},
        "firstScreen": {
            "sessionsLive": {
                "generatedAt": generated,
                "counts": {"running": 2},
                "sessions": [
                    {"sessionId": "fixture-chief", "displayName": CHIEF, "fn": "总控调度", "state": "running", "title": "测试负责人状态", "lastActivityAt": iso_minutes_ago(chief_age_minutes)},
                    {"sessionId": "fixture-worker", "displayName": WORKER, "fn": "前端", "state": "running", "title": "测试成员状态", "lastActivityAt": iso_minutes_ago(worker_age_minutes)},
                ],
            },
        },
    }


def serve_fixture(route, data):
    path = route.request.url.split("?", 1)[0]
    if path.endswith("/console-snapshot.json"):
        body = data
    elif path.endswith("/tasks-live.json"):
        body = {"demo": True}
    else:
        body = {"demo": True}
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))


def run_scenario(browser, base_url, *, width, mobile, chief_age, worker_age):
    context = browser.new_context(
        viewport={"width": width, "height": 844 if mobile else 900},
        is_mobile=mobile,
        has_touch=mobile,
    )
    page = context.new_page()
    fixture = snapshot(chief_age, worker_age)
    page.route("**/*.json", lambda route: serve_fixture(route, fixture))
    page.goto(base_url, wait_until="domcontentloaded")

    if mobile:
        # The current mobile shell intentionally keeps the roster off-canvas.
        # Expose only this panel in the narrow viewport to exercise its actual
        # rendered filter controls and wrapping without changing application code.
        page.add_style_tag(content='aside[aria-label="bot 列表"]{display:flex!important} main.wx-main{display:none!important}')

    sidebar = page.locator('aside[aria-label="bot 列表"]')
    chief = sidebar.locator("button").filter(has_text="· 管派活的")
    worker = sidebar.locator("button").filter(has_text="测试成员状态")
    filter_button = page.get_by_role("button", name="只看正在干活的", exact=True)
    expect(sidebar).to_be_visible(timeout=8000)
    expect(filter_button).to_be_visible(timeout=8000)

    # This fixture sets both sessions' last activity so their computed Bot.running
    # values are deterministic, independent of collector status claims.
    expect(chief).to_be_visible(timeout=8000)
    filter_button.tap() if mobile else filter_button.click()
    expect(filter_button).to_have_attribute("aria-pressed", "true")

    if chief_age < 10:
        expect(chief).to_be_visible()
        expect(worker).to_have_count(0)
        expect(sidebar.get_by_text("没有这样的人。", exact=True)).to_have_count(0)
        state = "running chief remains visible; stopped member hidden; no false empty state"
    else:
        expect(chief).to_have_count(0)
        expect(worker).to_have_count(0)
        expect(sidebar.get_by_text("没有这样的人。", exact=True)).to_be_visible()
        state = "stopped chief and member hidden; empty state matches the roster"

    overflow = page.evaluate("document.documentElement.scrollWidth - innerWidth")
    assert overflow == 0, f"horizontal overflow at {width}px: {overflow}px"
    label = "mobile 390x844" if mobile else "desktop 1280x900"
    print(f"{label}: {state}; no horizontal overflow PASS", flush=True)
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
                # Chief runs vs. both rows excluded by the filter, for phone and desktop.
                run_scenario(browser, f"http://127.0.0.1:{port}/", width=390, mobile=True, chief_age=5, worker_age=20)
                run_scenario(browser, f"http://127.0.0.1:{port}/", width=390, mobile=True, chief_age=20, worker_age=20)
                run_scenario(browser, f"http://127.0.0.1:{port}/", width=1280, mobile=False, chief_age=5, worker_age=20)
                run_scenario(browser, f"http://127.0.0.1:{port}/", width=1280, mobile=False, chief_age=20, worker_age=20)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

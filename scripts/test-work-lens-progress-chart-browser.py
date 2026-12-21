#!/usr/bin/env python3
"""Verify the mobile WorkLens status chart keeps exact proportions.

Uses isolated JSON fixtures only; no backend or workspace data is changed.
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
TASKS = {
    "demo": True,
    "schema": "console-tasks/v1",
    "state": "ok",
    "total": 8,
    "generatedAt": NOW,
    "tasks": [
        {
            "id": f"done-{i}",
            "title": f"已完成任务 {i}",
            "status": "DONE",
            "owner": "前端甲",
            "dependsOn": [],
            "lastActivityAt": NOW,
        }
        for i in range(8)
    ],
}
MIXED_TASKS = {
    **TASKS,
    "tasks": [
        dict(task, status=status)
        for task, status in zip(
            TASKS["tasks"],
            ["DONE", "DONE", "DONE", "DONE", "RUNNING", "RUNNING", "VERIFYING", "BLOCKED"],
        )
    ],
}
ACTIVE_TASKS = TASKS
SNAPSHOT = {
    "demo": True,
    "schema": "console-snapshot/v2",
    "generatedAt": NOW,
    "generatedAtMs": int(time.time() * 1000),
    "working": {"activeWorking": 0},
    "firstScreen": {
        "sessionsLive": {"generatedAt": NOW, "counts": {"running": 0}, "sessions": []}
    },
}


def serve_fixture(route):
    path = route.request.url.split("?", 1)[0]
    body = (
        SNAPSHOT
        if path.endswith("/console-snapshot.json")
        else ACTIVE_TASKS
        if path.endswith("/tasks-live.json")
        else {"demo": True}
    )
    route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps(body, ensure_ascii=False),
    )


def run_mobile(browser, base_url):
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    )
    context.route("**/*.json*", serve_fixture)
    page = context.new_page()
    page.set_default_timeout(10000)
    page.goto(base_url, wait_until="domcontentloaded")

    task_tab = page.locator('nav[aria-label="主导航"] button[aria-label="任务"]')
    expect(task_tab).to_be_visible(timeout=15000)
    task_tab.click()
    expect(page.locator("main[data-view='tasks']")).to_be_visible()
    page.get_by_role("button", name="进度", exact=True).click()

    chart = page.locator(".wl-stacked")
    expect(chart).to_be_visible(timeout=10000)
    expect(chart).to_have_attribute(
        "aria-label",
        "任务状态分布：已完成 8件，执行中 0件，待验收 0件，卡点 / 待决定 0件，其他状态 0件",
    )
    geometry = chart.evaluate(
        """el => {
          const box = el.getBoundingClientRect();
          return {
            width: box.width,
            segmentWidths: [...el.children].map(node => node.getBoundingClientRect().width),
            pageWidth: document.documentElement.scrollWidth,
            viewportWidth: innerWidth,
          };
        }"""
    )
    assert abs(geometry["segmentWidths"][0] - geometry["width"]) < 1, geometry
    assert all(width < 1 for width in geometry["segmentWidths"][1:]), geometry
    assert geometry["pageWidth"] == geometry["viewportWidth"], geometry

    completed = page.get_by_role("button", name="已完成 8件", exact=True)
    completed.click()
    expect(completed).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".wl-subhead b")).to_have_text("已完成")
    page.locator(".wl-subhead button").click()
    expect(page.locator(".wl-subhead b")).to_have_text("全部任务")
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0

    global ACTIVE_TASKS
    ACTIVE_TASKS = MIXED_TASKS
    page.reload(wait_until="domcontentloaded")
    task_tab = page.locator('nav[aria-label="主导航"] button[aria-label="任务"]')
    expect(task_tab).to_be_visible(timeout=15000)
    task_tab.click()
    page.get_by_role("button", name="进度", exact=True).click()
    expect(chart).to_have_attribute(
        "aria-label",
        "任务状态分布：已完成 4件，执行中 2件，待验收 1件，卡点 / 待决定 1件，其他状态 0件",
    )
    mixed_geometry = chart.evaluate(
        """el => {
          const box = el.getBoundingClientRect();
          return {
            width: box.width,
            segmentWidths: [...el.children].map(node => node.getBoundingClientRect().width),
            pageWidth: document.documentElement.scrollWidth,
            viewportWidth: innerWidth,
          };
        }"""
    )
    expected_widths = [
        mixed_geometry["width"] * 0.5,
        mixed_geometry["width"] * 0.25,
        mixed_geometry["width"] * 0.125,
        mixed_geometry["width"] * 0.125,
        0,
    ]
    assert all(
        abs(actual - expected) < 1
        for actual, expected in zip(mixed_geometry["segmentWidths"], expected_widths)
    ), mixed_geometry
    assert mixed_geometry["pageWidth"] == mixed_geometry["viewportWidth"], mixed_geometry
    ACTIVE_TASKS = TASKS
    print(
        "mobile 390x844: 8/8 completed fills 100%; mixed distribution renders 50/25/12.5/12.5/0%, legend filter works, no horizontal overflow PASS",
        flush=True,
    )
    context.close()


def run_desktop(browser, base_url):
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    context.route("**/*.json*", serve_fixture)
    page = context.new_page()
    page.set_default_timeout(10000)
    page.goto(base_url, wait_until="domcontentloaded")
    page.get_by_role("button", name="打开任务", exact=True).click()
    expect(page.locator("main[data-view='tasks']")).to_be_visible()

    desktop_progress = page.locator(
        'main[data-view="tasks"] [role="img"][aria-label="做完 8 件，一共 8 件"]'
    )
    expect(desktop_progress).to_be_visible()
    assert desktop_progress.locator("span").evaluate(
        "el => getComputedStyle(el).width === getComputedStyle(el.parentElement).width"
    )
    expect(page.locator(".wl-stacked")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print(
        "desktop 1280x900: desktop task summary remains 100% for 8/8 completed and has no horizontal overflow PASS",
        flush=True,
    )
    context.close()


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen(
        [
            str(ROOT / "node_modules/.bin/vite"),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--strictPort",
        ],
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
            browser = p.chromium.launch(
                executable_path=CHROMIUM, headless=True, args=["--no-sandbox"]
            )
            try:
                base_url = f"http://127.0.0.1:{port}/"
                run_mobile(browser, base_url)
                run_desktop(browser, base_url)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Verify composer drafts stay with the task-owner conversation they were written in.

Runs against isolated, clearly marked JSON fixtures; no backend or workspace writes.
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
BOT_A = "前端甲"
BOT_B = "后端乙"
BOT_CHIEF = "总指挥"
DRAFT_A = "请继续跟进前端验证，不要发给另一个负责人。"
DRAFT_B = "请核对后端日志，先不要提交。"

snapshot = {
    "demo": True,
    "schema": "console-snapshot/v2",
    "generatedAt": NOW,
    "generatedAtMs": int(time.time() * 1000),
    "working": {"activeWorking": 3},
    "firstScreen": {
        "sessionsLive": {
            "generatedAt": NOW,
            "counts": {"running": 3},
            "sessions": [
                {"sessionId": "demo-a", "displayName": BOT_A, "fn": "前端", "state": "running", "title": "前端回归", "lastActivityAt": NOW},
                {"sessionId": "demo-b", "displayName": BOT_B, "fn": "后端", "state": "running", "title": "后端回归", "lastActivityAt": NOW},
                {"sessionId": "demo-chief", "displayName": BOT_CHIEF, "fn": "总控调度", "state": "running", "title": "任务统筹", "lastActivityAt": NOW},
            ],
        },
    },
}
tasks = {
    "demo": True,
    "schema": "console-tasks/v1",
    "state": "ok",
    "total": 2,
    "generatedAt": NOW,
    "tasks": [
        {"id": "demo-task-a", "title": "回归示例任务A", "status": "RUNNING", "owner": BOT_A, "dependsOn": [], "lastActivityAt": NOW},
        {"id": "demo-task-b", "title": "回归示例任务B", "status": "RUNNING", "owner": BOT_B, "dependsOn": [], "lastActivityAt": NOW},
    ],
}


def serve_fixture(route):
    path = route.request.url.split("?", 1)[0]
    body = snapshot if path.endswith("/console-snapshot.json") else tasks if path.endswith("/tasks-live.json") else {"demo": True}
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))


def activate(locator, mobile):
    locator.tap() if mobile else locator.click()


def open_task(page, task_name, mobile):
    if mobile:
        activate(page.get_by_role("button", name=f"查看任务：{task_name}", exact=True), mobile)
        activate(page.get_by_role("button", name=f"打开完整页：{task_name}", exact=True), mobile)
    else:
        activate(page.get_by_role("button", name=f"打开任务 {task_name}", exact=True), mobile)
    expect(page.locator(".moment h2").filter(has_text=task_name)).to_be_visible(timeout=5000)


def open_owner(page, owner, mobile):
    activate(page.get_by_role("button", name=f"打开 {owner} 的对话", exact=True), mobile)
    expect(page.locator("header").get_by_text(owner, exact=True)).to_be_visible(timeout=5000)


def go_to_tasks(page, mobile):
    if mobile:
        activate(page.get_by_role("button", name="任务", exact=True), mobile)
    else:
        # Returning to the task list through the route history preserves the
        # same user path as the task-detail back control.
        page.go_back(wait_until="domcontentloaded")
        page.go_back(wait_until="domcontentloaded")
    expect(page.locator("header").get_by_text("任务", exact=True)).to_be_visible(timeout=5000)


def run_case(browser, base_url, mobile):
    size = {"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900}
    context = browser.new_context(viewport=size, is_mobile=mobile, has_touch=mobile)
    context.route("**/*.json*", serve_fixture)
    page = context.new_page()
    page.goto(base_url, wait_until="domcontentloaded")

    if mobile:
        activate(page.get_by_role("button", name="任务", exact=True), mobile)
    open_task(page, "回归示例任务A", mobile)
    open_owner(page, BOT_A, mobile)
    composer = page.locator(".wx-composer textarea")
    expect(composer).to_be_visible()
    composer.fill(DRAFT_A)

    go_to_tasks(page, mobile)
    open_task(page, "回归示例任务B", mobile)
    open_owner(page, BOT_B, mobile)
    expect(composer).to_have_value("", timeout=5000)

    composer.fill(DRAFT_B)
    go_to_tasks(page, mobile)
    open_task(page, "回归示例任务A", mobile)
    open_owner(page, BOT_A, mobile)
    expect(composer).to_have_value(DRAFT_A, timeout=5000)

    go_to_tasks(page, mobile)
    open_task(page, "回归示例任务B", mobile)
    open_owner(page, BOT_B, mobile)
    expect(composer).to_have_value(DRAFT_B, timeout=5000)

    go_to_tasks(page, mobile)
    open_task(page, "回归示例任务A", mobile)
    open_owner(page, BOT_A, mobile)
    expect(composer).to_have_value(DRAFT_A, timeout=5000)
    page.evaluate("""async () => {
      const { api } = await import('/src/api.ts');
      window.__rejectComposerSend = null;
      api.sendMessage = () => new Promise((_, reject) => { window.__rejectComposerSend = reject; });
    }""")
    activate(page.locator('.wx-composer button[type="submit"]'), mobile)
    expect(composer).to_have_value("")
    go_to_tasks(page, mobile)
    open_task(page, "回归示例任务B", mobile)
    open_owner(page, BOT_B, mobile)
    expect(composer).to_have_value(DRAFT_B, timeout=5000)
    page.evaluate("window.__rejectComposerSend(new Error('test transport failure'))")
    expect(page.get_by_text("test transport failure", exact=False)).to_be_visible(timeout=5000)
    expect(composer).to_have_value(DRAFT_B, timeout=5000)

    go_to_tasks(page, mobile)
    open_task(page, "回归示例任务A", mobile)
    open_owner(page, BOT_A, mobile)
    expect(composer).to_have_value(DRAFT_A, timeout=5000)

    go_to_tasks(page, mobile)
    open_task(page, "回归示例任务A", mobile)
    activate(page.get_by_role("button", name="问总指挥", exact=True), mobile)
    expect(composer).to_have_value('【任务「回归示例任务A」】', timeout=5000)
    expect(composer).to_have_attribute("placeholder", "发消息…")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), f"{size}: horizontal page overflow"
    box = composer.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= size["width"] + 1, f"{size}: composer overflow: {box}"
    print(f"{'mobile' if mobile else 'desktop'} {size}: A/B drafts isolated/restored, failed-send source restore and chief prefill; no horizontal overflow PASS", flush=True)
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
                run_case(browser, f"http://127.0.0.1:{port}/", True)
                run_case(browser, f"http://127.0.0.1:{port}/", False)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Verify task-tree visibility for cyclic dependencies, using demo-only data.

Starts an isolated Vite server; JSON requests are intercepted. Requires Python
Playwright and Chromium. Exercises both mobile and desktop task-tree entry points.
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
    raise RuntimeError("Install Chromium or set CHROMIUM_PATH")
now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
snapshot = {"demo": True, "schema": "console-snapshot/v2", "generatedAt": now,
            "generatedAtMs": int(time.time() * 1000), "working": {"activeWorking": 0},
            "firstScreen": {"sessionsLive": {"generatedAt": now, "counts": {"running": 0}, "sessions": []}}}
# Put downstream before its cycle to check arbitrary task order. The normal
# root means the old fallback `roots.length ? roots : tasks` drops the cycle.
task_rows = [
    ("downstream", "演示环下游", ["cycle-a"]),
    ("root", "演示正常根", []),
    ("normal-child", "演示正常子任务", ["root"]),
    ("multi-parent", "演示多前置任务", ["root", "root", "cycle-a"]),
    ("cycle-a", "演示循环甲", ["cycle-b", "root"]),
    ("cycle-b", "演示循环乙", ["cycle-a"]),
    ("cycle-c", "演示独立循环甲", ["cycle-d"]),
    ("cycle-d", "演示独立循环乙", ["cycle-c"]),
    ("self-cycle", "演示孤立自循环", ["self-cycle"]),
]
tasks = {"demo": True, "schema": "console-tasks/v1", "state": "ok", "total": len(task_rows), "generatedAt": now,
         "tasks": [{"id": i, "title": title, "status": "RUNNING", "owner": "测试负责人", "dependsOn": deps, "lastActivityAt": now} for i, title, deps in task_rows]}

def serve(route):
    path = route.request.url.split("?", 1)[0]
    body = snapshot if path.endswith("/console-snapshot.json") else tasks if path.endswith("/tasks-live.json") else {"demo": True}
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))

def run_case(browser, url, mobile):
    size = {"width": 390, "height": 844} if mobile else {"width": 1280, "height": 900}
    context = browser.new_context(viewport=size, is_mobile=mobile, has_touch=mobile)
    context.route("**/*.json*", serve)
    page = context.new_page()
    page.set_default_timeout(8000)
    page.goto(url, wait_until="domcontentloaded")
    if mobile:
        page.get_by_role("button", name="任务", exact=True).tap()
        page.locator("summary").filter(has_text="背景：处置区、主动待办、任务树").tap()
    else:
        page.get_by_role("button", name="打开任务", exact=True).click()
    tree = page.locator('section[aria-label="任务树"]')
    expect(tree).to_be_visible()
    tree.get_by_role("button", name="展开任务树全部层级").click()
    expect(tree.get_by_text("演示正常根", exact=True)).to_be_visible()
    for _, title, _ in task_rows:
        expect(tree.get_by_text(title, exact=True).first).to_be_visible(timeout=2500)
    warning = "存在循环依赖，请检查任务前置关系"
    assert tree.get_by_text(warning, exact=True).count() == 5, tree.inner_text()
    for title in ("演示循环甲", "演示循环乙", "演示独立循环甲", "演示独立循环乙", "演示孤立自循环"):
        expect(tree.get_by_role("button", name=re.compile(f"打开任务：{title}.*{warning}")).first).to_be_visible()
    for title in ("演示正常根", "演示正常子任务", "演示环下游", "演示多前置任务"):
        assert warning not in tree.get_by_role("button", name=re.compile(f"打开任务：{title}")).first.get_attribute("aria-label")
    # No node should count itself as its own descendant, even on a cycle.
    assert tree.get_by_text("等 2 件前置", exact=False).count() >= 2, tree.inner_text()
    assert not tree.get_by_text("下面 4 件", exact=True).count(), tree.inner_text()
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    # Both the normal tree and cycle entry remain operable after collapsing.
    tree.get_by_role("button", name="收起任务树全部层级").click()
    expect(tree.get_by_text("演示正常根", exact=True)).to_be_visible()
    for name in ("演示正常根", "演示循环甲", "演示独立循环甲"):
        toggle = tree.get_by_role("button", name=f"展开「{name}」下面挂的", exact=False)
        expect(toggle).to_be_visible()
        toggle.click()
    expect(tree.get_by_text("演示正常子任务", exact=True)).to_be_visible()
    expect(tree.get_by_text("演示循环乙", exact=True)).to_be_visible()
    expect(tree.get_by_text("演示独立循环乙", exact=True)).to_be_visible()
    expect(tree.get_by_text("演示多前置任务", exact=True)).to_have_count(2)
    tree.get_by_role("button", name=re.compile("打开任务：演示循环甲")).click()
    expect(page.locator("h1").filter(has_text="演示循环甲")).to_be_visible()
    print(f"{'mobile' if mobile else 'desktop'} {size}: roots, independent cycles, descendants, expand/collapse, warning and no horizontal overflow PASS", flush=True)
    context.close()

def run_boundary_cases(browser, url, mobile):
    size = {"width": 390, "height": 844} if mobile else {"width": 1280, "height": 900}
    original_tasks = tasks["tasks"]
    try:
        for empty in (False, True):
            tasks["tasks"] = [] if empty else [row for row in original_tasks if row["id"] in ("cycle-c", "cycle-d")]
            tasks["total"] = len(tasks["tasks"])
            tasks["state"] = "empty" if empty else "ok"
            context = browser.new_context(viewport=size, is_mobile=mobile, has_touch=mobile)
            context.route("**/*.json*", serve)
            page = context.new_page()
            page.set_default_timeout(8000)
            page.goto(url, wait_until="domcontentloaded")
            if mobile:
                page.get_by_role("button", name="任务", exact=True).tap()
                page.locator("summary").filter(has_text="背景：处置区、主动待办、任务树").tap()
            else:
                page.get_by_role("button", name="打开任务", exact=True).click()
            tree = page.locator('section[aria-label="任务树"]')
            expect(tree).to_be_visible()
            expand = tree.get_by_role("button", name="展开任务树全部层级")
            if empty:
                expect(expand).to_be_disabled()
                expect(tree.get_by_text("还没有任务，任务树是空的。", exact=True)).to_be_visible()
            else:
                expand.click()
                for title in ("演示独立循环甲", "演示独立循环乙"):
                    expect(tree.get_by_text(title, exact=True)).to_be_visible()
                assert tree.get_by_text("存在循环依赖，请检查任务前置关系", exact=True).count() == 2
            assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
            context.close()
        print(f"{'mobile' if mobile else 'desktop'}: rootless cycle and empty tree PASS", flush=True)
    finally:
        tasks["tasks"] = original_tasks
        tasks["total"] = len(original_tasks)
        tasks["state"] = "ok"

def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen([str(ROOT / "node_modules/.bin/vite"), "--host", "127.0.0.1", "--port", str(port), "--strictPort"], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError("Vite exited before becoming ready")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.2):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError("Vite did not start")
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROMIUM, headless=True, args=["--no-sandbox"])
            try:
                for mobile in (True, False):
                    run_case(browser, f"http://127.0.0.1:{port}/", mobile)
                    run_boundary_cases(browser, f"http://127.0.0.1:{port}/", mobile)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)

if __name__ == "__main__":
    main()

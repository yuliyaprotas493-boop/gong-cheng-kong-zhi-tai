#!/usr/bin/env python3
"""Exercise the full-screen mobile navigation menu in isolated Chromium.

Starts Vite on loopback with the repository's open-box state; no backend or
workspace data is modified.
"""
import os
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


def run_mobile(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    page = context.new_page()
    page.goto(base_url, wait_until="domcontentloaded")
    trigger = page.get_by_role("button", name="打开菜单", exact=True)
    expect(trigger).to_be_visible()

    trigger.tap()
    dialog = page.get_by_role("dialog", name="菜单", exact=True)
    expect(dialog).to_be_visible()
    assert dialog.get_attribute("aria-modal") == "true"
    first = dialog.get_by_role("button", name="总览", exact=True)
    last = dialog.get_by_role("button", name="关闭菜单", exact=True)
    expect(first).to_be_focused()

    # Reverse from the first item wraps to the last; forward wraps back.
    page.keyboard.press("Shift+Tab")
    expect(last).to_be_focused()
    page.keyboard.press("Tab")
    expect(first).to_be_focused()
    page.keyboard.press("Tab")
    expect(dialog.get_by_role("button", name="站点", exact=True)).to_be_focused()

    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(trigger).to_be_focused()

    # Selecting a destination still closes the menu and opens that page.
    trigger.tap()
    expect(first).to_be_focused()
    dialog.get_by_role("button", name="任务", exact=True).tap()
    expect(dialog).to_have_count(0)
    expect(page.locator("main[data-view='tasks']")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("mobile 390x844: modal semantics, initial focus, Tab/Shift+Tab wrap, Escape restore, destination navigation, no horizontal overflow PASS", flush=True)
    context.close()


def run_desktop(browser, base_url):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, is_mobile=False, has_touch=False)
    page = context.new_page()
    page.goto(base_url, wait_until="networkidle")
    trigger = page.locator('button[aria-label="打开菜单"]')
    create_action = page.locator('button[aria-label="新建：跟总指挥派活"]')
    expect(trigger).to_have_count(1)
    expect(trigger).to_be_hidden()
    expect(create_action).to_have_count(1)
    expect(create_action).to_be_hidden()
    assert page.locator("[role='dialog'][aria-label='菜单']").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print("desktop 1280x900: mobile menu and create action hidden, no horizontal overflow PASS", flush=True)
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

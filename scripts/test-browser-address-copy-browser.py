#!/usr/bin/env python3
"""Exercise BrowserPanel clipboard fallback on phone and desktop."""
import json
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
FIXTURE = {
    "schema": "console-snapshot/v2",
    "firstScreen": {
        "sessionsLive": {
            "generatedAt": "2026-12-21T04:00:00Z",
            "counts": {"sessions": 0, "running": 0, "waiting": 0},
            "sessions": [],
        }
    },
}
ADDRESS = "https://example.test/中文路径"


def open_browser_panel(page, base_url, mobile):
    page.goto(base_url, wait_until="domcontentloaded")
    if mobile:
        page.get_by_role("button", name="打开菜单", exact=True).tap()
        menu = page.get_by_role("dialog", name="菜单", exact=True)
        expect(menu).to_be_visible()
        menu.get_by_role("button", name="更多", exact=True).tap()
        page.get_by_role("button", name="打开接入与文件", exact=True).tap()
        page.get_by_role("button", name="打开浏览器", exact=True).tap()
    else:
        browser_link = page.get_by_role("button", name="查看浏览器", exact=True)
        browser_link.scroll_into_view_if_needed()
        browser_link.click()
    expect(page.locator('main[data-panel="browser"]')).to_be_visible()
    address = page.get_by_role("textbox", name="浏览器地址栏", exact=True)
    expect(address).to_be_visible()
    return address


def clipboard_value(page, value):
    page.evaluate(
        """value => Object.defineProperty(navigator, "clipboard", {
          configurable: true,
          value: value === null ? undefined : value,
        })""",
        value,
    )


def verify_copy_paths(page, address, label):
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    address.fill(ADDRESS)
    page.get_by_role("button", name="打开这个网址", exact=True).click()
    frame = page.locator('iframe[title^="浏览器只看："]')
    expect(frame).to_have_count(1)
    expect(frame).to_have_attribute("src", ADDRESS)
    copy = page.get_by_role("button", name="复制当前地址", exact=True)
    expect(copy).to_be_visible()

    page.evaluate(
        """() => Object.defineProperty(navigator, "clipboard", {
          configurable: true,
          value: { writeText: text => { window.__copiedAddress = text; return Promise.resolve(); } },
        })"""
    )
    copy.click()
    expect(page.locator(".bw-notice")).to_have_text("地址复制好了。")
    assert page.evaluate("window.__copiedAddress") == ADDRESS

    address.fill(ADDRESS)
    page.get_by_role("button", name="打开这个网址", exact=True).click()
    expect(page.locator(".bw-notice")).to_have_count(0)
    clipboard_value(page, None)
    copy.click()
    expect(page.locator(".bw-notice")).to_have_text("复制没成，长按地址栏手动复制。")

    address.fill(ADDRESS)
    page.get_by_role("button", name="打开这个网址", exact=True).click()
    expect(page.locator(".bw-notice")).to_have_count(0)
    page.evaluate(
        """() => Object.defineProperty(navigator, "clipboard", {
          configurable: true,
          value: { writeText: () => Promise.reject(new Error("permission denied")) },
        })"""
    )
    copy.click()
    expect(page.locator(".bw-notice")).to_have_text("复制没成，长按地址栏手动复制。")
    assert not page_errors, f"{label}: uncaught browser errors: {page_errors}"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{label}: horizontal overflow"
    address_box = address.bounding_box()
    copy_box = copy.bounding_box()
    assert address_box and address_box["width"] >= 180, f"{label}: address field too narrow: {address_box}"
    assert copy_box and copy_box["height"] >= 44, f"{label}: copy button too small: {copy_box}"
    print(f"{label}: clipboard success, missing API and rejected API paths; no overflow or uncaught error PASS", flush=True)


def run_case(browser, base_url, label, mobile):
    context = browser.new_context(
        viewport={"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900},
        is_mobile=mobile,
        has_touch=mobile,
    )
    page = context.new_page()
    page.route(
        "**/console-snapshot.json",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(FIXTURE, ensure_ascii=False),
        ),
    )
    page.route(
        "https://example.test/**",
        lambda route: route.fulfill(status=200, content_type="text/html", body="<title>fixture</title>"),
    )
    try:
        address = open_browser_panel(page, base_url, mobile)
        verify_copy_paths(page, address, label)
    finally:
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
                base_url = f"http://127.0.0.1:{port}/"
                run_case(browser, base_url, "mobile 390x844", True)
                run_case(browser, base_url, "desktop 1440x900", False)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

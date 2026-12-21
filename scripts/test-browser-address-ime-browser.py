#!/usr/bin/env python3
"""Exercise browser address-bar IME Enter handling on phone and desktop."""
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


def keydown(address, *, is_composing, key_code):
    address.dispatch_event("keydown", {
        "key": "Enter",
        "code": "Enter",
        "keyCode": key_code,
        "which": key_code,
        "isComposing": is_composing,
        "bubbles": True,
        "cancelable": True,
    })


def verify_ime_behavior(page, address, label):
    page.on("console", lambda message: None)
    address.fill(ADDRESS)
    address.dispatch_event("compositionstart", {"bubbles": True})
    keydown(address, is_composing=True, key_code=13)
    expect(page.locator('iframe[title^="浏览器只看："]')).to_have_count(0)

    # Some IMEs expose their final confirmation key as keyCode 229 even when
    # isComposing is already false; it must not trigger navigation either.
    keydown(address, is_composing=False, key_code=229)
    expect(page.locator('iframe[title^="浏览器只看："]')).to_have_count(0)

    # A normal Enter after composition is complete must continue to open the URL.
    keydown(address, is_composing=False, key_code=13)
    frame = page.locator('iframe[title^="浏览器只看："]')
    expect(frame).to_have_count(1)
    expect(frame).to_have_attribute("src", ADDRESS)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{label}: horizontal overflow"
    box = address.bounding_box()
    assert box and box["width"] >= 180, f"{label}: address input is too narrow: {box}"
    print(f"{label}: IME Enter/keyCode 229 do not navigate; ordinary Enter opens URL; no overflow PASS", flush=True)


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
        verify_ime_behavior(page, address, label)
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

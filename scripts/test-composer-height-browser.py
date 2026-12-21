#!/usr/bin/env python3
"""Test the real main composer with isolated in-browser fixtures, no backend writes."""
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

LONG = "第一行测试\n第二行测试\n第三行测试\n第四行测试"
VERY_LONG = "\n".join(f"第 {n} 行" for n in range(20))
WRAP_TEXT = "宽度变化要重新计算文本换行高度。" * 8


def metrics(textarea):
    return textarea.evaluate("el => ({height: el.getBoundingClientRect().height, scroll: el.scrollHeight, value: el.value})")


def open_quick(page):
    page.get_by_role("button", name="快捷功能：刷新、派活、找话、查预算、看制度", exact=True).click()


def run_case(browser, base_url, label, mobile):
    context = browser.new_context(viewport={"width": 390, "height": 844} if mobile else {"width": 1280, "height": 900}, is_mobile=mobile, has_touch=mobile)
    page = context.new_page()
    page.goto(base_url, wait_until="domcontentloaded")
    if not mobile:
        page.get_by_role("button", name="打开大家的记录", exact=True).click()
    textarea = page.locator(".wx-composer textarea")
    expect(textarea).to_be_visible()

    # The textarea unmounts in search mode but the user's draft persists.
    textarea.fill(LONG)
    before = metrics(textarea)
    assert before["height"] >= 100, before
    open_quick(page)
    page.get_by_role("button", name="找话", exact=True).click()
    page.get_by_role("button", name="回到说话", exact=True).click()
    expect(textarea).to_have_value(LONG)
    after = metrics(textarea)
    assert after["height"] >= before["height"] - 1, f"{label}: search round trip collapsed draft: {before} -> {after}"

    # Programmatic quick-action replacement must shrink an existing tall draft.
    open_quick(page)
    page.get_by_role("button", name="派活", exact=True).click()
    expect(textarea).to_have_value("派个活：")
    short = metrics(textarea)
    assert short["height"] < before["height"] - 20, f"{label}: short quick action retained tall height: {short}"

    # Long content remains capped and scrollable, empty content shrinks again.
    textarea.fill(VERY_LONG)
    capped = metrics(textarea)
    assert capped["height"] <= 133 and capped["scroll"] > capped["height"], capped
    textarea.fill("")
    empty = metrics(textarea)
    assert empty["height"] < capped["height"] - 20, empty

    # Simulate a rejected transport in this browser tab, without backend writes.
    # The real mutation clears the composer and later restores the failed text.
    page.evaluate("""async () => {
      const { api } = await import('/src/api.ts');
      api.sendMessage = () => new Promise((_, reject) => setTimeout(() => reject(new Error('test transport failure')), 250));
    }""")
    textarea.fill(LONG)
    page.locator('.wx-composer button[type="submit"]').click()
    expect(textarea).to_have_value("")
    expect(textarea).to_have_value(LONG, timeout=5000)
    restored = metrics(textarea)
    assert restored["height"] >= before["height"] - 1, f"{label}: restored draft collapsed: {restored}"

    if not mobile:
        # Resizing the desktop content area changes soft wraps without changing the draft.
        textarea.fill(WRAP_TEXT)
        wide = metrics(textarea)
        page.set_viewport_size({"width": 900, "height": 900})
        expect(textarea).to_be_visible()
        narrow = metrics(textarea)
        assert narrow["height"] > wide["height"] + 10, f"{label}: narrower viewport did not remeasure wraps: {wide} -> {narrow}"
        page.set_viewport_size({"width": 1280, "height": 900})
        restored_width = metrics(textarea)
        assert restored_width["height"] < narrow["height"] - 10, f"{label}: wider viewport did not shrink wraps: {narrow} -> {restored_width}"
        assert restored_width["height"] <= 133, restored_width

    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    suffix = ", viewport reflow" if not mobile else ""
    print(f"{label}: search remount, quick replacement, cap, empty reset, failed-send restore{suffix} PASS", flush=True)
    context.close()


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen([str(ROOT / "node_modules/.bin/vite"), "--host", "127.0.0.1", "--port", str(port), "--strictPort"], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
                run_case(browser, f"http://127.0.0.1:{port}/", "mobile 390x844", True)
                run_case(browser, f"http://127.0.0.1:{port}/", "desktop 1280x900", False)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Exercise focus containment for the nested overview modal on phone/desktop."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
CHROMIUM = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("google-chrome")
TABBABLE = 'a[href],area[href],button,input,select,textarea,iframe,object,embed,summary,[contenteditable="true"],[tabindex]'

if not CHROMIUM:
    raise RuntimeError("Install Chromium or set CHROMIUM_PATH to its executable")


def visible_tab_stops(dialog):
    return dialog.evaluate(
        """(root, selector) => Array.from(root.querySelectorAll(selector)).filter((el) =>
          el.tabIndex >= 0 && !el.matches(':disabled') &&
          !el.closest('[inert],[aria-hidden="true"]') && el.getClientRects().length > 0 &&
          getComputedStyle(el).visibility !== 'hidden').length""",
        TABBABLE,
    )


def assert_focus_inside(page, label):
    inside = page.evaluate(
        """(label) => !!document.activeElement.closest(
          `[data-home-subpage][aria-label="${CSS.escape(label)}"]`)""",
        label,
    )
    assert inside, f"keyboard focus escaped the {label} dialog"


def open_nested_capability(page, base_url):
    page.goto(base_url, wait_until="networkidle")
    page.get_by_role("button", name="全部能力", exact=True).tap()
    root = page.get_by_role("dialog", name="全部能力", exact=True)
    expect(root).to_be_visible()
    root.locator('button[aria-label="六条线路：每条线的任务、分支和工作间"]').tap()
    dialog = page.get_by_role("dialog", name="六条线路", exact=True)
    expect(dialog).to_be_visible()
    return root, dialog


def run_phone_and_responsive_desktop(browser, base_url):
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    )
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    root, dialog = open_nested_capability(page, base_url)
    back = dialog.get_by_role("button", name="返回六条线路的上一级", exact=True)
    expect(back).to_be_focused()
    count = visible_tab_stops(dialog)
    assert count >= 2, f"expected several visible controls in 六条线路, found {count}"
    dialog.evaluate(
        """root => {
          const addProbe = (id, configure) => {
            const button = document.createElement('button');
            button.id = id;
            button.textContent = id;
            button.style.cssText = 'position:fixed;left:-10000px;top:0';
            configure(button);
            return button;
          };
          const disabled = addProbe('focus-probe-disabled', button => { button.disabled = true; });
          const hidden = addProbe('focus-probe-hidden', button => { button.style.display = 'none'; });
          const ariaHidden = document.createElement('div');
          ariaHidden.setAttribute('aria-hidden', 'true');
          ariaHidden.append(addProbe('focus-probe-aria-hidden', () => {}));
          const ariaDisabled = addProbe('focus-probe-aria-disabled', button => {
            button.setAttribute('aria-disabled', 'true');
          });
          const positive = addProbe('focus-probe-positive', button => { button.tabIndex = 1; });
          const positiveNext = addProbe('focus-probe-positive-next', button => { button.tabIndex = 1; });
          root.append(disabled, hidden, ariaHidden, ariaDisabled, positive, positiveNext);
        }"""
    )
    assert visible_tab_stops(dialog) == count + 3, (
        "disabled/hidden probes must be skipped; aria-disabled and positive tabindex probes stay focusable"
    )
    count += 3

    # Complete a forward cycle from the initially focused control; focus stays in the
    # topmost nested modal, not fall through to its covered parent/home page.
    visited_ids = []
    for _ in range(count):
        page.keyboard.press("Tab")
        assert_focus_inside(page, "六条线路")
        active_id = page.evaluate("document.activeElement.id")
        visited_ids.append(active_id)
        assert active_id not in {
            "focus-probe-disabled",
            "focus-probe-hidden",
            "focus-probe-aria-hidden",
        }, f"focus landed on excluded probe {active_id}"
    assert "focus-probe-aria-disabled" in visited_ids, "aria-disabled should remain keyboard-focusable"
    assert visited_ids[-3:-1] == ["focus-probe-positive", "focus-probe-positive-next"], (
        "positive tabindex should precede normal stops and preserve DOM order on ties"
    )
    expect(back).to_be_focused()

    # Positive tabindex is first in browser order; reverse wraps to the last.
    first = dialog.locator("#focus-probe-positive")
    first.focus()
    page.keyboard.press("Shift+Tab")
    last = dialog.locator("#focus-probe-aria-disabled")
    expect(last).to_be_focused()
    assert_focus_inside(page, "六条线路")
    page.keyboard.press("Tab")
    expect(first).to_be_focused()

    # The same open route remains contained after crossing the desktop CSS
    # breakpoint; no horizontal overflow or page errors are introduced.
    page.set_viewport_size({"width": 1280, "height": 900})
    assert page.evaluate("innerWidth") == 1280
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    page.keyboard.press("Shift+Tab")
    expect(last).to_be_focused()
    page.keyboard.press("Tab")
    expect(first).to_be_focused()

    # Existing Escape/return-focus behavior remains intact at the desktop width.
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(root).to_be_visible()
    assert_focus_inside(page, "全部能力")
    page.keyboard.press("Escape")
    expect(root).to_have_count(0)
    expect(page.locator('main[data-view="chat"]')).to_be_visible()
    expect(page.get_by_role("button", name="全部能力", exact=True)).to_be_focused()
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    assert not errors, f"browser page errors: {errors}"
    print(
        "phone 390x844: nested dialog Tab/Shift+Tab containment and wrap PASS; "
        "resized 1280x900: containment, Escape, focus restoration, no overflow PASS",
        flush=True,
    )
    context.close()


def run_desktop_baseline(browser, base_url):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, is_mobile=False, has_touch=False)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base_url, wait_until="networkidle")
    expect(page.locator('main[data-view="tasks"]')).to_be_visible()
    assert page.locator('[data-home-subpage][role="dialog"]').count() == 0
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    assert not errors, f"browser page errors: {errors}"
    print("desktop 1280x900: existing task view stays visible with no modal/overflow/errors PASS", flush=True)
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
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=CHROMIUM, headless=True, args=["--no-sandbox"]
            )
            try:
                base_url = f"http://127.0.0.1:{port}/"
                run_phone_and_responsive_desktop(browser, base_url)
                run_desktop_baseline(browser, base_url)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

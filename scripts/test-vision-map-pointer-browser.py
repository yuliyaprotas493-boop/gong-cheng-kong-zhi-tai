#!/usr/bin/env python3
"""Exercise vision-map pointer/click behavior on mobile and desktop Chromium."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
CHROMIUM = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("google-chrome")
NODE_MODULES_VITE = ROOT / "node_modules/.bin/vite"
NODE_LABEL = "看节点详情：表达智能（含当前阶段和下一目标）"

if not CHROMIUM:
    raise RuntimeError("Install Chromium or set CHROMIUM_PATH to its executable")


def open_vision(page, base_url, mobile):
    page.goto(base_url, wait_until="domcontentloaded")
    if mobile:
        page.get_by_role("button").filter(has_text="全部能力").last.tap()
        dialog = page.get_by_role("dialog", name="全部能力", exact=True)
        dialog.get_by_role("button").filter(has_text="所有人愿景 · 思维导图").last.tap()
    else:
        page.get_by_role("button", name="查看愿景导图", exact=True).click()
    expect(page.locator(".vision-stage")).to_be_visible(timeout=5000)


def nudge_pointer(page, target, mobile, dx):
    target.scroll_into_view_if_needed()
    box = target.bounding_box()
    assert box is not None, "vision node must have a browser box"
    x = box["x"] + box["width"] / 2
    y = box["y"] + box["height"] / 2
    if mobile:
        cdp = page.context.new_cdp_session(page)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x + dx, "y": y}]})
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        cdp.detach()
    else:
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + dx, y, steps=1)
        page.mouse.up()


def pinch_pointer(page, target):
    target.scroll_into_view_if_needed()
    box = target.bounding_box()
    assert box is not None, "vision node must have a browser box"
    x = box["x"] + box["width"] / 2
    y = box["y"] + box["height"] / 2
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [
        {"id": 1, "x": x - 12, "y": y}, {"id": 2, "x": x + 12, "y": y},
    ]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [
        {"id": 1, "x": x - 24, "y": y}, {"id": 2, "x": x + 24, "y": y},
    ]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    cdp.detach()


def new_page(browser, mobile):
    viewport = {"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900}
    return browser.new_page(viewport=viewport, is_mobile=mobile, has_touch=mobile)


def run_case(browser, base_url, mobile):
    # At scale 1 a tiny pointer jitter cannot move the diagram. It must not
    # suppress the synthesized click on either a touch screen or a mouse.
    page = new_page(browser, mobile)
    open_vision(page, base_url, mobile)
    node = page.get_by_role("button", name=NODE_LABEL, exact=True)
    expect(node).to_have_attribute("aria-pressed", "false")
    nudge_pointer(page, node, mobile, 4)
    expect(node).to_have_attribute("aria-pressed", "true", timeout=1500)
    expect(page.locator(".vp-vision-detail h3")).to_have_text("表达智能")
    page.close()

    # At enlarged scale, a real single-pointer drag still pans the map and
    # suppresses the node click; the detail selection must remain unchanged.
    page = new_page(browser, mobile)
    open_vision(page, base_url, mobile)
    node = page.get_by_role("button", name=NODE_LABEL, exact=True)
    zoom = page.get_by_role("button", name="导图放大", exact=True)
    zoom.tap() if mobile else zoom.click()
    before = page.locator(".vision-stage").evaluate("el => el.firstElementChild.style.transform")
    assert "scale(1.25)" in before, f"expected zoomed map, got {before!r}"
    nudge_pointer(page, node, mobile, 14)
    after = page.locator(".vision-stage").evaluate("el => el.firstElementChild.style.transform")
    assert after != before, f"zoomed drag should pan the map: {before!r}"
    assert node.get_attribute("aria-pressed") == "false", "a real pan must not select the dragged node"
    page.close()

    if mobile:
        # Two fingers still zoom from scale 1 and never activate the node.
        page = new_page(browser, mobile=True)
        open_vision(page, base_url, mobile=True)
        node = page.get_by_role("button", name=NODE_LABEL, exact=True)
        pinch_pointer(page, node)
        transform = page.locator(".vision-stage").evaluate("el => el.firstElementChild.style.transform")
        scale = float(transform.rsplit("scale(", 1)[1].rstrip(")"))
        assert scale > 1, f"pinch should zoom the map, got {transform!r}"
        assert node.get_attribute("aria-pressed") == "false", "pinching must not select the node"
        page.close()

    mode = "mobile 390x844 touch" if mobile else "desktop 1440x900 mouse"
    pinch = "; pinch still zooms" if mobile else ""
    print(f"{mode}: 4px no-pan movement still selects; zoomed drag pans without selecting{pinch} PASS", flush=True)


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen(
        [NODE_MODULES_VITE, "--host", "127.0.0.1", "--port", str(port), "--strictPort"],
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
                run_case(browser, base_url, mobile=True)
                run_case(browser, base_url, mobile=False)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

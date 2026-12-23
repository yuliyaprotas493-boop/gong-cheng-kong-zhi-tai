"""Measure actual JS requests in fresh Chromium contexts using only local production assets."""
import argparse
import gzip
import json
import os
from pathlib import Path
import re
import shutil
from playwright.sync_api import sync_playwright

BASE = "http://console.test/preview/"


def check(browser, root, mobile, baseline, fail=False):
    width = 390 if mobile else 1280
    ctx = browser.new_context(viewport={"width": width, "height": 844}, is_mobile=mobile,
                              has_touch=mobile, service_workers="block")
    page = ctx.new_page()
    page.set_default_timeout(8000)
    scripts, errors = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def serve(route):
        url = route.request.url
        rel = url[len(BASE):].split("?")[0] or "index.html"
        if not url.startswith(BASE) or not re.fullmatch(r"index\.html|assets/[\w.-]+\.(?:js|css)", rel):
            return route.fulfill(status=404)
        if fail and "chunk26-mobile-agents-" in rel:
            return route.fulfill(status=404)
        path = root / rel
        if path.suffix == ".js":
            scripts.append(path)
        route.fulfill(path=path)

    ctx.route("**/*", serve)
    page.goto(BASE + "?team=1")
    view = "chat" if mobile else "tasks"
    page.locator(f"main[data-view='{view}']").wait_for()
    page.wait_for_function("() => !!window.__bootMarks?.['live-rendered']")
    # Include idle imports (1200 ms deadline) and the empty-state render.
    page.wait_for_timeout(1500)
    cdp = ctx.new_cdp_session(page)
    cdp.send("HeapProfiler.collectGarbage")
    heap = cdp.send("Runtime.getHeapUsage")
    if not fail:
        print(json.dumps(dict(root=str(root), width=width, files=[f.name for f in scripts],
                              raw=sum(f.stat().st_size for f in scripts),
                              gzip6=sum(len(gzip.compress(f.read_bytes(), 6)) for f in scripts),
                              heapUsed=heap["usedSize"], backing=heap["backingStorageSize"],
                              marks=page.evaluate("window.__bootMarks"))), flush=True)
    assert not errors, errors
    if baseline:
        ctx.close()
        return

    def tap(name):
        page.locator('nav[aria-label="主导航"]').get_by_role("button", name=name, exact=True).tap()

    assert not any(f.name.startswith(("chunk", "DesktopDecision-")) for f in scripts), scripts
    if fail:
        tap("动态")
        page.get_by_text("这一页没下载下来", exact=False).wait_for()
        tap("总览")
        page.locator("main[data-view='chat']").wait_for()
        assert not page.get_by_text("这一页没下载下来", exact=False).count()
    elif mobile:
        for name, selector, prefix in [
            ("沟通", ".compact-decision-status", "chunk22-mobile-decision-"),
            ("任务", '[aria-label="找任务"]', "chunk24-mobile-tasks-"),
            ("动态", '[aria-label="谁在干汇总"]', "chunk26-mobile-agents-"),
        ]:
            assert not any(f.name.startswith(prefix) for f in scripts)
            tap(name)
            page.locator("main " + selector).first.wait_for()
            assert any(f.name.startswith(prefix) for f in scripts)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        tap("任务")
        page.locator('main [aria-label="找任务"]').first.wait_for()
        assert sum(f.name.startswith("chunk24-mobile-tasks-") for f in scripts) == 1
    else:
        page.locator("aside").get_by_role("button", name="打开沟通", exact=True).click()
        page.locator('main [aria-label="决策门"]').wait_for()
        assert any(f.name.startswith("DesktopDecision-") for f in scripts)
    if not fail:
        assert not errors, errors
    ctx.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    parser.add_argument("--baseline", action="store_true", help="measure without checking split routes")
    args = parser.parse_args()
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"))
        for mobile in (True, False):
            check(browser, args.dist, mobile, args.baseline)
        if not args.baseline:
            check(browser, args.dist, True, False, fail=True)
        browser.close()

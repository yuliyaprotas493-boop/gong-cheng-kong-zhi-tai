"""Exercise a production build offline at 390x844. Use after npm run build."""
from collections import Counter
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DIST = (Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist").resolve()
CHROMIUM = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("google-chrome")
TOTAL = 1000
ORIGIN = "http://console.localhost/"


def exercise(browser):
    page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    now = datetime.now(timezone.utc).isoformat()
    tasks = [{"id": str(i), "status": "DONE" if i else "RUNNING",
              "owner": "值班员", "title": f"复核任务 {i}", "lastActivityAt": now}
             for i in range(TOTAL)]
    files = {
        "console-snapshot.json": dict(schema="console-snapshot/v2", generatedAt=now,
                                      demo=True, firstScreen={}),
        "tasks-live.json": dict(schema="console-tasks/v1", generatedAt=now,
                                demo=True, tasks=tasks, total=TOTAL, state="ok"),
        "bot-quota-live.json": dict(schema="bot-quota/v2", channels=[], demo=True),
    }
    requests = Counter()

    def serve(route):
        if not route.request.url.startswith(ORIGIN):
            return route.abort()
        path = urlsplit(route.request.url).path.lstrip("/") or "index.html"
        if path.endswith(".json"):
            requests[path] += 1
            return route.fulfill(json=files.get(path, {"demo": True}))
        asset = (DIST / path).resolve()
        if asset.is_relative_to(DIST) and asset.is_file():
            return route.fulfill(path=asset)
        route.fulfill(status=404)

    page.route("**/*", serve)
    page.add_init_script("""
        window.EventSource = class extends EventTarget {
          constructor(url) {
            super();
            window.testStream = this;
            queueMicrotask(() => this.onopen());
          }
          close() {}
        };
    """)
    page.goto(ORIGIN + "?team=1", wait_until="domcontentloaded")
    page.get_by_role("button", name="任务", exact=True).click()
    expect(page.get_by_role("button", name="只看进行中的任务，共 1 件")).to_be_visible()
    page.wait_for_function("!!window.testStream")
    requests.clear()
    tasks[0]["status"] = "DONE"
    tasks[0]["title"] = "末条回执已确认"
    page.evaluate("""() => {
      for (let i = 0; i < 32; i++) {
        window.testStream.dispatchEvent(new MessageEvent("STATE_DELTA", {
          data: JSON.stringify({channel: ["quota","sessions","context","taskpool"][i%4]}),
          lastEventId: String(i+1),
        }));
      }
    }""")
    expect(page.get_by_role("button", name=f"只看已完成的任务，共 {TOTAL} 件")).to_be_visible()
    expect(page.get_by_text("末条回执已确认", exact=True)).to_be_visible()
    assert {key: requests[key] for key in files} == dict.fromkeys(files, 1), requests
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print(f"390x844 simulated mobile: {TOTAL} completed, 32 events, 3 live file requests")
    page.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROMIUM, headless=True)
        try:
            exercise(browser)
        finally:
            browser.close()

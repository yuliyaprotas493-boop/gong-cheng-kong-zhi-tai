"""Exercise built assets and a real restarting loopback host, with no provider or HTTP mocks."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def host(folder, port=0):
    config = folder / "host.json"
    if not config.exists():
        config.write_text(json.dumps(dict(version=1, goals=[], db=str(folder/"tasks.json"),
                                          dataDir=str(folder))))
    cmd = [sys.executable, "-IB", str(ROOT/"backend/orca/goal_web.py"), str(config), "--port", str(port)]
    with subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, text=True,
                          env=dict(PATH=os.environ["PATH"], HOME=str(folder),
                                   CONSOLE_DATA_DIR=str(folder))) as child:
        try:
            with selectors.DefaultSelector() as ready:
                ready.register(child.stdout, selectors.EVENT_READ)
                if not ready.select(15):
                    raise TimeoutError("host did not start")
            url = child.stdout.readline().split()[0]
            assert urlsplit(url).hostname == "127.0.0.1"
            yield url
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)


def check(browser, folder, width):
    page = browser.new_page(viewport={"width": width, "height": 844 if width == 390 else 900})
    errors, responses = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("response", lambda response: responses.append(response.status)
            if response.request.method == "POST" else None)
    page.set_default_timeout(10000)
    key = folder/".goal-web-key"
    secret = page.get_by_label("主机控制密钥")
    nav = page.get_by_role("navigation", name="主导航")
    draft = "周末排班，只讨论，不执行"
    def connect():
        secret.fill(key.read_text())
        page.get_by_role("button", name="连接主机").click()
        expect(nav).to_be_visible()
    with host(folder) as url:
        page.goto(url)
        expect(page.get_by_label("本地草稿")).to_be_visible()
        assert key.stat().st_mode & 0o777 == 0o600
        page.get_by_label("本地草稿").fill(draft)
        page.get_by_label("带入新目标", exact=False).check()
        connect()
        expect(page.get_by_role("textbox").first).to_have_value(draft)
        assert 200 in responses
    with host(folder, urlsplit(url).port) as restarted:
        assert restarted == url
        page.get_by_role("button", name="刷新", exact=True).click()
        expect(secret).to_be_visible()
        expect(secret).to_have_value("")
        expect(page.get_by_label("本地草稿")).to_have_value("")
        expect(nav).to_have_count(0)
        assert responses[-1] == 412
        connect()
        assert responses[-1] == 200
        assert not errors
        state = json.dumps(page.context.storage_state(), ensure_ascii=False)
        assert key.read_text() not in state and draft not in state
        page.close()
    print(width, "restart 412, cleared, reconnected", flush=True)


if __name__ == "__main__":
    with sync_playwright() as engine:
        browser = engine.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"))
        try:
            for width in (390, 1440):
                with tempfile.TemporaryDirectory() as temp:
                    check(browser, Path(temp), width)
        finally:
            browser.close()

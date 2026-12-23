#!/usr/bin/env python3
"""Real Chromium regression for GoalControls revision/acceptance drafts.
Only serves the isolated fixture and intercepts its local goal-control API; no backend is used.
"""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
CHROMIUM = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or "/usr/bin/chromium"
if not Path(CHROMIUM).exists():
    raise RuntimeError(f"Chromium executable not found: {CHROMIUM}")

GOALS = [{"id": "goal-a", "title": "社区图书馆志愿者排班", "disabled": False},
         {"id": "goal-b", "title": "家庭阳台香草种植记录", "disabled": False}]
DETAILS = {}
for gid, title in (("goal-a", "社区图书馆志愿者排班"), ("goal-b", "家庭阳台香草种植记录")):
    DETAILS[gid] = {
        "title": title,
        "status": {"phase": "waiting_user_acceptance", "revision": 3, "dispatchCount": 1},
        "maxDispatches": 5, "planRevision": 2, "expiresAt": 2000000000,
        "autoReview": False, "repairLimit": 2, "replanLimit": 2, "lanes": 1,
        "engineering": False, "subscription": False,
        "bounds": "仅限模拟的社区服务目标，不运行工程任务。", "acceptance": "核对排班表与志愿者覆盖情况。",
        "steps": [{"key": "step-1", "label": "整理安排", "text": "完成模拟记录", "state": "pending", "repairs": 0,
                   "delivery": False, "deps": [], "manualRepairEligible": False, "manualRepairRevision": None,
                   "manualRepairPending": False, "handoffEligible": False, "handoffTaskRevision": None, "handoffSeats": []}],
        "inbox": {"token": "", "items": []}, "handoffSnapshot": "",
    }
INDEX = {"goals": GOALS}
CALLS = []
FAIL_NEXT_ACCEPT = False


def api_response(route):
    global FAIL_NEXT_ACCEPT
    request = route.request
    try:
        payload = json.loads(request.post_data or "{}")
    except json.JSONDecodeError:
        payload = {}
    action, gid = payload.get("action"), payload.get("id", "goal-a")
    CALLS.append(payload)
    if action == "list":
        data = INDEX
    elif action == "detail":
        data = DETAILS.get(gid, DETAILS["goal-a"])
    elif action == "command":
        command = payload.get("command", "")
        if command == "results":
            data = {"results": [{"step": "整理安排", "output": "排班表已核对", "sha256": "0" * 64}], "token": "accept-token"}
        elif command == "files":
            data = {"files": []}
        elif command.startswith("accept "):
            if FAIL_NEXT_ACCEPT:
                FAIL_NEXT_ACCEPT = False
                route.fulfill(status=500, content_type="application/json", body='{"error":"fixture failure"}')
                return
            CALLS[-1]["accepted_command"] = command
            data = {"ok": True}
        else:
            data = {"ok": True}
    elif action == "worktree":
        data = {"exists": False, "deliveryId": payload.get("delivery", ""), "state": "absent"}
    elif action == "revision":
        data = {"state": "no_revision_proposal"}
    elif action == "revise":
        data = {"state": "no_revision_proposal"}
    else:
        data = {"ok": True}
    route.fulfill(status=200, content_type="application/json", body=json.dumps(data, ensure_ascii=False))


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_server(url, process):
    import urllib.request
    deadline = time.time() + 25
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Vite exited before becoming ready")
        try:
            urllib.request.urlopen(url, timeout=1).close()
            return
        except Exception:
            time.sleep(0.2)
    raise TimeoutError(f"Vite did not serve fixture at {url}")


def assert_no_overflow(page, label):
    metrics = page.evaluate("""() => ({innerWidth, scrollWidth: document.documentElement.scrollWidth,
        bodyWidth: document.body.scrollWidth, viewport: document.documentElement.clientWidth})""")
    assert metrics["scrollWidth"] <= metrics["viewport"] and metrics["bodyWidth"] <= metrics["viewport"], f"{label}: horizontal overflow {metrics}"


def run_viewport(browser, base_url, width, height, mobile):
    global CALLS, FAIL_NEXT_ACCEPT
    CALLS = []
    FAIL_NEXT_ACCEPT = False
    context = browser.new_context(viewport={"width": width, "height": height}, is_mobile=mobile, has_touch=mobile)
    page = context.new_page()
    page.set_default_timeout(10000)
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.route("**/api/goal-control", api_response)
    page.goto(base_url, wait_until="networkidle")
    page.get_by_label("主机控制密钥").fill("fixture-key")
    page.get_by_role("button", name="连接主机").click()
    chooser = page.get_by_label("选择目标")
    expect(chooser).to_have_value("goal-a")
    revision = page.get_by_placeholder("说明为什么需要重排")
    revision.fill("先覆盖周末值班并减少空档")
    revise_button = page.get_by_role("button", name="请 Muse 重排")
    expect(revise_button).to_be_enabled()

    page.get_by_role("button", name="成果", exact=True).click()
    evidence = page.get_by_placeholder("写下核对结果与验收依据")
    expect(evidence).to_be_visible()
    expect(evidence).to_have_value("")
    accept_button = page.get_by_role("button", name="确认最终验收")
    expect(accept_button).to_be_disabled()
    evidence.fill("抽查全部时段，志愿者覆盖符合要求")
    expect(accept_button).to_be_enabled()

    # View changes must preserve each independent draft.
    page.get_by_role("button", name="进度", exact=True).click()
    expect(page.get_by_placeholder("说明为什么需要重排")).to_have_value("先覆盖周末值班并减少空档")
    page.get_by_role("button", name="成果", exact=True).click()
    expect(page.get_by_placeholder("写下核对结果与验收依据")).to_have_value("抽查全部时段，志愿者覆盖符合要求")

    # Selecting a different goal clears both drafts; returning cannot resurrect/cross-contaminate them.
    chooser.select_option("goal-b")
    expect(page.get_by_placeholder("写下核对结果与验收依据")).to_have_value("")
    expect(page.get_by_role("button", name="确认最终验收")).to_be_disabled()
    page.get_by_role("button", name="进度", exact=True).click()
    expect(page.get_by_placeholder("说明为什么需要重排")).to_have_value("")
    chooser.select_option("goal-a")
    expect(page.get_by_placeholder("说明为什么需要重排")).to_have_value("")
    page.get_by_role("button", name="成果", exact=True).click()
    expect(page.get_by_placeholder("写下核对结果与验收依据")).to_have_value("")
    page.get_by_role("button", name="进度", exact=True).click()

    # Fill both again, change view, and submit the actual acceptance command.
    revision = page.get_by_placeholder("说明为什么需要重排")
    revision.fill("仅为目标 A 的重排理由")
    page.get_by_role("button", name="成果", exact=True).click()
    evidence = page.get_by_placeholder("写下核对结果与验收依据")
    evidence.fill("目标 A 验收：核对记录与现场相符")
    FAIL_NEXT_ACCEPT = True
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="确认最终验收").click()
    expect(page.get_by_role("alert").filter(has_text="未连接。")).to_be_visible()
    # An unconfirmed write invalidates the proof. Only a fresh read can restore the draft.
    expect(accept_button).to_have_count(0)
    before = len(CALLS)
    page.get_by_role("button", name="重试", exact=True).click()
    expect(evidence).to_be_visible()
    assert any(c.get("command") == "results" for c in CALLS[before:])
    assert not any(c.get("command", "").startswith("accept ") for c in CALLS[before:])
    expect(evidence).to_have_value("目标 A 验收：核对记录与现场相符")
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="确认最终验收").click()
    deadline = time.time() + 5
    while time.time() < deadline and not any(c.get("accepted_command") for c in CALLS):
        page.wait_for_timeout(50)
    accepted = next((c["accepted_command"] for c in CALLS if c.get("accepted_command")), None)
    assert accepted == "accept accept-token 目标 A 验收：核对记录与现场相符", f"unexpected acceptance command: {accepted!r}; calls={CALLS}"
    expect(evidence).to_have_value("")
    # Verify the independent revision reason still belongs to the revise API field (not acceptance text).
    page.get_by_role("button", name="进度", exact=True).click()
    page.get_by_placeholder("说明为什么需要重排").fill("最终重排理由用于 API")
    page.get_by_role("button", name="请 Muse 重排").click()
    deadline = time.time() + 5
    while time.time() < deadline and not any(c.get("action") == "revise" for c in CALLS):
        page.wait_for_timeout(50)
    revise_calls = [c for c in CALLS if c.get("action") == "revise"]
    assert revise_calls and revise_calls[-1].get("reason") == "最终重排理由用于 API", f"revise reason mismatch: {revise_calls}"

    # Changing target and disconnecting reset visible controlled input values.
    chooser.select_option("goal-b")
    expect(page.get_by_placeholder("说明为什么需要重排")).to_have_value("")
    page.get_by_role("button", name="成果", exact=True).click()
    evidence = page.get_by_placeholder("写下核对结果与验收依据")
    evidence.fill("断开前草稿不得残留")
    page.get_by_role("button", name="断开").click()
    expect(page.get_by_label("主机控制密钥")).to_be_visible()
    page.get_by_label("主机控制密钥").fill("fixture-key")
    page.get_by_role("button", name="连接主机").click()
    # A new connection starts at the first available goal and carries no prior selection.
    expect(chooser).to_have_value("goal-a")
    chooser.select_option("goal-b")
    page.get_by_role("button", name="进度", exact=True).click()
    expect(page.get_by_placeholder("说明为什么需要重排")).to_have_value("")
    page.get_by_role("button", name="成果", exact=True).click()
    expect(page.get_by_placeholder("写下核对结果与验收依据")).to_have_value("")
    assert_no_overflow(page, f"{width}x{height}")
    assert not page_errors, f"{width}x{height} page errors: {page_errors}"
    print(f"{width}x{height}: controlled drafts isolated, preserved across views, target/disconnect reset, acceptance command and revise.reason verified, no page errors, no horizontal overflow PASS")
    context.close()


def main():
    port = free_port()
    url = f"http://127.0.0.1:{port}/scripts/fixtures/orca-goal-controls.html"
    log = tempfile.NamedTemporaryFile(prefix="orca-goal-vite-", suffix=".log", delete=False)
    log_path = log.name
    try:
        process = subprocess.Popen([ROOT / "node_modules/.bin/vite", "--host", "127.0.0.1", "--port", str(port), "--strictPort"], cwd=ROOT,
                                   stdout=log, stderr=subprocess.STDOUT, text=True)
        wait_server(url, process)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=CHROMIUM, args=["--no-sandbox"])
            run_viewport(browser, url, 390, 844, True)
            run_viewport(browser, url, 1440, 900, False)
            browser.close()
    except Exception:
        try:
            log.flush()
            print(f"Vite diagnostic log: {log_path}")
            print(Path(log_path).read_text(errors="replace")[-5000:])
        except Exception:
            pass
        raise
    finally:
        if "process" in locals():
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        log.close()
    print("GoalControls browser regression: PASS")


if __name__ == "__main__":
    main()

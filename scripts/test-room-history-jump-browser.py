#!/usr/bin/env python3
"""Verify history search can jump to a room message older than the default 200-message window.

Uses isolated in-browser API fixtures only; no backend or workspace data is changed.
"""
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

ROOM_ID = "room-search-regression"
NOW = "2026-12-21T00:00:00.000Z"
SNAPSHOT = {
    "demo": True,
    "schema": "console-snapshot/v2",
    "generatedAt": NOW,
    "generatedAtMs": int(time.time() * 1000),
    "working": {"activeWorking": 0},
    "firstScreen": {
        "sessionsLive": {
            "generatedAt": NOW,
            "counts": {"running": 0},
            "sessions": [],
        }
    },
    "tasks": [],
    "messages": [],
    "agents": [],
}
MEMBER = {"key": "agent-a", "cn": "执行甲", "fn": "工部", "model": "fixture", "effort": "标准"}
ROOM = {
    "id": ROOM_ID,
    "kind": "custom",
    "title": "历史搜索测试群",
    "members": [MEMBER],
    "memory": "",
    "todos": [],
    "leadKey": "agent-a",
    "leadCn": "执行甲",
    "parentRoomId": "",
    "branchFromMessageId": "",
    "updatedAt": NOW,
}
MESSAGES = []
for i in range(250):
    message_id = "old-search-hit" if i == 0 else "middle-search-hit" if i == 100 else f"message-{i}"
    text = (
        "unique-search-marker"
        if i == 0
        else "middle-search-marker"
        if i == 100
        else f"这是第 {i} 条用于滚动的测试消息，保证列表足够长。"
    )
    MESSAGES.append(
        {
            "id": message_id,
            "roomId": ROOM_ID,
            "parentId": "",
            "fromKind": "agent",
            "fromKey": "agent-a",
            "fromCn": "执行甲",
            "text": text,
            "mentions": [],
            "status": "replied",
            "error": "",
            "createdAt": f"2026-12-{(i // 20) + 1:02d}T00:{i % 60:02d}:00.000Z",
            "updatedAt": NOW,
            "replyMode": "admin",
            "queueStatus": "",
        }
    )

PATCH_API = """async () => {
  const { api } = await import('/src/api.ts');
  const room = %s;
  const messages = %s;
  window.__getRoomLimits = [];
  const hitFor = (query, messageId) => ({
    kind: 'chat', who: '执行甲', where: '历史搜索测试群', at: '%s',
    snippet: query, roomId: '%s', roomKind: 'custom',
    roomTitle: '历史搜索测试群', roomMembers: room.members,
    messageId, taskId: '', botKey: 'agent-a'
  });
  api.searchHistory = async ({ query }) => ({
    hits: query === 'unique-search-marker'
      ? [hitFor(query, 'old-search-hit')]
      : query === 'middle-search-marker'
        ? [hitFor(query, 'middle-search-hit')]
        : [],
    total: query ? 1 : 0
  });
  api.getRoom = async ({ roomId, limit = 200 }) => {
    window.__getRoomLimits.push(limit);
    return { room: roomId === room.id ? room : null, messages: messages.filter(m => m.roomId === roomId).slice(-limit) };
  };
}""" % (
    json.dumps(ROOM, ensure_ascii=False),
    json.dumps(MESSAGES, ensure_ascii=False),
    NOW,
    ROOM_ID,
)


def open_search_and_pick(page, mobile, query, message_id):
    if mobile:
        page.get_by_role("button", name="打开菜单", exact=True).tap()
        page.get_by_role("dialog", name="菜单", exact=True).get_by_role(
            "button", name="历史搜索", exact=True
        ).tap()
    else:
        page.get_by_role("button", name="查看历史搜索", exact=True).click()

    expect(page.locator('main[data-panel="search"]')).to_be_visible(timeout=10_000)
    page.get_by_role("searchbox", name="搜索历史", exact=True).fill(query)
    page.get_by_role("button", name="开始搜索", exact=True).click()
    result = page.get_by_role(
        "button",
        name=f"跳回原处：执行甲在历史搜索测试群说的「{query}」",
        exact=True,
    )
    expect(result).to_be_visible(timeout=10_000)
    result.tap() if mobile else result.click()
    expect(page.locator('main[data-view="room"]')).to_be_visible(timeout=10_000)
    target = page.locator(f"#room-msg-{message_id}")
    expect(target).to_be_visible(timeout=10_000)
    return target


def run_case(browser, base_url, label, mobile):
    context = browser.new_context(
        viewport={"width": 390, "height": 844} if mobile else {"width": 1280, "height": 900},
        is_mobile=mobile,
        has_touch=mobile,
    )
    context.route(
        "**/console-snapshot.json",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(SNAPSHOT, ensure_ascii=False),
        ),
    )
    page = context.new_page()
    page.set_default_timeout(10_000)
    page.goto(base_url, wait_until="domcontentloaded")
    expect(page.locator("main[data-view]")).to_be_visible(timeout=15_000)
    page.evaluate(PATCH_API)
    page.evaluate("""() => {window.__scrollTrace=[];const el=document.querySelector('main > .thin-scroll');if(el)el.addEventListener('scroll',()=>window.__scrollTrace.push({view:document.querySelector('main')?.dataset.view,top:el.scrollTop,height:el.scrollHeight}),{passive:true});}""")

    old_target = open_search_and_pick(page, mobile, "unique-search-marker", "old-search-hit")
    expect(page.locator("[id^='room-msg-']")).to_have_count(250)
    assert page.evaluate("window.__getRoomLimits").count(1000) == 1, page.evaluate("window.__getRoomLimits")
    try:
        page.wait_for_function(
            """() => {
              const el = document.querySelector('#room-msg-old-search-hit');
              const scroll = document.querySelector('main[data-view="room"] .thin-scroll');
              if (!el || !scroll) return false;
              const r = el.getBoundingClientRect(), c = scroll.getBoundingClientRect();
              return r.bottom > c.top && r.top < c.bottom;
            }""",
            timeout=15_000,
        )
    except Exception:
        print("old target position:", old_target.evaluate(
            """el => {const scroll=document.querySelector('main[data-view="room"] .thin-scroll');const r=el.getBoundingClientRect(),c=scroll.getBoundingClientRect();return {scrollTop:scroll.scrollTop,targetTop:r.top,targetBottom:r.bottom,containerTop:c.top,containerBottom:c.bottom,scrollHeight:scroll.scrollHeight};}"""
        ), flush=True)
        print("old scroll events:", page.evaluate("window.__scrollTrace"), flush=True)
        raise
    old_position = old_target.evaluate(
        """el => {
          const scroll = document.querySelector('main[data-view="room"] .thin-scroll');
          const r = el.getBoundingClientRect(), c = scroll.getBoundingClientRect();
          return {centerDelta: Math.abs((r.top + r.bottom) / 2 - (c.top + c.bottom) / 2), inside: r.bottom > c.top && r.top < c.bottom};
        }"""
    )
    assert old_position["inside"], old_position

    page.goto(base_url, wait_until="domcontentloaded")
    expect(page.locator("main[data-view]")).to_be_visible(timeout=15_000)
    page.evaluate(PATCH_API)
    page.evaluate("""() => {window.__scrollTrace=[];const el=document.querySelector('main > .thin-scroll');if(el)el.addEventListener('scroll',()=>window.__scrollTrace.push({view:document.querySelector('main')?.dataset.view,top:el.scrollTop,height:el.scrollHeight}),{passive:true});}""")
    before_limits = page.evaluate("window.__getRoomLimits").count(1000)
    middle_target = open_search_and_pick(page, mobile, "middle-search-marker", "middle-search-hit")
    after_limits = page.evaluate("window.__getRoomLimits")
    assert after_limits.count(1000) == before_limits, after_limits
    try:
        page.wait_for_function(
            """() => {
              const el = document.querySelector('#room-msg-middle-search-hit');
              const scroll = document.querySelector('main[data-view="room"] .thin-scroll');
              if (!el || !scroll) return false;
              const r = el.getBoundingClientRect(), c = scroll.getBoundingClientRect();
              return r.bottom > c.top && r.top < c.bottom;
            }""",
            timeout=15_000,
        )
    except Exception:
        print("middle target position:", middle_target.evaluate(
            """el => {const scroll=document.querySelector('main[data-view="room"] .thin-scroll');const r=el.getBoundingClientRect(),c=scroll.getBoundingClientRect();return {scrollTop:scroll.scrollTop,targetTop:r.top,targetBottom:r.bottom,containerTop:c.top,containerBottom:c.bottom,scrollHeight:scroll.scrollHeight};}"""
        ), flush=True)
        print("middle scroll events:", page.evaluate("window.__scrollTrace"), flush=True)
        raise
    middle_position = middle_target.evaluate(
        """el => {
          const scroll = document.querySelector('main[data-view="room"] .thin-scroll');
          const r = el.getBoundingClientRect(), c = scroll.getBoundingClientRect();
          return {centerDelta: Math.abs((r.top + r.bottom) / 2 - (c.top + c.bottom) / 2), inside: r.bottom > c.top && r.top < c.bottom};
        }"""
    )
    assert middle_position["inside"], middle_position
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    print(
        f"{label}: search jumps to a hit older than 200 messages with one targeted wider read; a hit within 200 but outside the newest 30 still jumps without another wider read; no horizontal overflow PASS",
        flush=True,
    )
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
            browser = p.chromium.launch(
                executable_path=CHROMIUM,
                headless=True,
                args=["--no-sandbox"],
            )
            try:
                base_url = f"http://127.0.0.1:{port}/"
                run_case(browser, base_url, "mobile 390x844", True)
                run_case(browser, base_url, "desktop 1280x900", False)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

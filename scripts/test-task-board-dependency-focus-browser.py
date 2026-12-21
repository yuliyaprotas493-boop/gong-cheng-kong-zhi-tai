#!/usr/bin/env python3
"""Exercise dependency focus with filters on mobile and desktop using demo-only props."""
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
CHROMIUM = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("google-chrome")
if not CHROMIUM:
    raise RuntimeError("Install Chromium or set CHROMIUM_PATH")

FIXTURE_TSX = r'''import React, {useState} from "react"
import {createRoot} from "react-dom/client"
import {TaskBoard} from "/src/dsh/components/taskBoard.tsx"
import "/src/dsh/styles/base.css"
import "/src/dsh/styles/fleet.css"
import "/src/dsh/styles/detailSections.css"

const team = {
  members: [
    {id:"owner-a", name:"甲", role:"lead", phase:"active"},
    {id:"owner-b", name:"乙", role:"teammate", phase:"active"},
  ],
  tasks: [
    {id:"downstream-1", subject:"下游任务", description:"", status:"completed", ownerName:"甲", blockedBy:["blocker-1"], writeScopes:[], ready:true, warnings:[]},
    {id:"blocker-1", subject:"前置检查", description:"", status:"pending", ownerName:"乙", blockedBy:[], writeScopes:[], ready:true, warnings:[]},
  ],
}
const labels = {
  "fleet.tasks.title":"任务看板", "fleet.tasks.sub":"任务", "fleet.tasks.search":"搜索任务",
  "fleet.tasks.filter":"任务状态", "fleet.filter.all":"全部", "fleet.taskCol.in_progress":"进行中",
  "fleet.taskCol.pending":"待开始", "fleet.taskCol.completed":"已完成", "fleet.task.pending":"待开始",
  "fleet.task.completed":"已完成", "fleet.task.in_progress":"进行中", "fleet.tasks.dependsOn":"依赖",
  "fleet.tasks.depTip":"依赖 {id} · 点击聚焦其前置链", "fleet.tasks.ownerTip":"高亮该成员",
  "fleet.taskReady":"可执行", "fleet.taskBlocked":"等待前置", "fleet.tasks.noMatch":"没有匹配任务",
  "fleet.team.empty":"暂无团队任务", "fleet.tasks.noTeam":"暂无团队",
  "fleet.taskUnowned":"未分配", "fleet.tasks.desc":"任务说明", "fleet.tasks.agent":"负责人",
  "fleet.tasks.reply":"最近回复", "fleet.tasks.replyFull":"完整回复", "fleet.tasks.replyExcerpt":"回复摘要",
  "fleet.tasks.depTip":"依赖 {id} · 点击聚焦其前置链", "fleet.taskScopes":"写入范围",
}
const translate = (key, params={}) => Object.entries(params).reduce((value,[name,replacement])=>value.replaceAll(`{${name}}`,String(replacement)), labels[key] ?? key)
const rich = {
  RichText: ({text}) => <div>{text}</div>,
  RichSwitch: () => null,
  useRichMode: () => ["md", () => {}, false],
}
function Fixture() {
  const [ownerFilter,setOwnerFilter] = useState("甲")
  const [focusTaskId,setFocusTaskId] = useState(null)
  const [pinnedId,setPinnedId] = useState(null)
  return <main className="lc-root" style={{height:"100vh",overflowY:"auto"}}>
    <TaskBoard
      team={team} forest={{nodes:[],edges:[],solo:false}}
      detailOf={() => undefined} fullOf={() => ({detail:null,pending:false})}
      onOpenOwner={() => {}} ownerFilter={ownerFilter} onOwnerFilter={setOwnerFilter}
      focusTaskId={focusTaskId} onFocusTask={setFocusTaskId}
      pinnedId={pinnedId} hoverId={null} onPinMember={id => setPinnedId(id)} onHoverMember={() => {}}
      rich={rich} t={translate} fmt={String}
    />
  </main>
}

createRoot(document.getElementById("root")).render(<Fixture />)
'''


def run_case(browser, port, mobile):
    size = {"width": 390, "height": 844} if mobile else {"width": 1280, "height": 900}
    context = browser.new_context(viewport=size, is_mobile=mobile, has_touch=mobile)
    page = context.new_page()
    page.set_default_timeout(8000)
    page.goto(f"http://127.0.0.1:{port}/task-board-dependency-focus-fixture.html", wait_until="domcontentloaded")
    search = page.get_by_placeholder("搜索任务")
    expect(page.locator('[data-task="downstream-1"]')).to_be_visible()
    expect(page.locator('[data-task="blocker-1"]')).to_have_count(0)
    search.fill("下游")
    page.get_by_role("button", name="已完成 1").click()
    expect(page.locator('[data-task="downstream-1"]')).to_be_visible()
    expect(page.locator('[data-task="blocker-1"]')).to_have_count(0)
    page.get_by_role("button", name="blocker-1").click()
    target = page.locator('[data-task="blocker-1"]')
    expect(target).to_be_visible()
    expect(target).to_have_class(__import__("re").compile(r"lc-team-task-focus"))
    expect(search).to_have_value("")
    expect(page.get_by_role("button", name="全部 2")).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_role("button", name="已完成 1")).to_have_attribute("aria-pressed", "false")
    expect(page.get_by_role("button", name="清除筛选 甲")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    print(f"{'mobile' if mobile else 'desktop'} {size}: dependency focus clears only hiding search/status/owner filters, target visible and focused, no horizontal overflow PASS", flush=True)
    context.close()


def main():
    html_path = ROOT / "task-board-dependency-focus-fixture.html"
    tsx_path = ROOT / "task-board-dependency-focus-fixture.tsx"
    if html_path.exists() or tsx_path.exists():
        raise RuntimeError("Refusing to overwrite an existing test fixture")
    html_path.write_text(f'<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1" /></head><body><div id="root"></div><script type="module" src="/{tsx_path.name}"></script></body></html>', encoding="utf-8")
    tsx_path.write_text(FIXTURE_TSX, encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen([str(ROOT / "node_modules/.bin/vite"), "--host", "127.0.0.1", "--port", str(port), "--strictPort"], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError("Vite exited before becoming ready")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.2):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError("Vite did not start")
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROMIUM, headless=True, args=["--no-sandbox"])
            try:
                for mobile in (True, False):
                    run_case(browser, port, mobile)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
        html_path.unlink(missing_ok=True)
        tsx_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Two Chromium views, one real local review/repair/replan/sign-off chain per view.
Based on U42/U44 and D05/D15; those full field cases are not claimed executed.
Provider responses, review operator and case materials are synthetic, not real model/user acceptance.
"""
from functools import partial
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/orca"))
import goal_web as web
import goal_runner as runner
import goal_planner as planner
import model_resources as mr
import resource_config as resources
from channel_tasks import ChannelTasks
from test_model_resources import Fake, binding, policy

STEPS = [dict(key="a", seat="bing.1", action="research", instruction="核对合成两小时温度记录", effort="min", dependsOn=[]),
         dict(key="b", seat="li_ritual.1", action="document", instruction="整理合成返工单", effort="min", dependsOn=["a"])]
EXTRA = dict(key="c", seat="bing.1", action="research", instruction="核对新增的合成交接签名", effort="min", dependsOn=["b"])
FIRST = "合成缺项：第二小时尚无原始记录"
REPAIRED = "合成记录：10:00=4.0；11:00=4.1；来源=测试日志"
REPORT = "合成返工单：两条原始记录已列，交接签名待独立核对"
SIGNED = "合成签名：交接人A；来源=测试签名页"


def exercise(browser, folder, width):
    db, config = folder / "tasks.json", folder / "owner.json"
    store = ChannelTasks(db)
    store.create_channel("合成返工", "muse.1", instructions="仅使用测试素材，不外发", members=["bing.1","li_ritual.1"], channel_id="work")
    contract = dict(requestId="synthetic-repair", authorizationRef="fixture-owner", originalInput="核对温控记录与交接材料，不外发",
                    objective="合成温控返工验收", boundaries="只读合成材料，免费测试线路，不外发",
                    acceptance="逐项核对两小时记录、返工单及新增交接材料",
                    expiresAt=time.time()+3600, maxDispatches=6, retryDelaySec=30, steps=STEPS)
    root = store.create_goal("work", contract)
    gid = root["id"]
    scope = web.mobile.wake.authorization_digest(db, root)
    config.write_text(json.dumps(dict(version=1, db=str(db), dataDir=str(folder), goals=[dict(id=gid,
                            authorizationDigest=scope, autoReview=False, repairLimit=1)])))
    source = policy("fixture", "opencode", "fixture-free", "fixture-writer")
    generation = resources.change(folder, mr, resources.snapshot(folder, mr)[3], sources=dict(version=1,sources=[source]))
    for seat in ("muse.1", "bing.1", "li_ritual.1"):
        generation = resources.change(folder, mr, generation, seat=seat, bindings=[binding("fixture","opencode","fixture-writer")])
    prompts, errors, requests = [], [], []
    def factory(source, cwd):
        assert source["id"] == "fixture"
        fake = Fake(source)
        call = fake.call
        def scripted(method, args, timeout):
            result = call(method, args, timeout)
            if method == "session/prompt":
                payload = json.loads(args["prompt"][0]["text"])
                prompts.append(payload)
                output = (json.dumps(dict(steps=[*STEPS, EXTRA]), ensure_ascii=False) if "revisionContext" in payload else
                          (REPAIRED if "repair" in payload else FIRST) if payload["instruction"]==STEPS[0]["instruction"] else
                          REPORT if payload["instruction"]==STEPS[1]["instruction"] else SIGNED)
                fake.text_parts = [output]
            return result
        fake.call = scripted
        return fake
    def current(): return ChannelTasks(db).get_task(gid)
    def task(key): return ChannelTasks(db).get_task(current()["goalContract"]["stepIds"][key])
    def owner(command): return web.mobile.execute(config, gid, scope, command, owner=True)
    server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    server.config, server.dist, server.auth = config, ROOT / "dist", b"Bearer fixture-key"
    server.policy = server.repository = None
    server.owner_session = web.owner_session.Session(web.mobile.wake.read_config(config))
    base = f"http://127.0.0.1:{server.server_port}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ctx = browser.new_context(viewport=dict(width=width,height=844 if width==390 else 900),
                              has_touch=width==390,is_mobile=width==390,service_workers="block")
    pg = ctx.new_page()
    pg.set_default_timeout(10000)
    def route(r):
        if not r.request.url.startswith(base):
            errors.append("external request")
            return r.abort()
        if r.request.method=="POST" and r.request.url==base+"api/goal-control":
            requests.append(r.request.post_data_json)
        return r.continue_()
    pg.route("**/*", route)
    pg.on("pageerror", lambda e:errors.append(str(e)))
    sign_dialogs = []
    def decide(d):
        if d.message.startswith("确认所有步骤符合要求并结束目标"):
            sign_dialogs.append(d.message)
            if len(sign_dialogs)==1:
                return d.dismiss()
        d.accept()
    pg.on("dialog", decide)
    def button(label): return pg.get_by_role("button",name=label,exact=True)
    def idle(): expect(pg.locator(".goal-controls")).to_have_attribute("aria-busy","false",timeout=20000)
    def click(label):
        button(label).click()
        idle()
    def advance(): click("推进一轮")
    def review(key, output, decision, evidence):
        click("全部展开")
        click("查看待审输出")
        expect(pg.locator(".gc-manual-review pre")).to_have_text(output)
        pg.get_by_label("选择独立审查席位").select_option("menxia.1")
        review_draft = pg.get_by_label("审查依据",exact=True)
        expect(review_draft).to_have_value("")
        review_draft.fill(evidence)
        count = len(prompts)
        click("记录通过" if decision else "记录拒绝")
        row = task(key)["textExecution"]["review"]
        assert row["outputDigest"] == task(key)["textExecution"]["outputDigest"]
        assert row["approved"] == decision and row["evidence"] == evidence and len(prompts)==count
    def results():
        click("任务")
        click("成果")
    def output_count(n):
        result = owner("results")
        assert len(result["results"])==n
        return result
    try:
        with patch.object(runner,"tick",partial(runner.tick,factory=factory)), patch.object(planner,"replan",partial(planner.replan,factory=factory)):
            pg.goto(base)
            pg.get_by_label("主机控制密钥").fill("fixture-key")
            click("连接主机")
            click("任务")
            advance()
            assert len(prompts)==1 and task("a")["textExecution"]["status"]=="review_required"
            review("a",FIRST,False,"合成第二小时原始记录缺失，不通过")
            rejected = task("a")["textExecution"]
            assert task("b")["state"]=="queued" and len(prompts)==1
            results()
            expect(button("确认最终验收")).to_have_count(0)
            assert not owner("results")["results"]
            click("任务"); click("全部展开"); click("请求返工并重新排队")
            assert task("a")["manualRepairAwaitingDispatch"] and len(prompts)==1
            advance()
            assert len(prompts)==2 and prompts[-1]["repair"]["previousOutput"]==FIRST
            assert task("a")["textAttemptHistory"][0]["execution"]==rejected
            assert task("a")["textExecution"]["outputDigest"] != rejected["outputDigest"]
            review("a",REPAIRED,True,"合成测试日志中的两项记录齐全")
            advance(); advance()
            review("b",REPORT,True,"合成两项记录已列，后续签名须核对")
            advance()
            assert owner("status")["phase"]=="waiting_user_acceptance" and current()["state"]!="completed"
            first = output_count(2)
            click("总览")
            cta = pg.locator(".cd-action button").inner_text()
            if "核对交付证据" in cta:
                pg.locator(".cd-action button").click(); idle()
            else:
                results()
            draft = pg.get_by_placeholder("写下核对结果与验收依据")
            draft.fill("已核对旧两项合成材料")
            results()
            expect(draft).to_have_value("已核对旧两项合成材料")
            assert owner("results")["token"] == first["token"]
            click("任务")
            pg.get_by_placeholder("说明为什么需要重排").fill("新增交接签名是原授权范围内必需单列核对项")
            click("请 Muse 重排"); click("确认并启用此计划")
            assert current()["goalContract"]["planRevision"]==2 and len(prompts)==4
            assert task("c")["state"]=="queued" and current()["state"]!="completed"
            results(); expect(button("确认最终验收")).to_have_count(0)
            click("任务"); advance()
            review("c",SIGNED,True,"已核对合成签名页")
            advance(); assert owner("status")["phase"]=="waiting_user_acceptance"
            second = output_count(3)
            assert second["token"] != first["token"] and second["results"][:2]==first["results"]
            results()
            draft.wait_for()
            inherited = draft.input_value()
            enabled = button("确认最终验收").is_enabled()
            print(width, "first CTA:", cta, "changed proof draft:", repr(inherited), "enabled:", enabled, flush=True)
            assert not inherited and not enabled, "old acceptance text was attached to the new proof"
            assert "核对交付证据" in cta, cta
            assert current()["state"]!="completed" and len(prompts)==5
            assert not any(r.get("command", "").startswith("accept ") for r in requests)
            try:
                owner("accept "+first["token"]+" 旧测试验收凭据")
            except ValueError:
                pass
            else:
                raise AssertionError("the real host accepted the old proof token")
            assert current()["state"]!="completed" and "acceptanceEvidence" not in current()["goalContract"]
            draft.fill("已重新核对三项合成材料及新增交接签名")
            click("确认最终验收")  # explicit dismissal, not a command
            expect(draft).to_have_value("已重新核对三项合成材料及新增交接签名")
            assert not any(r.get("command", "").startswith("accept ") for r in requests)
            assert current()["state"]!="completed" and len(sign_dialogs)==1
            click("确认最终验收")
            assert owner("status")["phase"]=="user_accepted" and current()["state"]=="completed"
            assert current()["goalContract"]["acceptanceEvidence"]=="已重新核对三项合成材料及新增交接签名"
            signed = [r["command"] for r in requests if r.get("command","").startswith("accept ")]
            assert signed==["accept "+second["token"]+" 已重新核对三项合成材料及新增交接签名"]
            expect(button("确认最终验收")).to_have_count(0)
            expect(pg.get_by_text("此目标已有验收记录。",exact=True)).to_be_visible()
            assert task("a")["textAttemptHistory"][0]["execution"]==rejected
            assert len(sign_dialogs)==2 and not errors
            print(width,"real loopback reject/repair/review/replan/sign-off passed (synthetic provider)",flush=True)
    finally:
        ctx.close(); server.shutdown(); server.server_close()


if __name__=="__main__":
    with sync_playwright() as play:
        browser=play.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"))
        try:
            for width in (390,1440):
                with tempfile.TemporaryDirectory() as temp:
                    exercise(browser,Path(temp),width)
        finally:
            browser.close()

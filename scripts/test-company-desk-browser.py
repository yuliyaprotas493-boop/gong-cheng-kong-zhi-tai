"""Default product entry through the real authenticated local owner service."""
import json
from functools import partial
import os
from pathlib import Path
import shutil
import sys
import threading
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/orca"))
import goal_web as web
from test_decision_host import Chain


def capture(page, name):
    issues = page.evaluate("""() => [...document.querySelectorAll('main, fieldset, .cd-inner, .cd-nav, .cd-action')]
        .filter(el=>el.scrollWidth>el.clientWidth+1).map(el=>[el.className,el.scrollWidth,el.clientWidth])""")
    assert not issues, (name,issues)
    if directory := os.getenv("GOAL_SCREEN_DIR"):
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=target / f"{page.viewport_size['width']}-{name}.png")


def exercise(browser, width, height):
    c = Chain()
    server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    context = browser.new_context(viewport=dict(width=width, height=height), has_touch=width<500,
                                  is_mobile=width<500, service_workers="block")
    page = context.new_page()
    errors, calls = [], []
    base = f"http://127.0.0.1:{server.server_port}/"
    page.set_default_timeout(10000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    confirmations = []
    def handle_dialog(dialog):
        if dialog.type == "confirm" and dialog.message.startswith("原文意图不明。"):
            confirmations.append(dialog.message)
            return dialog.accept() if len(confirmations)==2 else dialog.dismiss()
        dialog.accept()
    page.on("dialog", handle_dialog)
    def inspect(route):
        request = route.request
        if not request.url.startswith(base):
            errors.append("non-loopback traffic")
            return route.abort()
        if request.method == "POST":
            calls.append(request.post_data_json["action"])
            if width == 390 and calls[-1] == "proposals" and calls.count("proposals") == 1:
                return route.fulfill(status=503, json={"error":"unavailable"})
        return route.continue_()
    page.route("**/*", inspect)
    def click(name):
        item = page.get_by_role("button", name=name, exact=True)
        if width<500:
            item.tap()
        else:
            item.click()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        c.setUp()
        c.policy_path.write_text(json.dumps(c.policy))
        server.config, server.policy = c.path, c.policy_path
        server.owner_session = web.owner_session.Session(web.mobile.wake.read_config(c.path))
        server.auth, server.repository, server.dist = b"Bearer fixture", None, (ROOT / "dist").resolve()
        c.enterContext(patch.object(web.goal_intake, "process", partial(web.goal_intake.process, factory=c.factory)))
        page.goto(base)
        draft = page.get_by_label("本地草稿")
        draft.wait_for()
        page.wait_for_function("()=>window.__bootMarks?.['draft-ready']>0")
        stats = page.evaluate("""()=>({ms:window.__bootMarks['draft-ready'],js:performance.getEntriesByType('resource')
            .filter(r=>r.name.endsWith('.js')).map(r=>[r.name.split('/').pop(), r.decodedBodySize])})""")
        assert stats["js"] and not any(name.startswith("app-") for name,_ in stats["js"])
        print(width, "draft-ready", stats["ms"], "ms", sum(size for _,size in stats["js"]), "JS bytes", flush=True)
        capture(page, "start")
        draft.fill("请改首页，等我审批以后再执行")
        preview = page.get_by_label("目标理解预览")
        expect(preview).to_contain_text("先确认或审批，不能直接登记执行")
        expect(preview).not_to_contain_text("待澄清")
        capture(page, "approval")
        draft.fill("给我两个方案，周末前完成，预算50元，优先手机，不要发布")
        for label in ("建议请求","时间","成本","优先顺序","禁止"):
            expect(page.get_by_label("目标理解预览").get_by_text(label,exact=True)).to_be_visible()
        carry = page.locator(".cd-login .cd-carry")
        expect(carry).to_be_visible()
        assert carry.evaluate("el=>getComputedStyle(el).color===getComputedStyle(el.closest('section').querySelector('p')).color")
        capture(page,"intent")
        draft.fill("请先讨论排班，不要发布")
        click("记录当前版本")
        draft.fill("请先讨论排班，不要发布，优先周末")
        page.get_by_label("目标理解预览").get_by_text("新增", exact=True).wait_for()
        draft.fill("")
        expect(page.get_by_label("目标理解预览")).to_have_count(0)
        draft.fill("新草稿")
        expect(page.get_by_label("对比草稿")).to_have_count(0)
        click("记录当前版本")
        click("清空")
        expect(page.get_by_label("目标理解预览")).to_have_count(0)
        sample = "请先讨论排班，不要执行"
        draft.fill(sample)
        assert not calls and not c.prompts()
        page.get_by_label("主机控制密钥").fill("wrong")
        click("连接主机")
        page.get_by_text("连接密钥不匹配，请重新连接。").wait_for()
        expect(draft).to_have_value(sample)
        if width == 390:
            page.get_by_label("带入新目标", exact=False).check()
        page.get_by_label("主机控制密钥").fill("fixture")
        click("连接主机")
        if width != 390:
            click("新目标")
        original = page.get_by_label("目标原文", exact=True)
        if width == 390:
            page.locator(".gc-banner[role=alert]").wait_for()
            expect(original).to_have_value(sample, timeout=1500)
            expect(page.locator(".gc-banner[role=alert]")).to_contain_text("提案列表读取失败")
            click("重试")
            page.get_by_text("当前没有待启用提案。").wait_for()
            expect(page.locator(".gc-banner[role=alert]")).to_have_count(0)
            assert calls.count("proposals")==2
        expect(original).to_have_value(sample if width==390 else "")
        generate = page.get_by_role("button",name="生成计划提案")
        for text in (sample, "请勿执行", "不要发布", "修改首页，未经确认不要真的执行", "修复登录页，先只做分析"):
            original.fill(text)
            expect(generate).to_be_disabled()
        for text in ("给我做一个产品推荐系统", "请帮我开发一个建议反馈页面", "修复登录页，如果预算不够先停下"):
            original.fill(text)
            expect(generate).to_be_enabled()
        click("记录当前版本")
        original.fill("  ")
        expect(page.get_by_label("目标理解预览")).to_have_count(0)
        assert "plan" not in calls
        original.fill(c.envelope["originalInput"])
        click("生成计划提案")
        start = page.get_by_role("button", name="确认委托并开始规划")
        start.wait_for()
        assert not c.prompts()
        capture(page, "proposal")
        click("确认委托并开始规划")
        assert len(confirmations)==1 and "activate" not in calls and not c.prompts()
        expect(original).to_have_value(c.envelope["originalInput"])
        expect(start).to_be_enabled()
        click("确认委托并开始规划")
        page.get_by_label("我的方案").wait_for()
        assert len(confirmations)==2 and len(c.prompts())==1
        nav = page.get_by_role("navigation", name="主导航")
        labels = ["总览","沟通","任务","动态","更多"]
        assert nav.get_by_role("button").all_text_contents()==labels
        nav.get_by_role("button",name="总览").focus()
        page.keyboard.press("ArrowRight")
        expect(nav.get_by_role("button",name="沟通")).to_be_focused()
        assert not page.get_by_text("可咨询的研究机构").count()
        scores = page.get_by_role("region", name="方案评分对比", include_hidden=True)
        expect(page.locator('[aria-label="方案评分对比"]')).to_have_count(0)
        click("先看建议")
        page.get_by_text("可咨询的研究机构").wait_for()
        page.get_by_text("选择与取舍研究室", exact=True).wait_for()
        page.get_by_text("玄学咨询室", exact=True).wait_for()
        for name, evidence in (("选择与取舍研究院", "实测"), ("技术研究院", "更换工具链"),
                               ("玄学研究院", "传统资料（第 2 版）")):
            summary = page.get_by_text(name, exact=True)
            summary.click()
            panel = summary.locator("..")
            expect(panel).to_have_attribute("open", "")
            expect(panel.get_by_text(evidence, exact=False).first).to_be_visible()
            summary.click()
        evidence_summary = page.get_by_text("查看依据、风险与改选条件", exact=True)
        evidence_summary.focus()
        page.keyboard.press("Enter")
        expect(scores).to_be_visible()
        expect(scores.get_by_role("columnheader")).to_have_text(["方案", "近期", "长期"])
        expect(scores.get_by_role("rowheader")).to_have_text(["可行 · 复用缓存", "可行 · 干净重建"])
        expect(scores.get_by_role("cell")).to_have_text(["10 分", "10 分", "5 分", "5 分"])
        scores.focus()
        expect(scores).to_be_focused()
        scores.evaluate("el=>el.scrollIntoView({block:'center'})")
        capture(page, "scores")
        evidence_summary.click()
        goal = page.get_by_label("选择目标").input_value()
        for label, marker in zip(labels, [".cd-action","text=需要你处理","text=任务依赖","text=当前执行情况","text=我对你的了解"]):
            click(label)
            page.locator(marker).first.wait_for()
            expect(page.get_by_label("选择目标")).to_have_value(goal)
            expect(nav).to_be_in_viewport()
            if label == "任务":
                graph = page.get_by_role("region", name="依赖关系图")
                first = graph.get_by_role("region", name="第 1 层").get_by_role("button")
                second = graph.get_by_role("region", name="第 2 层").get_by_role("button")
                expect(first).to_have_count(1)
                expect(second).to_have_count(2)
                expect(first).to_contain_text("第 1 步")
                expect(second.first).to_contain_text("第 2 步")
                expect(second.last).to_have_text(first.inner_text())
                second.last.focus()
                page.keyboard.press("Enter")
                expect(second.last).to_have_attribute("aria-expanded", "true")
                expect(first).to_have_attribute("aria-expanded", "false")
                graph.evaluate("el=>el.scrollIntoView({block:'center'})")
            if label == "总览":
                expect(page.locator(".cd-action h2")).to_be_in_viewport()
                assert page.locator("main").evaluate("node=>node.scrollTop") == 0
            capture(page, label)
        assert len(c.prompts())==1 and calls.count("activate")==1
        c.policy["channel"]="replaced"
        c.policy_path.write_text(json.dumps(c.policy))
        click("刷新")
        page.get_by_label("主机控制密钥").wait_for()
        assert not page.get_by_label("选择目标").count() and not errors, errors
        # A new advice-only host has no execution control, even with a valid key.
        other = Chain()
        c.addCleanup(other.doCleanups)
        other.setUp()
        other.spec["mode"] = "discuss"
        other.policy_path.write_text(json.dumps(other.policy))
        server.config, server.policy = other.path, other.policy_path
        server.owner_session = web.owner_session.Session(web.mobile.wake.read_config(other.path))
        page.get_by_label("主机控制密钥").fill("fixture")
        click("连接主机")
        click("新目标")
        original.fill(other.envelope["originalInput"])
        click("仅查看建议")
        page.get_by_text("仅提供建议，未启动执行。").wait_for()
        assert not page.get_by_role("button",name="确认委托并开始规划").count()
        assert not other.prompts() and calls.count("advice")==1 and calls.count("activate")==1
        assert not web.mobile.wake.read_config(other.path)["goals"] and not errors
        print(width, "目标工作台及五入口 passed", flush=True)
    except Exception:
        if os.getenv("GOAL_SCREEN_DIR"):
            page.screenshot(path=Path(os.environ["GOAL_SCREEN_DIR"]) / f"{width}-failure.png")
        print(errors,calls,page.locator("body").inner_text()[:160], flush=True)
        raise
    finally:
        context.close()
        server.shutdown()
        server.server_close()
        c.doCleanups()


if __name__ == "__main__":
    with sync_playwright() as play:
        browser = play.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"))
        try:
            for dims in ((390,844),(1440,900)):
                exercise(browser,*dims)
        finally:
            browser.close()

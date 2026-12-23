"""Browser checks over real temporary owner ledgers and local HTTP dispatch."""
import json
import os
from pathlib import Path
import sqlite3
import time
from unittest.mock import patch


def capture(page, name):
    if directory := os.environ.get("GOAL_SCREEN_DIR"):
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        page.locator(".goal-controls").screenshot(path=target / (name + ".png"))


def connect(page, url, focus):
    page.goto(url + "?focus=" + focus, wait_until="networkidle")
    page.get_by_role("button").first.click()
    page.get_by_label("主机控制密钥").fill("fixture-key")
    page.get_by_role("button", name="连接主机").click()
    page.get_by_label("选择目标").wait_for()


def interrupt_choice(page, chain, *, stale=False):
    import decision_record
    import decision_samples
    import decision_host
    original = decision_record.feedback
    def interrupted(*args, **kwargs):
        original(*args, **kwargs)
        raise sqlite3.OperationalError("injected interruption after feedback")
    page.get_by_label("我的方案").select_option("干净重建")
    page.get_by_label("记入本项目", exact=False).check()
    with patch.object(decision_record, "feedback", side_effect=interrupted):
        page.get_by_role("button", name="记录选择", exact=True).click()
        recover = page.get_by_role("button", name="恢复项目记忆", exact=True)
        recover.wait_for()
    assert not page.get_by_text("未连接。", exact=True).count()
    assert not page.get_by_text("已记录本次选择。").count()
    assert not page.get_by_label("我的方案").count()
    assert not decision_samples.cases(chain.db, decision_host._scope(chain.rule), int(time.time()))
    if stale:
        import owner_memory
        assert chain.api("decision-recover")["updated"]
        note, = (item for item in owner_memory.list_items(chain.db, chain.goal) if item.get("options"))
        chain.api("memory-withdraw", ref=note["id"], version=note["version"])
        recover.click()
        page.get_by_text("没有新增记录，请核对当前状态。").wait_for()
        page.get_by_text("已撤回此条项目记忆。").wait_for()
        assert not page.get_by_text("已恢复原选择。").count()
        assert not decision_samples.history(chain.db, decision_host._scope(chain.rule), int(time.time()))[1]
        capture(page, "stale-recovery")
        return
    capture(page, "interrupted")
    recover.click()
    page.get_by_text("已记录本次选择。").wait_for()
    rows = decision_samples.cases(chain.db, decision_host._scope(chain.rule), int(time.time()))
    assert [(r.choice, r.influenced) for r in rows] == [("干净重建", False)]
    capture(page, "recovered")


def hidden_culture(page, url, chain):
    chain.spec["culture"]["enabled"] = False
    chain.policy_path.write_text(json.dumps(chain.policy))
    connect(page, url, "更多")
    stub = page.get_by_text("已隐藏的文化资料", exact=True)
    stub.wait_for()
    article = page.locator("article").filter(has=stub)
    assert "文化注解" not in page.locator(".goal-controls").inner_text()
    assert not article.get_by_text("保存更正", exact=True).count()
    capture(page, "hidden-culture")
    article.get_by_text("撤回记忆", exact=True).click()
    page.get_by_text("个人记忆已更新。").wait_for()
    stub.wait_for(state="detached")
    chain.spec["culture"]["enabled"] = True
    chain.policy_path.write_text(json.dumps(chain.policy))
    connect(page, url, "总览")
    page.get_by_text("已记录本次选择。").wait_for()
    assert not page.get_by_text("文化注解", exact=True).count()
    assert not chain.api("detail")["brain"]["rooms"].get("culture")


def stale_recovery(page, url, server):
    from test_decision_host import Chain
    case = Chain()
    try:
        case.setUp()
        case.begin()
        server.config, server.policy = case.path, case.policy_path
        import goal_web
        server.owner_session = goal_web.owner_session.Session(goal_web.mobile.wake.read_config(server.config))
        connect(page, url, "总览")
        interrupt_choice(page, case, stale=True)
    finally:
        case.doCleanups()


def expired_memory(page, url, chain):
    import decision_samples
    import decision_host
    page.set_viewport_size({"width": 390, "height": 844})
    with patch.object(time, "time", return_value=chain.rule["expires"]+1):
        connect(page, url, "更多")
        page.get_by_text("仅管理个人记忆", exact=True).wait_for()
        choice = page.get_by_label("已记住的选择")
        assert choice.input_value() == "干净重建"
        for text in ("文化注解", "推进一轮", "确认最终验收"):
            assert not page.get_by_text(text, exact=True).count()
        capture(page, "expired-memory")
        page.locator("article").filter(has=choice).get_by_text("撤回记忆", exact=True).click()
        choice.wait_for(state="detached")
        page.get_by_text("个人记忆已更新。").wait_for()
        assert not decision_samples.history(chain.db, decision_host._scope(chain.rule), int(time.time()))[1]
        page.get_by_role("button", name="断开", exact=True).first.click()
        assert not page.get_by_text("仅管理个人记忆", exact=True).count()


def check_evidence(page, url, server):
    from channel_tasks import ChannelTasks
    from test_owner_evidence import OwnerEvidence
    case = OwnerEvidence()
    try:
        case.setUp()
        case.finish()
        server.config, server.policy = case.path, case.policy_path
        import goal_web
        server.owner_session = goal_web.owner_session.Session(goal_web.mobile.wake.read_config(server.config))
        connect(page, url, "任务")
        page.get_by_role("button", name="成果", exact=True).click()
        sign = page.get_by_role("button", name="确认最终验收", exact=True)
        sign.wait_for()
        assert page.get_by_text("已核实 · ", exact=False).count() == 2
        page.get_by_placeholder("写下核对结果与验收依据").fill("离线测试签收，仅临时目标")
        sign.click()
        page.get_by_text("此目标已有验收记录。").wait_for()
        assert not sign.count()
        assert page.get_by_text("查看成果", exact=False).count() == 2
        capture(page, "signed")
        store = ChannelTasks(case.db)
        step = store.get_task(case.goal)["goalContract"]["stepIds"]["a"]
        marker = store.get_task(step)["textExecution"]["autoReview"]
        path = case.root / "resource-receipts" / (marker["invocation"] + ".json")
        path.write_text(json.dumps(dict(json.loads(path.read_text()), output="changed")))
        page.get_by_role("button", name="刷新", exact=True).first.click()
        page.get_by_text("当前证据与原验收记录无法核对", exact=False).wait_for()
        assert page.get_by_text("此目标已有验收记录。").count() == 1
        assert not sign.count() and not page.get_by_text("查看成果", exact=False).count()
        assert not page.get_by_text("成果附件", exact=True).count()
        capture(page, "evidence-invalid")
    finally:
        case.doCleanups()

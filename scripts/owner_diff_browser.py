"""Mobile readback of engineering evidence and a restricted review queue."""
import json
import os
from pathlib import Path
from unittest.mock import patch

from owner_chain_browser import connect


def screenshot(page, locator, name):
    if directory := os.environ.get("GOAL_SCREEN_DIR"):
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        locator.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
        page.screenshot(path=target / (name + ".png"))


def check_diff(page, url, server, no_overflow):
    import engineering_worktree
    from test_mobile_proof import Delivery

    fixture = Delivery()
    try:
        fixture.setUp()
        for _ in range(3):
            fixture.case.tick()
        fixture.command("accept " + fixture.command("results")["token"] + " local test")
        server.config, server.policy = fixture.path, None
        import goal_web
        server.owner_session = goal_web.owner_session.Session(goal_web.mobile.wake.read_config(server.config))
        page.set_viewport_size({"width": 390, "height": 844})
        connect(page, url, "任务")

        # The fixture records a synthetic Git verification report. Only replace
        # the unrelated worktree inventory, never the diff, results or receipt checks.
        def no_worktree(path, goal, delivery, operation):
            assert (path, goal, delivery, operation) == (fixture.path, fixture.gid, fixture.delivery, "list")
            return {"exists": False, "deliveryId": delivery}

        with patch.object(engineering_worktree, "manage", side_effect=no_worktree) as inventory:
            page.get_by_role("button", name="成果", exact=True).click()
            show = page.get_by_role("button", name="查看此交付补丁差异", exact=True)
            show.click()
            content = page.get_by_text("+synthetic reviewed content", exact=True)
            content.wait_for()
            create = page.get_by_role("button", name="为此交付创建工作树", exact=True)
            create.wait_for()
            assert inventory.call_count == 1
            no_overflow(page, "工程补丁")
            screenshot(page, content, "mobile-diff")
            receipt = fixture.receipts[1]
            saved = receipt.read_bytes()
            receipt.write_text(json.dumps(dict(json.loads(saved), output="changed")))
            refresh = page.get_by_role("button", name="刷新", exact=True).first
            refresh.click()
            page.get_by_text("当前证据与原验收记录无法核对", exact=False).wait_for()
            assert not content.count() and not show.count()
            assert not page.get_by_text("成果附件", exact=True).count()
            assert not page.get_by_text("为此交付生成本地提交包", exact=True).count()
            assert not create.count()
            assert not page.get_by_text("查看成果", exact=False).count()
            assert inventory.call_count == 1
            no_overflow(page, "工程补丁证据失效")
            screenshot(page, refresh, "mobile-diff-invalid")

            # Restoring the original receipt must not resurrect the cached patch.
            receipt.write_bytes(saved)
            refresh.click()
            show.wait_for()
            page.get_by_text("成果附件", exact=True).wait_for()
            assert not content.count() and inventory.call_count == 2
            show.click()
            content.wait_for()
    finally:
        fixture.doCleanups()


def check_restricted_queue(page, url, server, no_overflow):
    from test_result_queue import Queue
    from test_result_scope import BING_CONTEXT_MARKER, FILE

    queue = Queue()
    try:
        queue.setUp()
        server.config, server.policy = queue.path, None
        import goal_web
        server.owner_session = goal_web.owner_session.Session(goal_web.mobile.wake.read_config(server.config))
        page.set_viewport_size({"width": 390, "height": 844})
        connect(page, url, "总览")
        page.get_by_text("请核对资料范围", exact=False).wait_for()
        selected = page.get_by_label("选择目标").input_value()
        page.get_by_role("button", name="进度", exact=True).click()
        assert selected and page.get_by_label("选择目标").input_value() == selected
        page.get_by_text("1. 兵部 · 需核对资料范围", exact=True).wait_for()
        page.get_by_text("2. 兵部 · 待执行", exact=True).wait_for()
        queue.check_cycles()
        page.get_by_role("button", name="刷新", exact=True).first.click()
        page.get_by_text("2. 兵部 · 文本成果已接受", exact=True).wait_for()
        page.get_by_text("1. 兵部 · 需核对资料范围", exact=True).wait_for()
        page.get_by_text("请核对资料范围", exact=False).wait_for()
        text = page.locator(".goal-controls").text_content()
        assert BING_CONTEXT_MARKER not in text and FILE not in text
        no_overflow(page, "受限资料与独立步骤")
        screenshot(page, page.get_by_text("2. 兵部 · 文本成果已接受", exact=True), "mobile-restricted-queue")
    finally:
        queue.doCleanups()

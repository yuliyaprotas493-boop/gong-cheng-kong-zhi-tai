"""E 阶段第 4 路测试夹具：用仓库既有测试夹具建立真实目标账本，并启动真实 goal_web 服务。

只用于本地验证生成式前端能读取真实 /api/goal-control 状态并回流操作；不调用任何模型，不产生费用。
启动后向 stdout 打印一行 JSON：{"port": ..., "keyFile": ..., "goalId": ...}，然后持续运行直到被终止。
加 --attention 时给步骤登记一条真实待处理事项，用于验证“需要你决定”的呈现。
"""
import json
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend" / "orca"))

import goal_web as web  # noqa: E402
import test_goal_web as fixture  # noqa: E402


def main():
    case = fixture.OwnerApi("test_owner_api_handoff_exposes_only_eligible_seats_and_preserves_authorization")
    case.setUp()
    if "--attention" in sys.argv:
        store = web.mobile.ChannelTasks(case.db)
        store.add_attention("question", "研究结果要按哪种口径整理？", task_id=case.ids["a"])
    data_dir = Path(json.loads(case.file.read_text())["dataDir"])
    key = data_dir / ".goal-web-key"
    key.write_text("stage-e-genui-fixture-" + "k" * 32)
    key.chmod(0o600)
    server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    server.auth = ("Bearer " + key.read_text()).encode()
    server.config = case.file
    server.policy = server.repository = None
    server.github_issue_policy = server.github_issue_queue = None
    server.github_check_run_policy = server.github_check_run_queue = None
    server.github_review_policy = server.github_review_queue = None
    # goal_web 只按 "/" 提供 index.html；独立页面构建产物名为 stage-e-genui.html，这里复制为 index.html 以便同源打开。
    dist = HERE.parent / "dist-stage-e-genui"
    if (dist / "stage-e-genui.html").is_file():
        (dist / "index.html").write_bytes((dist / "stage-e-genui.html").read_bytes())
    server.dist = dist
    print(json.dumps({"port": server.server_port, "keyFile": str(key), "goalId": case.id}), flush=True)
    try:
        server.serve_forever()
    finally:
        tempfile  # keep import referenced
        threading  # keep import referenced


if __name__ == "__main__":
    main()

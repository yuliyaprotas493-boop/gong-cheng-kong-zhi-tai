#!/usr/bin/env python3
"""Stage F · 用现有真实模型内核承担工作台自身后端性能/8GB 长稳改进项目（dogfooding 驱动）。

- 进程 A：新建目标，绑定真实 D 权威目标夹具，启用动态检查点图，隔离候选区放入真实后端源码副本与确定性测量脚本；
  模型自主声明并写入第一个检查点后，宿主在该检查点干净停下（checkpoint pause），进程 A 退出。
- 进程 B：全新 OS 进程，只凭磁盘状态 resume，从模型自己声明的检查点图继续，直到确定性提交门。
- 记录 token、耗时、阶段检查点、会话接手、证据进展、D 回执一致性。费用未知记 unknown。
用法：python3 scripts/stage-f-real-project-run.py <run_dir> <seed_repo_dir>
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "backend" / "orca"))

MAX_STEPS_TOTAL = 48

GOAL = """你是工作台自身后端性能与 8GB 单机长期运行稳定性改进项目的执行者。候选工作区就是本仓库后端源码的真实副本
（backend/、scripts/、bots/ 等；backend/core-rust/target/release/console-core 为已构建的 Rust 核心）。

任务：调查并改进常驻后端的三类真实热点，优先 backend/orca/snapshot_loop.py 常驻快照循环及其调用的
backend/orca/context_guard.py、backend/orca/snapshot_runtime.py、backend/hud/publish_web.py：
1. 重复进程启动（每轮重复派生的子进程、失败后每轮重试的探测进程）；
2. 常驻扫描（每轮重复的文件读取/目录列举）；
3. 日志开销（每轮重复写入且无上限增长的日志）。

确定性测量命令（在候选区根目录运行，建议 timeout_sec=60）：
  python3 scripts/stage-f-backend-perf-measure.py --cycles 4 --label candidate
它在隔离临时目录真实运行 snapshot_loop.py --once 多轮，输出每轮子进程派生数、后代派生总数、opencode 探测次数、
open/listdir 次数、context-log.jsonl 每轮新增字节、耗时与峰值 RSS。先测量修改前基线，修改后再测，比较稳态均值。

硬约束：
- 不得改变对外可观察行为与数据语义：失败仍须如实标记（不得把失败伪装成成功），缓存/退避必须有上限且在条件变化时能恢复；
- 旧的超长文件只能缩小或保持大小，不能增长；不要修改 src/ 前端；
- 修改后运行相关既有测试自查，例如：cd backend/orca && python3 -m unittest test_snapshot_runtime test_snapshot_stream
  以及任何与你修改文件相关的既有测试。

计划与检查点由你自主决定：宿主不预设阶段名称、顺序或流水线。用 checkpoint_phase 声明你自己的阶段/分支
（action=declare，可用 depends_on 表达分支或并行），记录证据（action=record），必要时重新打开（action=reopen）。
记录不等于验证：证据文件存在不代表验收通过，验证状态只由宿主的真实验收检查写入。
如果进程在检查点之间中断，接手后根据磁盘上的检查点图与候选区现状继续，不要重做已记录且未重新打开的工作。
上下文只保留上一轮工具的完整结果，旧的文件正文不会留在上下文里；调查中得到的结论请及时写入 audit-report.md 等工作笔记，
避免反复重读同一段内容。

必须交付三份成果文件（写在候选区根目录）：
(a) audit-report.md：根因审计报告，逐项列出真实热点、文件与函数位置、测量证据；
(b) patch-summary.md：实际做出的最小后端代码修改说明（改了哪些文件、为什么安全）；若判断某热点不宜安全修改，如实说明原因；
(c) verification-evidence.md：修改前后测量结果对照、运行过的测试及结果。
可用 checkpoint_phase(action=deliverable, deliverable=..., status=...) 记录成果状态。
全部完成后调用 finish(summary, deliverables=[三份成果文件以及你修改过的后端文件路径])。"""

REQS = [
    {"id": "deliverable:audit-report.md", "description": "交付根因审计报告 audit-report.md", "kind": "file_exists",
     "checkSpec": {"path": "audit-report.md"}, "source": "explicit"},
    {"id": "deliverable:patch-summary.md", "description": "交付修改说明 patch-summary.md", "kind": "file_exists",
     "checkSpec": {"path": "patch-summary.md"}, "source": "explicit"},
    {"id": "deliverable:verification-evidence.md", "description": "交付验证证据 verification-evidence.md",
     "kind": "file_exists", "checkSpec": {"path": "verification-evidence.md"}, "source": "explicit"},
    {"id": "measure-runs", "description": "确定性测量脚本可在候选区成功运行", "kind": "command_exit_zero",
     "checkSpec": {"command": "python3 scripts/stage-f-backend-perf-measure.py --cycles 2 --label acceptance",
                   "timeoutSec": 60}, "source": "explicit"},
    {"id": "snapshot-runtime-tests", "description": "snapshot_runtime / snapshot_stream 既有测试通过",
     "kind": "command_exit_zero",
     "checkSpec": {"command": "cd backend/orca && python3 -m unittest test_snapshot_runtime test_snapshot_stream",
                   "timeoutSec": 60}, "source": "explicit"},
]


def setup_env(run_dir: Path) -> Path:
    os.environ["GENAI_SPANS_DB"] = str(run_dir / "genai-spans.sqlite3")
    os.environ["CONSOLE_DATA_DIR"] = str(run_dir / "console")
    rfile = run_dir / "route.json"
    if not rfile.exists():
        rfile.write_text(json.dumps({"sources": [{
            "id": "openai-next-stage-f", "adapter": "openai-compatible", "baseUrl": "https://api.openai-next.com/v1",
            "model": "deepseek-v4.1-flash-1214", "apiKeyEnv": "STAGE_E_TEST_API_KEY",
            "funding": "user_authorized_test", "maxTokens": 8192, "thinkingPolicy": "disabled",
            "timeoutSec": 180}]}), encoding="utf-8")
    os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(rfile)
    return rfile


_CASE = None


def d_goal(run_dir: Path):
    """真实 D 权威目标夹具。授权摘要与夹具目录绑定，因此由父驱动进程持有夹具，子进程经 dgoal.json 读取同一路径。"""
    global _CASE
    info = run_dir / "dgoal.json"
    if info.exists():
        return json.loads(info.read_text())
    import test_mobile_goal as fixture
    _CASE = fixture.MobileTests("test_owner_cancel_is_revision_bound_branch_wide_and_audited")
    _CASE.setUp()
    d = {"id": _CASE.id, "config": str(_CASE.file)}
    info.write_text(json.dumps(d))
    return d


def phase_a(run_dir: Path, seed: Path) -> None:
    setup_env(run_dir)
    from stage_e import env_state
    from stage_e.orchestrator import Workbench
    dg = d_goal(run_dir)
    orig = env_state.init_candidate

    def seeded(gdir, gid, seed_files=None):
        committed = Path(gdir) / "files" / "work" / gid
        committed.mkdir(parents=True, exist_ok=True)
        shutil.copytree(seed, committed, dirs_exist_ok=True, symlinks=True)
        return orig(gdir, gid, seed_files)

    env_state.init_candidate = seeded
    os.environ["STAGE_F_PHASE_CHECKPOINT"] = "1"
    os.environ["STAGE_F_PHASE_DELIVERABLES"] = "audit-report.md,patch-summary.md,verification-evidence.md"
    os.environ["STAGE_F_PAUSE_AT_CHECKPOINT"] = "1"
    wb = Workbench(run_dir / "ws")
    wb.authority_config = dg["config"]
    t0 = time.monotonic()
    v = wb.submit(GOAL, d_goal_id=dg["id"], execution_mode="environment", max_steps=MAX_STEPS_TOTAL,
                  acceptance_requirements=REQS)
    gid = v["id"]
    (run_dir / "gid.txt").write_text(gid)
    m = wb.meta(gid)
    json.dump({"pid": os.getpid(), "goalId": gid, "status": m["status"], "steps": len(m.get("envSteps") or []),
               "wallSec": round(time.monotonic() - t0, 1), "phaseBoundaryPause": m.get("phaseBoundaryPause")},
              open(run_dir / "phase-a.json", "w"), ensure_ascii=False, indent=1)


def phase_b(run_dir: Path) -> None:
    setup_env(run_dir)
    from stage_e import phase_state
    from stage_e.env_loop import resume_environment_goal
    from stage_e.orchestrator import Workbench
    dg = d_goal(run_dir)
    os.environ.pop("STAGE_F_PAUSE_AT_CHECKPOINT", None)
    gid = (run_dir / "gid.txt").read_text().strip()
    wb = Workbench(run_dir / "ws")
    wb.authority_config = dg["config"]
    gdir = wb.gdir(gid)
    before = phase_state.load(gdir)
    cand_before = phase_state.candidate_hash(gdir / "candidate")
    m = wb.meta(gid)
    steps_before = len(m.get("envSteps") or [])
    t0 = time.monotonic()
    resume_environment_goal(wb, gid)
    wall = time.monotonic() - t0
    m = wb.meta(gid)
    json.dump({"pid": os.getpid(), "session": wb.session, "status": m["status"], "stepsBefore": steps_before,
               "stepsAfter": len(m.get("envSteps") or []), "wallSec": round(wall, 1),
               "checkpointBeforeResume": before, "candidateHashBeforeResume": cand_before},
              open(run_dir / "phase-b.json", "w"), ensure_ascii=False, indent=1)


def main() -> None:
    if sys.argv[1] == "--phase-a":
        return phase_a(Path(sys.argv[2]), Path(sys.argv[3]))
    if sys.argv[1] == "--phase-b":
        return phase_b(Path(sys.argv[2]))
    run_dir, seed = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    d_goal(run_dir)  # 父驱动进程持有 D 权威夹具，跨子进程保持可读
    t0 = time.monotonic()
    a = subprocess.run([sys.executable, __file__, "--phase-a", str(run_dir), str(seed)], cwd=str(REPO))
    a_info = json.loads((run_dir / "phase-a.json").read_text()) if (run_dir / "phase-a.json").exists() else {}
    print("phase A:", a.returncode, a_info, flush=True)
    b = subprocess.run([sys.executable, __file__, "--phase-b", str(run_dir)], cwd=str(REPO))
    b_info = json.loads((run_dir / "phase-b.json").read_text()) if (run_dir / "phase-b.json").exists() else {}
    print("phase B:", b.returncode, {k: b_info.get(k) for k in ("pid", "status", "stepsBefore", "stepsAfter", "wallSec")},
          flush=True)
    print("total wall", round(time.monotonic() - t0, 1))
    if _CASE is not None:
        _CASE.doCleanups()


if __name__ == "__main__":
    main()

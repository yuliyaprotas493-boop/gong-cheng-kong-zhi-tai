"""Stage E Round 7 · 状态增量工作记忆（State-Delta Working Memory，控制与数据分离）。

不再把每一轮完整的工具调用（含整份 write_file 源码）与完整工具结果追加进不断增长的 messages 并每步重发全部历史。
每一步只发送一份紧凑、确定性的「下一步」载荷：
  1. 精简系统提示（允许简单任务第 1 轮直接 finish / 纯文字作答，不碰沙箱）；
  2. 当前候选工作区状态快照：stateVersion、紧凑文件清单（路径/行数/sha256 前缀）、相对基线的 candidateDiff、D 权威修订通知；
  3. 旧步骤的滚动动作日志（每步一行：步号、工具、目标、exitCode/ok、落盘引用），绝不重发旧文件正文或旧 stdout/stderr；
  4. 仅最近一轮工具调用的完整精确结果（大 stdout/stderr 已落盘，只给头尾诊断摘录 + 日志路径引用）。
大块中间数据全部留在本地（candidate/ 与 env-logs/），模型可随时用 read_file 按行切片读取任意文件或日志。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import env_state

HISTORY_MODE = "state_delta"
INTERNAL_LOG_DIR = ".stage_e_logs"
LARGE_OUTPUT_CHARS = 1500
EXCERPT_HEAD = 600
EXCERPT_TAIL = 900
MAX_MANIFEST_FILES = 40
MAX_ROLLING_LINES = 24
MAX_LINE_CHARS = 220
MAX_ASSISTANT_NOTE = 600
MAX_ARG_CHARS = 160

ENV_SYSTEM_PROMPT = """你是在真实受控沙箱环境中工作的资深工程师，工作目录为隔离候选工作区 candidate/。
工具：list_files / read_file（按行切片读 candidate/ 文件或 env-logs/、.stage_e_logs/ 日志）；write_file / patch_file（写入或精确修补）；run_sandbox（无网 bwrap 内运行命令与测试，完整输出落盘）；spawn_helper（仅在确需独立复核时使用）；finish(summary, deliverables, ui?)。

上下文说明：每一步你只收到「当前状态快照 + 旧步骤一行式动作日志 + 上一轮工具的完整结果」，不会重发完整历史。旧的文件内容与旧输出都在磁盘上，需要时用 read_file 读取对应路径或日志切片。

原则：
1. 简单任务直接作答：若目标只需文字回答、无需文件交付或本地计算，第 1 轮直接调用 finish(summary=完整答案, deliverables=[]) 或直接用纯文字回答，不要调用沙箱。
2. 复杂任务充分求解：先看已有文件，再写/修补实现；可在同一轮批量调用 write_file 与 run_sandbox 验证；根据真实 exitCode 与诊断修复，直到逐字满足目标的全部要求后再 finish。
3. 控制与数据分离：大文件只读小样本看结构，写脚本在 run_sandbox 本地全量计算与核对。
"""


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def head_tail(text: str, ref: str | None) -> tuple[str, bool]:
    """超过 LARGE_OUTPUT_CHARS 时返回头部+尾部诊断摘录并附日志引用。"""
    if len(text) <= LARGE_OUTPUT_CHARS:
        return text, False
    omitted = len(text) - EXCERPT_HEAD - EXCERPT_TAIL
    where = f"完整输出见 {ref}，可用 read_file 按行切片读取" if ref else "完整输出已落盘"
    return (text[:EXCERPT_HEAD] + f"\n...[省略中间 {omitted} 字符；{where}]...\n" + text[-EXCERPT_TAIL:]), True


def manifest_lines(candidate_dir: Path) -> list[str]:
    snap = env_state.snapshot_dir(candidate_dir)
    items = [(rel, info) for rel, info in sorted(snap.items()) if not rel.startswith(INTERNAL_LOG_DIR + "/")]
    if not items:
        return ["文件清单：空（0 个文件）"]
    lines = [f"文件清单（{len(items)} 个；格式 路径 | 行数 | sha256前缀）："]
    for rel, info in items[:MAX_MANIFEST_FILES]:
        lines.append(f"- {rel} | {info.get('lines', 0)} | {str(info.get('sha256', ''))[:12]}")
    if len(items) > MAX_MANIFEST_FILES:
        lines.append(f"...（其余 {len(items) - MAX_MANIFEST_FILES} 个文件可用 list_files 查看）")
    return lines


def diff_line(diff: dict | None) -> str:
    diff = diff or {}
    def names(key: str) -> str:
        xs = [str(i.get("path")) for i in diff.get(key) or []]
        return ", ".join(xs[:12]) + (" …" if len(xs) > 12 else "") if xs else "无"
    return (f"相对基线 candidateDiff：新增 [{names('created')}]；修改 [{names('modified')}]；"
            f"删除 [{names('deleted')}]")


def action_target(name: str, args: dict) -> str:
    if not isinstance(args, dict):
        return ""
    if name == "run_sandbox":
        return _clip(args.get("command", ""), 80)
    if name == "spawn_helper":
        return _clip(args.get("role", ""), 40)
    return _clip(args.get("path") or args.get("subdir") or "", 80)


def action_line(entry: dict) -> str:
    bits = [f"#{entry.get('step')}", str(entry.get("tool"))]
    if entry.get("target"):
        bits.append(str(entry["target"]))
    bits.append("ok" if entry.get("ok") else "FAILED")
    if entry.get("exitCode") is not None:
        bits.append(f"exit={entry['exitCode']}")
    if entry.get("ref"):
        bits.append(f"ref={entry['ref']}")
    if entry.get("error"):
        bits.append("err=" + _clip(entry["error"], 80))
    return _clip(" ".join(bits), MAX_LINE_CHARS)


def result_ref(name: str, out: dict) -> str | None:
    if not isinstance(out, dict):
        return None
    if name in ("write_file", "patch_file") and out.get("ok"):
        return str(out.get("path"))
    if name == "run_sandbox":
        return str(out.get("stderrLog") if (out.get("stderr") and not out.get("ok")) else out.get("stdoutLog") or "") or None
    if name == "read_file" and out.get("ok"):
        return str(out.get("path"))
    return None


def render_latest(latest: dict | None) -> list[str]:
    if not latest:
        return []
    lines = [f"【上一轮（第 {latest.get('step')} 步）的完整结果】"]
    note = str(latest.get("assistantText") or "").strip()
    if note:
        lines.append("你上一轮的说明：" + (note if len(note) <= MAX_ASSISTANT_NOTE else note[:MAX_ASSISTANT_NOTE] + "…"))
    for call in latest.get("calls") or []:
        lines.append(f"- 调用 {call.get('tool')}({call.get('argsBrief', '')}) 结果：")
        lines.append(str(call.get("result", "")))
    for extra in latest.get("notices") or []:
        lines.append(str(extra))
    return lines


def build_messages(*, goal_text: str, candidate_dir: Path, state_version: int, candidate_diff: dict | None,
                   revisions: list[dict], journal: list[dict], latest: dict | None, step: int,
                   max_steps: int, acceptance_pin: str | None = None,
                   phase_note: str | None = None, working_state: str | None = None) -> list[dict]:
    """构造本步发送给模型的紧凑消息（system + 单个 user），与历史长度无关地保持有界。"""
    parts = [f"目标：\n{goal_text}", "",
             f"【当前状态快照】stateVersion={state_version}；当前为第 {step} 步，总步数上限 {max_steps}，剩余 {max_steps - step + 1} 步。"]
    if step <= 1 or not working_state:
        parts += manifest_lines(candidate_dir)
    else:
        parts.append("文件清单未重发；需要时调用 list_files 按需查看。")
    parts.append(diff_line(candidate_diff))
    if working_state:
        parts.append(str(working_state))
    if phase_note:
        parts.append(str(phase_note))
    for rev in revisions or []:
        pr = rev.get("planRevision")
        seg = [f"[D 阶段权威目标修订 planRevision={pr}]"]
        if rev.get("objective"):
            seg.append("修订后目标: " + str(rev["objective"]))
        if rev.get("boundaries"):
            seg.append("边界约束: " + json.dumps(rev["boundaries"], ensure_ascii=False))
        if rev.get("acceptance"):
            seg.append("验收条件: " + json.dumps(rev["acceptance"], ensure_ascii=False))
        if rev.get("evidence"):
            seg.append("修订依据: " + "; ".join(str(e) for e in rev["evidence"]))
        seg.append("请按最新权威修订调整候选实现并重新验证后再调用 finish。")
        parts.append("\n".join(seg))
    if journal and not working_state:
        parts.append("")
        parts.append("【旧步骤动作日志（每步一行；详情在磁盘引用中）】")
        shown = journal[-MAX_ROLLING_LINES:]
        if len(journal) > len(shown):
            parts.append(f"...（更早 {len(journal) - len(shown)} 条已省略，产物与日志仍在磁盘）")
        parts += [action_line(e) for e in shown]
    elif journal:
        recent = journal[-4:]
        parts.append("近期动作（仅最近 %d 条，更早动作已折叠进结构化工作状态）: " % len(recent)
                     + " | ".join(action_line(e) for e in recent))
    if acceptance_pin:
        # 最近一次贯穿式验收的逐项结论：失败证据在修复前一直钉在工作状态摘要中，不会被旧步骤日志折叠掉。
        parts.append("")
        parts.append("【最近一次自动验收结论（钉住，直到候选内容变化并重新验收）】")
        parts.append(str(acceptance_pin))
    latest_lines = render_latest(latest)
    if latest_lines:
        parts.append("")
        parts += latest_lines
    return [{"role": "system", "content": ENV_SYSTEM_PROMPT},
            {"role": "user", "content": "\n".join(parts)}]


def messages_chars(messages: list[dict]) -> int:
    return len(json.dumps(messages, ensure_ascii=False))


def args_brief(name: str, args: dict) -> str:
    """最近一轮调用参数的简短回显：写入内容不回显，只给路径与长度。"""
    if not isinstance(args, dict):
        return ""
    if name == "write_file":
        return f"path={args.get('path')}, content=<{len(str(args.get('content') or ''))} chars>"
    if name == "patch_file":
        return (f"path={args.get('path')}, old_text=<{len(str(args.get('old_text') or ''))} chars>, "
                f"new_text=<{len(str(args.get('new_text') or ''))} chars>")
    return _clip(json.dumps(args, ensure_ascii=False), MAX_ARG_CHARS)


def stash_internal_logs(candidate_dir: Path) -> Path | None:
    """把 candidate/.stage_e_logs 暂时移到 gdir/.stage_e_logs_stash，使候选差异/提交/清单不受内部日志影响。"""
    src = candidate_dir / INTERNAL_LOG_DIR
    if not src.is_dir():
        return None
    stash = candidate_dir.parent / (INTERNAL_LOG_DIR + "_stash")
    if stash.exists():
        shutil.rmtree(stash)
    shutil.move(str(src), str(stash))
    return stash


def restore_internal_logs(candidate_dir: Path, stash: Path | None) -> None:
    if stash is not None and stash.exists():
        dst = candidate_dir / INTERNAL_LOG_DIR
        if dst.exists():
            shutil.rmtree(dst)
        shutil.move(str(stash), str(dst))


def candidate_diff(gdir: Path, candidate_dir: Path, base_manifest: dict) -> dict:
    stash = stash_internal_logs(candidate_dir)
    try:
        return env_state.compute_diff(base_manifest, candidate_dir)
    finally:
        restore_internal_logs(candidate_dir, stash)


def load_memory(gdir: Path) -> dict:
    mem = _read_json(gdir / "env-memory.json", None)
    if isinstance(mem, dict):
        return mem
    return {"historyMode": HISTORY_MODE, "journal": [], "latest": None, "naiveMessages": []}


def naive_chars(naive: list[dict], base_len: int) -> int:
    """旧版全量历史重放的载荷大小：system+初始 user 之后的历史按原始 assistant tool_calls 与完整工具结果累计。"""
    return base_len + sum(len(json.dumps(x, ensure_ascii=False)) + 2 for x in naive)


def full_naive_result(candidate_dir: Path, out: dict) -> dict:
    """旧版重放会把（截断前的）完整输出留在历史里；这里用落盘日志还原完整 stdout/stderr 作为朴素基线。"""
    full = dict(out) if isinstance(out, dict) else {"value": out}
    for key, log_key in (("stdout", "stdoutLog"), ("stderr", "stderrLog")):
        ref = full.get(log_key)
        if ref:
            p = candidate_dir / str(ref)
            if not p.is_file():
                p = candidate_dir.parent / (INTERNAL_LOG_DIR + "_stash") / Path(str(ref)).name
            if p.is_file():
                full[key] = p.read_text("utf-8", errors="replace")
    return full


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return default

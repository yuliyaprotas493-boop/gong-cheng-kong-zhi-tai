"""Stage E Round 6 · 一次定义、共同使用的受控通用能力（Host-Defined Capabilities）。

所有能力由可信宿主定义一次并严格约束：
- list_files / read_file / write_file / patch_file：路径牢笼限定在 candidate/。
- run_sandbox：通过 gen-runtime/1 在真实 bwrap（无网络）中执行，完整日志落盘到 env-logs/，
  返回截断尾部与日志引用，实现控制与数据分离。
- spawn_helper：仅当模型显式需要独立复核或子任务时按需调用，同样受 D 权威闸门与调用上限约束。
- finish：提交候选成果，并在同一表达里携带可选 stage-e.genui/1 界面意图（0 额外 GenUI 调用）。
"""
from __future__ import annotations

import json
import textwrap
from pathlib import Path

from . import env_state, execution
from .env_llm import chat_tools

SANDBOX_WRAPPER = (
    "import subprocess, sys\n"
    "r = subprocess.run(sys.argv[1], shell=True)\n"
    "sys.exit(r.returncode)\n"
)

TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List files in the candidate workspace with byte sizes and line counts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "subdir": {"type": "string", "description": "Optional relative subdirectory inside candidate workspace."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a bounded 1-indexed line slice of a file in candidate/ or env-logs/. Use small slices for large datasets.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative file path in candidate/ or env-logs/<file>."},
                    "offset": {"type": "integer", "description": "1-indexed starting line number (default 1)."},
                    "limit": {"type": "integer", "description": "Number of lines to read (default 120, max 400)."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a UTF-8 text file in the candidate workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path inside candidate workspace."},
                    "content": {"type": "string", "description": "Complete UTF-8 file content."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "patch_file",
            "description": "Surgically replace an exact substring in an existing file in the candidate workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path inside candidate workspace."},
                    "old_text": {"type": "string", "description": "Exact existing text to replace."},
                    "new_text": {"type": "string", "description": "Replacement text."},
                    "replace_all": {"type": "boolean", "description": "Replace all occurrences (default false)."},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_sandbox",
            "description": "Execute a shell command inside the isolated bwrap sandbox (no network) with cwd=candidate/. Full stdout/stderr are saved to env-logs/.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to run (e.g. 'python3 chain_tool.py ...' or 'python3 -m unittest')."},
                    "timeout_sec": {"type": "integer", "description": "Timeout in seconds (default 30, max 60)."},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spawn_helper",
            "description": "Optional: spawn a focused single-turn helper for independent code/spec review or sub-analysis. Only use when genuinely needed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "role": {"type": "string", "description": "Short role name, e.g. 'reviewer' or 'analyst'."},
                    "prompt": {"type": "string", "description": "Concise task/question for the helper."},
                },
                "required": ["role", "prompt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": "Finish the goal and submit candidate deliverables to the deterministic commit gate. Optionally include a stage-e.genui/1 ui intent in the same call.",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "description": "Concise factual summary of what was built and verified."},
                    "deliverables": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Relative paths of deliverable files in candidate/ (empty array for pure text answers).",
                    },
                    "ui": {
                        "type": "object",
                        "description": "Optional stage-e.genui/1 UI declaration object (with protocol/tree) or null.",
                    },
                },
                "required": ["summary", "deliverables"],
            },
        },
    },
]


def _tail(text: str, ref: str | None = None) -> tuple[str, bool]:
    """Round 7：>1500 字符的输出只返回头部+尾部诊断摘录与日志引用（完整输出已落盘）。"""
    from .env_context import head_tail
    return head_tail(text, ref)


def mirror_internal_log(candidate_dir: Path, name: str, text: str) -> str:
    """完整日志同步镜像到 candidate/.stage_e_logs/（计算差异/提交前由 env_loop 暂时移出，避免污染候选差异）。"""
    from .env_context import INTERNAL_LOG_DIR
    d = candidate_dir / INTERNAL_LOG_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(text, encoding="utf-8")
    return f"{INTERNAL_LOG_DIR}/{name}"


def run_in_bwrap(candidate_dir: Path, state_dir: Path, logs_dir: Path, invocation_id: str,
                 command: str, timeout_sec: int = 30) -> tuple[dict, dict]:
    timeout_ms = max(2000, min(int(timeout_sec or 30), 60) * 1000)
    run = {
        "capabilityId": "cmd.python3",
        "input": {"args": ["-c", SANDBOX_WRAPPER, str(command)]},
        "timeoutMs": timeout_ms,
        "memoryMb": 512,
        "outputs": [],
    }
    receipt = execution.invoke(invocation_id, run, candidate_dir, state_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)
    stdout_full = receipt.get("stdout") or ""
    stderr_full = receipt.get("stderr") or ""
    out_log = logs_dir / f"{invocation_id}.stdout.txt"
    err_log = logs_dir / f"{invocation_id}.stderr.txt"
    out_log.write_text(stdout_full, encoding="utf-8")
    err_log.write_text(stderr_full, encoding="utf-8")
    out_ref = mirror_internal_log(candidate_dir, out_log.name, stdout_full)
    err_ref = mirror_internal_log(candidate_dir, err_log.name, stderr_full)
    out_tail, out_trunc = _tail(stdout_full, out_ref)
    err_tail, err_trunc = _tail(stderr_full, err_ref)
    summary = execution.summarize(receipt)
    tool_result = {
        "ok": receipt.get("status") == "succeeded" and receipt.get("exitCode") in (0, None),
        "status": receipt.get("status"),
        "exitCode": receipt.get("exitCode"),
        "sandbox": receipt.get("sandbox"),
        "durationMs": receipt.get("durationMs"),
        "stdout": out_tail,
        "stderr": err_tail,
        "stdoutTruncated": out_trunc,
        "stderrTruncated": err_trunc,
        "stdoutLog": out_ref,
        "stderrLog": err_ref,
        "stdoutChars": len(stdout_full),
        "stderrChars": len(stderr_full),
    }
    return tool_result, summary


def run_helper(route: dict, goal_id: str, role: str, prompt: str, attempt: int) -> dict:
    sys_msg = textwrap.dedent(f"""
        You are an independent {role} helper assisting a primary engineer.
        Be concise, concrete, and point out exact bugs, edge cases, or missing requirements.
    """).strip()
    res = chat_tools(
        route,
        [{"role": "system", "content": sys_msg}, {"role": "user", "content": str(prompt)[:8000]}],
        tools=None,
        kind=f"env_helper:{role}",
        goal_id=goal_id,
        attempt=attempt,
    )
    return {"ok": True, "role": role, "response": (res.get("content") or "")[:4000],
            "usage": res.get("usage"), "elapsedMs": res.get("elapsedMs")}


def execute_tool(name: str, args: dict, *, candidate_dir: Path, state_dir: Path, logs_dir: Path,
                 invocation_id: str, route: dict, goal_id: str, attempt: int) -> tuple[dict, dict | None, bool]:
    """返回 (tool_result_dict, optional_runtime_receipt_summary, is_mutating)。"""
    try:
        if name == "list_files":
            return _without_internal_logs(env_state.list_files(candidate_dir, str(args.get("subdir") or ""))), None, False
        if name == "read_file":
            return env_state.read_file_slice(
                candidate_dir, logs_dir, str(args.get("path") or ""),
                int(args.get("offset") or 1), int(args.get("limit") or 120),
            ), None, False
        if name == "write_file":
            return _receipt(env_state.write_candidate_file(
                candidate_dir, str(args.get("path") or ""), str(args.get("content") or ""),
            )), None, True
        if name == "patch_file":
            return _receipt(env_state.patch_candidate_file(
                candidate_dir, str(args.get("path") or ""),
                str(args.get("old_text") or ""), str(args.get("new_text") or ""),
                bool(args.get("replace_all", False)),
            )), None, True
        if name == "run_sandbox":
            res, summary = run_in_bwrap(
                candidate_dir, state_dir, logs_dir, invocation_id,
                str(args.get("command") or ""), int(args.get("timeout_sec") or 30),
            )
            return res, summary, True
        if name == "spawn_helper":
            res = run_helper(route, goal_id, str(args.get("role") or "reviewer"),
                             str(args.get("prompt") or ""), attempt)
            return res, None, False
        return {"ok": False, "error": f"未知工具: {name}"}, None, False
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}, None, False


def _receipt(res: dict) -> dict:
    """写入/修补回执：只含路径、字节、行数与 sha256 前缀，绝不回显写入内容。"""
    if isinstance(res, dict) and "sha256" in res:
        res = dict(res)
        res["sha256Prefix"] = str(res.pop("sha256"))[:12]
    return res


def _without_internal_logs(listing: dict) -> dict:
    """list_files 不把内部日志镜像 .stage_e_logs/ 当作工作区文件列出（日志仍可按引用路径 read_file）。"""
    from .env_context import INTERNAL_LOG_DIR
    files = listing.get("files") or []
    kept = [f for f in files if not str(f.get("path", "")).startswith(INTERNAL_LOG_DIR + "/")]
    if len(kept) != len(files):
        listing = dict(listing, files=kept, total=max(0, int(listing.get("total") or 0) - (len(files) - len(kept))))
    return listing


def compact_tool_result(obj: dict) -> str:
    s = json.dumps(obj, ensure_ascii=False)
    return s if len(s) <= 18000 else s[:18000] + "...[truncated]"

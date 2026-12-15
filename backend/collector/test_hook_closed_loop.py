#!/usr/bin/env python3
"""hook 审批全闭环实测 (2026-12-14): 模拟 payload, 不装全局 hook.
每案: 起 hook_receiver(claude-code) 喂 PermissionRequest payload
  -> pending/<id>.json 落卡 -> collector 跑一轮, waitingForYou 须含该卡
  -> 写 decisions/<id>.json -> receiver stdout 回写决策 -> pending 消失/done 归档
  -> 清理 done+decisions 测试件.
案: allow / deny(带 message) / answer(selected+custom) / timeout无决策(hold=1,无输出)
    / qoder AskUserQuestion unanswerable(不拦截,无卡无输出)
证据落 hook-closed-loop-evidence.json; collector 中间输出走临时文件, 不污染 sessions-live.json.
"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
INBOX = Path(os.environ.get("CONSOLE_HOOK_INBOX", DATA / "hook-inbox"))
PY = sys.executable

CASES = [
    {"name": "allow", "agent": "claude-code", "hold": "30",
     "payload": {"hook_event_name": "PermissionRequest", "session_id": "bridge-test-allow",
                 "cwd": "/tmp", "tool_name": "Bash",
                 "tool_input": {"command": "echo hook-closed-loop-allow"}},
     "decision": {"kind": "allow"},
     "expect": lambda d: d == {"behavior": "allow"}},
    {"name": "deny", "agent": "claude-code", "hold": "30",
     "payload": {"hook_event_name": "PermissionRequest", "session_id": "bridge-test-deny",
                 "cwd": "/tmp", "tool_name": "Bash",
                 "tool_input": {"command": "echo hook-closed-loop-deny"}},
     "decision": {"kind": "deny", "message": "先别跑, 等我确认"},
     "expect": lambda d: d.get("behavior") == "deny" and "先别跑, 等我确认" in d.get("message", "")},
    {"name": "answer", "agent": "claude-code", "hold": "30",
     "payload": {"hook_event_name": "PermissionRequest", "session_id": "bridge-test-answer",
                 "cwd": "/tmp", "tool_name": "AskUserQuestion",
                 "tool_input": {"questions": [{"question": "选哪个?",
                                               "options": [{"label": "A"}, {"label": "B"}]}]}},
     "decision": {"kind": "answer",
                  "answers": {"选哪个?": {"selected": ["A"], "custom": "补充说明"}}},
     "expect": lambda d: d.get("behavior") == "allow"
     and d.get("updatedInput", {}).get("answers") == {"选哪个?": "A, 补充说明"}},
    {"name": "timeout-leave", "agent": "claude-code", "hold": "1",
     "payload": {"hook_event_name": "PermissionRequest", "session_id": "bridge-test-timeout",
                 "cwd": "/tmp", "tool_name": "Bash",
                 "tool_input": {"command": "echo hook-closed-loop-timeout"}},
     "decision": None,  # 不写决策: 超时无输出, 交回原客户端
     "expect": lambda d: d is None},
    {"name": "qoder-unanswerable", "agent": "qoder", "hold": "5",
     "payload": {"hook_event_name": "PermissionRequest", "session_id": "bridge-test-qoder",
                 "cwd": "/tmp", "tool_name": "AskUserQuestion",
                 "tool_input": {"questions": [{"question": "选哪个?"}]}},
     "decision": None, "no_card": True,
     "expect": lambda d: d is None},
]


def pending_ids():
    d = INBOX / "pending"
    return {p.stem for p in d.glob("*.json")} if d.exists() else set()


def run_collector():
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
        out = tf.name
    t0 = time.time()
    p = subprocess.run([PY, str(HERE / "collector.py"), "--out", out],
                       capture_output=True, text=True, timeout=120)
    data = json.load(open(out))
    os.unlink(out)
    return data, round(time.time() - t0, 1), p.stdout.strip()


def run_case(case):
    ev = {"case": case["name"], "agent": case["agent"]}
    before = pending_ids()
    env = {**os.environ, "CONSOLE_HOOK_HOLD_SEC": case["hold"]}
    proc = subprocess.Popen([PY, str(HERE / "hook_receiver.py"), case["agent"]],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env)
    proc.stdin.write(json.dumps(case["payload"], ensure_ascii=False))
    proc.stdin.close()
    proc.stdin = None  # 否则 communicate() 再 flush 已关 stdin 报错
    # 等 pending 卡出现 (unanswerable 案应直接退出无卡)
    card_id = None
    deadline = time.time() + 10
    while time.time() < deadline:
        new = pending_ids() - before
        if new:
            card_id = sorted(new)[0]
            break
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    ev["card_id"] = card_id
    if case.get("no_card"):
        ev["card_absent_as_expected"] = card_id is None
    if card_id:
        card = json.loads((INBOX / "pending" / f"{card_id}.json").read_text())
        ev["card"] = {k: card.get(k) for k in
                      ("kind", "agent", "sessionId", "toolName", "summary", "answerable")}
        data, sec, line = run_collector()
        hits = [c for c in data["waitingForYou"] if c.get("id") == card_id]
        ev["collector"] = {"sec": sec, "line": line,
                           "waiting_total": len(data["waitingForYou"]),
                           "card_in_waitingForYou": bool(hits),
                           "decisionFile": hits[0].get("decisionFile") if hits else None}
        if case["decision"] is not None:
            dec = INBOX / "decisions" / f"{card_id}.json"
            dec.parent.mkdir(parents=True, exist_ok=True)
            tmp = dec.with_suffix(".tmp")
            tmp.write_text(json.dumps(case["decision"], ensure_ascii=False))
            os.replace(tmp, dec)
            ev["decision_written"] = case["decision"]
    try:
        stdout, stderr = proc.communicate(timeout=40)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        ev["receiver_timeout"] = True
    ev["receiver_exit"] = proc.returncode
    ev["stdout"] = stdout.strip()
    ev["stderr"] = stderr.strip()[:200]
    decision_out = None
    if stdout.strip():
        decision_out = json.loads(stdout)["hookSpecificOutput"]["decision"]
    ev["decision_out"] = decision_out
    ev["expect_ok"] = bool(case["expect"](decision_out))
    if card_id:
        ev["pending_gone"] = not (INBOX / "pending" / f"{card_id}.json").exists()
        done_p = INBOX / "done" / f"{card_id}.json"
        ev["done_archived"] = done_p.exists()
        if done_p.exists():
            ev["done_decision"] = json.loads(done_p.read_text()).get("decision")
        # 清理测试件
        for p in (done_p, INBOX / "decisions" / f"{card_id}.json",
                  INBOX / "pending" / f"{card_id}.json"):
            p.unlink(missing_ok=True)
        ev["cleaned"] = not any(p.exists() for p in
                                (done_p, INBOX / "decisions" / f"{card_id}.json"))
    ev["ok"] = ev["expect_ok"] and proc.returncode == 0 and (
        ev.get("card_absent_as_expected", False) if case.get("no_card") else
        bool(card_id) and ev["collector"]["card_in_waitingForYou"]
        and ev["pending_gone"] and ev["done_archived"] and ev["cleaned"])
    return ev


def main():
    assert not pending_ids(), f"pending 非空, 先清: {pending_ids()}"
    results = []
    for case in CASES:
        ev = run_case(case)
        results.append(ev)
        print(f"[{'PASS' if ev['ok'] else 'FAIL'}] {ev['case']} card={ev['card_id']} "
              f"out={json.dumps(ev['decision_out'], ensure_ascii=False)}", flush=True)
    leftovers = {d: sorted(p.name for p in (INBOX / d).glob("*"))
                 for d in ("pending", "decisions", "done")}
    report = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
              "all_ok": all(r["ok"] for r in results),
              "cases": results, "inbox_leftovers_after_cleanup": leftovers,
              "global_hook_installed": False}
    DATA.mkdir(parents=True, exist_ok=True)
    out = Path(os.environ.get("HOOK_EVIDENCE_OUT", DATA / "hook-closed-loop-evidence.json"))
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({"all_ok": report["all_ok"], "leftovers": leftovers,
                      "evidence": str(out)}, ensure_ascii=False))
    return 0 if report["all_ok"] and not any(leftovers.values()) else 1


if __name__ == "__main__":
    sys.exit(main())

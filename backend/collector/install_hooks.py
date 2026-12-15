#!/usr/bin/env python3
"""把 hook_receiver 追加进各 Agent 配置 (保留 Orca 等已有 hook, 幂等, 先备份).
默认 dry-run 只打印计划; --apply 才真改. 改全局配置属持久状态, 须用户/主对话点头后跑 --apply.
Codex 装完还需在 Codex 里 Review hooks 放行新命令; Qoder/ZCode/Claude 下个会话生效.
"""
import argparse, json, shutil, time
from pathlib import Path

HOME = Path.home(); HERE = Path(__file__).resolve().parent
RECV = HERE / "hook_receiver.py"
MARK = "hook_receiver.py"
TARGETS = {  # agent: (配置文件, 布局)
    "claude-code": (HOME / ".claude/settings.json", "groups"),
    "codex": (HOME / ".codex/hooks.json", "groups"),
    "qoder": (HOME / ".qoder/settings.json", "groups"),
    "qoder-cn": (Path(os.environ.get("QODERCN_CONFIG_DIR", HOME / ".qoder-cn")) / "settings.json", "groups"),
    "zcode": (HOME / ".zcode/cli/config.json", "nested"),  # hooks.events.<Event>
}
EVENTS = ["PermissionRequest", "UserPromptSubmit", "PostToolUse", "Stop", "Notification"]

def entry(agent, event):
    return {"matcher": "", "hooks": [{"type": "command",
            "command": f"python3 {RECV} {agent}",
            "timeout": 86400 if event == "PermissionRequest" else 10}]}

def plan(agent, path, layout):
    cfg = {}
    if path.exists():
        try: cfg = json.loads(path.read_text())
        except Exception as e: return None, f"现有配置解析失败不碰: {e}"
    hooks = cfg.setdefault("hooks", {})
    container = hooks.setdefault("events", {}) if layout == "nested" else hooks
    if layout == "nested": hooks["enabled"] = True
    added = []
    for ev in EVENTS:
        groups = container.setdefault(ev, [])
        if any(MARK in json.dumps(g) for g in groups): continue
        groups.append(entry(agent, ev)); added.append(ev)
    return (cfg, added), None

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--apply", action="store_true")
    ap.add_argument("--agents", default=",".join(TARGETS))
    a = ap.parse_args()
    for agent in a.agents.split(","):
        path, layout = TARGETS[agent]
        res, err = plan(agent, path, layout)
        if err: print(agent, path, "SKIP", err); continue
        cfg, added = res
        print(agent, path, "layout", layout, "将追加事件", added or "无(已装)")
        if a.apply and added:
            if path.exists():
                bak = path.with_suffix(path.suffix + f".bak-console-{time.strftime('%Y%m%d%H%M%S')}")
                shutil.copy2(path, bak); print("  备份", bak)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
            print("  已写入")
    # Gemini: 无 PermissionRequest, BeforeTool 拦 shell/write/replace (receiver 内
    # yolo 会话只观测); timeout 毫秒, BeforeTool 须大于 hold 300s.
    gpath = HOME / ".gemini/settings.json"
    gcfg = {}
    if gpath.exists():
        try: gcfg = json.loads(gpath.read_text())
        except Exception as e: gcfg = None; print("gemini", gpath, "SKIP", e)
    if gcfg is not None:
        ghooks = gcfg.setdefault("hooks", {}); gadded = []
        for ev, tmo in (("BeforeTool", 320000), ("BeforeAgent", 10000),
                        ("AfterAgent", 10000), ("Notification", 10000)):
            groups = ghooks.setdefault(ev, [])
            if any(MARK in json.dumps(g) for g in groups): continue
            ent = {"hooks": [{"type": "command", "name": "console-approval",
                              "command": f"python3 {RECV} gemini", "timeout": tmo}]}
            if ev == "BeforeTool":
                ent = {"matcher": "run_shell_command|write_file|replace", **ent}
            groups.append(ent); gadded.append(ev)
        print("gemini", gpath, "将追加事件", gadded or "无(已装)")
        if a.apply and gadded:
            if gpath.exists():
                bak = gpath.with_suffix(gpath.suffix + f".bak-console-{time.strftime('%Y%m%d%H%M%S')}")
                shutil.copy2(gpath, bak); print("  备份", bak)
            gpath.parent.mkdir(parents=True, exist_ok=True)
            gpath.write_text(json.dumps(gcfg, ensure_ascii=False, indent=2))
            print("  已写入")
    # OpenCode: plugin 文件 (与 Orca plugin 并存), 重启 opencode 生效.
    plug_src = HERE / "console-approval-plugin.js"
    plug_dst = HOME / ".config/opencode/plugins/console-approval-plugin.js"
    same = plug_dst.exists() and plug_dst.read_bytes() == plug_src.read_bytes()
    print("opencode", plug_dst, "无(已装)" if same else "将拷入 plugin")
    if a.apply and not same:
        plug_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(plug_src, plug_dst); print("  已拷入")
    print("minimax(mcode): 无 hook 配置面, 审批走 ACP session/request_permission, 不装 hook")
    if not a.apply: print("dry-run: 未改任何文件. 真装加 --apply")

if __name__ == "__main__":
    main()

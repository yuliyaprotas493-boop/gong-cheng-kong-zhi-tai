#!/usr/bin/env python3
"""把 hook_receiver 追加进各 Agent 配置 (保留 Orca 等已有 hook, 幂等, 先备份).
默认 dry-run 只打印计划; --apply 才真改. 改全局配置属持久状态, 须用户/主对话点头后跑 --apply.
Codex 装完还需在 Codex 里 Review hooks 放行新命令; Qoder/ZCode/Claude 下个会话生效.
"""
import argparse, json, os, shutil, time
from pathlib import Path

HOME = Path.home(); HERE = Path(__file__).resolve().parent
RECV = HERE / "hook_receiver.py"
MARK = "hook_receiver.py"  # 已装判定: 配置里出现本接收器文件名即算装过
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
    print("OpenCode: 把 console-approval-plugin.js 拷到 ~/.config/opencode/plugins/ (与 Orca plugin 并存), 重启 opencode 生效")
    if not a.apply: print("dry-run: 未改任何文件. 真装加 --apply")

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""各工作空间数据仪表盘采集器（2026-12-15 绽令）。

真数据来源，明标不编造：
- CPU：/proc/stat 两次采样差值；内存：/proc/meminfo；磁盘：os.statvfs。
- 工作空间占比：遍历 ~/workspace 一级目录累加文件大小，带总时限；
  超时未扫完的目录标 complete=false（下限值），不冒充全量。
  结果缓存到 backend/data/dashboard-live.json，前端只读快照不现扫。
- 产物归部：按一级目录名关键词映射（DEPT_RULES，顺序即优先级），
  未命中归「未归类」，规则随快照一起下发、界面可查。
- 信息权重：隐私（密钥/凭据类文件名，只统计大小数量、不读内容不列名）/
  重要保留（记忆、目标、用户文件、文档产物）/可清理（白名单垃圾类）。
- 清除：只允许白名单类（CLEAN_WHITELIST）。--clean-list 先列清单；
  真删必须 --clean --yes 并逐项校验仍在白名单内，写日志
  backend/data/dashboard-clean.log。隐私/重要类永远不可一键清。
  空间版（静态壳）不能删文件，界面发令只落账，由统筹跑本脚本执行。

用法：
  python3 dashboard.py                 # 采集并写 dashboard-live.json
  python3 dashboard.py --budget 240    # 扫描时限秒数（默认 120）
  python3 dashboard.py --clean-list    # 只列可清理清单，不删
  python3 dashboard.py --clean --yes   # 二次确认后真清白名单，写日志
"""
import json, os, re, sys, time
from datetime import datetime, timezone, timedelta

HOME = os.path.expanduser("~")
WORKSPACE = os.path.join(HOME, "workspace")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "data", "dashboard-live.json")
CLEAN_LOG = os.path.join(HERE, "..", "data", "dashboard-clean.log")
CST = timezone(timedelta(hours=8))

# 产物归部映射：(部门, 一级目录名关键词) 顺序即优先级，先命中先归。
# 部门归类关键词：按自己机器的工作区前缀调整。
DEPT_RULES = [
    ("尚书", ["scheduler", "cron", "agents-core"]),
    ("兵部", ["tools", "infra", "system"]),
    ("工部", ["console", "spaces", "avatars"]),
    ("中书", ["plans", "notes", "objectives"]),
    ("门下", ["inspect"]),
    ("刑部", ["audits"]),
    ("吏部", ["agents", "memory", "skills", "connectors"]),
    ("礼部", ["research", "docs", "user", "voice", "email"]),
    ("户部", ["cost", "budget", "quota"]),
]
DEPT_ORDER = ["中书", "门下", "尚书", "工部", "兵部", "户部", "吏部", "礼部", "刑部", "未归类"]

PRIVACY_RE = re.compile(r"(^\.env($|\.)|credential|secret|\.pem$|\.key$|id_rsa|id_ed25519|\.auth$|token)", re.I)
# 敏感目录段/精确名（邮箱意见 B3 本地等价面）：.git 内旧 .log 曾被当
# 可清理列出可删、db.json/.local-token 未入隐私口径。目录段+精确名组合，
# 命中只计隐私权重、永不进可清理清单。
SENSITIVE_PARTS = {".git", ".ssh", ".auth", ".gnupg", ".aws", ".kube"}
SENSITIVE_NAMES = {".local-token", "db.json", ".netrc", ".npmrc",
                   ".pypirc", ".git-credentials", ".pgpass"}


def is_sensitive(parts):
    # 大小写不敏感文件系统上 DB.JSON/.GIT 同样敏感，比较前一律 lower；
    # 空 parts（根路径本身）不敏感也不崩。
    if not parts:
        return False
    lowered = [str(part).lower() for part in parts]
    return (bool(SENSITIVE_PARTS.intersection(lowered))
            or lowered[-1] in SENSITIVE_NAMES
            or bool(PRIVACY_RE.search(lowered[-1])))
IMPORTANT_TOP = {"memory", "user", "your_files", "notes", "custom-skills",
                 "custom-connectors", "proactivity"}
# 可清理白名单：目录名/后缀命中才可清，任何一项都不许指向隐私/重要类。
CLEAN_DIR_NAMES = {"__pycache__", ".vite", ".cache", "tmp"}
CLEAN_SUFFIXES = (".tmp", ".log")
CLEAN_AGE_DAYS = 7  # .log/.tmp 超过 7 天才算可清理


def dept_of(name):
    low = name.lower()
    for dept, keys in DEPT_RULES:
        if any(k in low for k in keys):
            return dept
    return "未归类"


def cpu_percent(sample=0.4):
    def read():
        with open("/proc/stat") as f:
            p = [int(x) for x in f.readline().split()[1:]]
        return sum(p), p[3] + p[4]  # total, idle+iowait
    t1, i1 = read(); time.sleep(sample); t2, i2 = read()
    dt, di = t2 - t1, i2 - i1
    return round(100 * (1 - di / dt), 1) if dt else 0.0


def mem_info():
    d = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, _, v = line.partition(":")
            d[k] = int(v.split()[0]) * 1024
    total, avail = d["MemTotal"], d.get("MemAvailable", d["MemFree"])
    return {"total": total, "used": total - avail, "available": avail,
            "swapTotal": d.get("SwapTotal", 0),
            "swapUsed": d.get("SwapTotal", 0) - d.get("SwapFree", 0)}


def disk_info(path):
    s = os.statvfs(path)
    total = s.f_blocks * s.f_frsize
    free = s.f_bavail * s.f_frsize
    return {"path": path, "total": total, "used": total - free, "free": free}


def scan_workspace(budget):
    """一遍遍历：各一级目录大小 + node_modules 子计 + 三类权重 + 可清理清单。"""
    deadline = time.time() + budget
    tops, weights = {}, {
        "privacy": {"bytes": 0, "count": 0},
        "important": {"bytes": 0, "count": 0},
        "cleanable": {"bytes": 0, "count": 0},
    }
    clean_items, timed_out = [], False
    now = time.time()
    entries = sorted(os.scandir(WORKSPACE), key=lambda e: e.name)
    for entry in entries:
        top = entry.name
        rec = {"name": top, "bytes": 0, "files": 0, "nodeModulesBytes": 0,
               "dept": dept_of(top), "complete": True}
        tops[top] = rec
        stack = [entry.path]
        while stack:
            if time.time() > deadline:
                rec["complete"] = False; timed_out = True; stack = []; break
            cur = stack.pop()
            try:
                if os.path.islink(cur):
                    continue
                if os.path.isfile(cur):
                    children = [cur]
                else:
                    children = [os.path.join(cur, c) for c in os.listdir(cur)]
            except OSError:
                continue
            for path in children:
                try:
                    if os.path.islink(path):
                        continue
                    if os.path.isdir(path):
                        stack.append(path); continue
                    st = os.stat(path)
                except OSError:
                    continue
                size = st.st_size
                rec["bytes"] += size; rec["files"] += 1
                rel = os.path.relpath(path, WORKSPACE)
                parts = rel.split(os.sep)
                if "node_modules" in parts:
                    rec["nodeModulesBytes"] += size
                base = parts[-1]
                if is_sensitive(parts):
                    weights["privacy"]["bytes"] += size; weights["privacy"]["count"] += 1
                elif (any(p in CLEAN_DIR_NAMES for p in parts[:-1])
                      or (base.endswith(CLEAN_SUFFIXES)
                          and now - st.st_mtime > CLEAN_AGE_DAYS * 86400)):
                    weights["cleanable"]["bytes"] += size; weights["cleanable"]["count"] += 1
                    if len(clean_items) < 500:
                        clean_items.append({"path": rel, "bytes": size})
                elif top in IMPORTANT_TOP:
                    weights["important"]["bytes"] += size; weights["important"]["count"] += 1
        if timed_out:
            # 剩余一级目录没扫到，明确标未扫，不给假 0 冒充。
            for rest in entries:
                if rest.name not in tops:
                    tops[rest.name] = {"name": rest.name, "bytes": 0, "files": 0,
                                       "nodeModulesBytes": 0, "dept": dept_of(rest.name),
                                       "complete": False, "notScanned": True}
            break
    return list(tops.values()), weights, clean_items, timed_out


def collect(budget):
    started = time.time()
    tops, weights, clean_items, timed_out = scan_workspace(budget)
    tops.sort(key=lambda r: -r["bytes"])
    total = sum(r["bytes"] for r in tops)
    depts = []
    for dept in DEPT_ORDER:
        rows = [r for r in tops if r["dept"] == dept]
        depts.append({"dept": dept, "bytes": sum(r["bytes"] for r in rows),
                      "dirs": [r["name"] for r in rows]})
    load = os.getloadavg()
    return {
        "schema": "console-dashboard/v1",
        "generatedAt": datetime.now(CST).isoformat(timespec="seconds"),
        "source": "backend/collector/dashboard.py 真读 /proc/stat、/proc/meminfo、statvfs 与 workspace 文件大小",
        "scanSeconds": round(time.time() - started, 1),
        "scanComplete": not timed_out,
        "server": {
            "cpuPercent": cpu_percent(), "cpuCores": os.cpu_count(),
            "loadAvg": [round(x, 2) for x in load],
            "memory": mem_info(),
            "diskHome": disk_info(HOME), "diskRoot": disk_info("/"),
        },
        "workspaceTotalBytes": total,
        "workspaces": tops,
        "departments": depts,
        "deptRules": [{"dept": d, "keywords": k} for d, k in DEPT_RULES],
        "weights": weights,
        "cleanable": {"items": sorted(clean_items, key=lambda x: -x["bytes"])[:50],
                      "whitelist": "仅 __pycache__/.vite/.cache/tmp 目录内文件与超过 7 天的 .log/.tmp；隐私与重要类永不一键清"},
        "cleanChannel": "空间版不能直接删文件：界面发令只落账，由统筹跑 dashboard.py --clean-list 核对清单后 --clean --yes 执行并写日志",
    }


def is_cleanable(rel):
    parts = rel.split(os.sep)
    if is_sensitive(parts) or parts[0] in IMPORTANT_TOP:
        return False
    if any(p in CLEAN_DIR_NAMES for p in parts[:-1]):
        return True
    if parts[-1].endswith(CLEAN_SUFFIXES):
        try:
            return time.time() - os.stat(os.path.join(WORKSPACE, rel)).st_mtime > CLEAN_AGE_DAYS * 86400
        except OSError:
            return False
    return False


def do_clean(yes):
    snap = collect(120)
    items = [i for i in snap["cleanable"]["items"] if is_cleanable(i["path"])]
    print(f"可清理白名单清单 {len(items)} 项（快照前 50 大项内），合计 {sum(i['bytes'] for i in items)} 字节：")
    for i in items:
        print(f"  {i['bytes']:>12}  {i['path']}")
    if not yes:
        print("未加 --yes，只列清单，未删任何文件。")
        return
    removed, freed = 0, 0
    os.makedirs(os.path.dirname(CLEAN_LOG), exist_ok=True)
    with open(CLEAN_LOG, "a") as log:
        for i in items:
            full = os.path.join(WORKSPACE, i["path"])
            if not is_cleanable(i["path"]) or not os.path.isfile(full):
                continue
            os.remove(full); removed += 1; freed += i["bytes"]
            log.write(f"{datetime.now(CST).isoformat(timespec='seconds')} removed {i['path']} {i['bytes']}\n")
    print(f"已清 {removed} 项，释放 {freed} 字节，日志 {CLEAN_LOG}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--clean-list" in args:
        do_clean(yes=False)
    elif "--clean" in args:
        do_clean(yes="--yes" in args)
    else:
        budget = 120
        if "--budget" in args:
            budget = int(args[args.index("--budget") + 1])
        snap = collect(budget)
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        tmp = OUT + ".tmp"
        with open(tmp, "w") as f:
            json.dump(snap, f, ensure_ascii=False)
        os.replace(tmp, OUT)
        print(f"写出 {OUT}：workspace {snap['workspaceTotalBytes']} 字节，"
              f"扫 {snap['scanSeconds']}s，完整={snap['scanComplete']}，"
              f"CPU {snap['server']['cpuPercent']}%，可清理 {snap['weights']['cleanable']}")

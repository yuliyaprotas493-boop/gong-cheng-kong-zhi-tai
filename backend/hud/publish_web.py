#!/usr/bin/env python3
"""publish_web.py — 把数据目录的 *-live.json 发布到页面同源根 (2026-12-17 工部).

病点 (门下封驳): 前端 api.ts 同源读 /bot-quota-live.json、/dashboard-live.json 等,
但仓库内没有任何机制把 backend/data/ 的产物放到同源根——拉取者按现状跑,
额度页台账永远「未接通」。本脚本补上这一段供给路径:

  开发: 发布到 <仓根>/public/ (vite dev 直接以同源提供)。
  部署: 服务目录若是 dist/, build 带入的只是构建时一次性快照, 不会自己推进;
  必须由 snapshot_loop 每轮以 --out public --out dist 一次调用同源双发
  (刑部审第二阶段收口条件1), 本脚本仍是唯一写者, 两处写同一份字节。

health-live 供给链 (第二阶段收口, 刑部 A 部署条件1): 本脚本是
backend/data/health-live.json 与页面同源 health-live.json 的唯一写者。
源按序: 环境变量 CONSOLE_HEALTH_SRC > 数据目录 publish-sources.json
({"health-live.json": "<watchdog 产出路径>"}, 本地运行态不入仓) >
backend/data/health-live.json > backend/orca/health-live.json (仓内 watchdog)。
校验 schema=console-health/v1 且含 goalAutorun 后, 先原子落
backend/data/health-live.json 再发布同源; 源缺失/坏形状明标 missing/bad
不造假, 旧同源文件不冒充新供给 (坏形状时删除同源旧拷贝)。
频率: snapshot_loop 常驻每 30 秒一轮发布 console-snapshot 到 public, 并把
health-live 一次调用同时发布到 public 与已存在的 dist (同源双发, 防 dist
停在构建时快照过期); 健康步失败进心跳明标不连坐快照; refresh 收尾
publish-web 全量发布到 public (dist 的持续推进归 snapshot_loop)。
advisory-live 供给链 (DeepSeek编码5): snapshot_loop 2f 步节流
(90s) 子进程跑 scripts/advisory_live.py 只读组装 backend/data/
advisory-live.json (advisory-live/v1, 源读不到 degraded 明标照发)
并经本脚本唯一写者同源双发 public 与已存在的 dist (亦在
DEFAULT_FILES 随全量发布); advisory 永不改既有判定。
sansheng-live 供给链 (邮箱意见P8): live_producers_loop sansheng
步每 120s 生产 backend/data/sansheng-live.json, snapshot_loop
2i 步每轮经本脚本唯一写者同源双发 public 与已存在的 dist
(亦在 DEFAULT_FILES 随全量发布); 此前只在 refresh 全量发布时
进 public、dist 为 build 时旧拷贝, 两份停 11:05:57Z 约 10.3h。
dashboard/realtime-search 供给链 (邮箱意见P9): live_producers_loop
dashboard 步 (年龄 >900s 才重扫) 生产 backend/data/
dashboard-live.json、realtime 步每 120s 生产
realtime-search-live.json, snapshot_loop 2j/2k 步每轮经本脚本
唯一写者同源双发 public 与已存在的 dist (亦在 DEFAULT_FILES
随全量发布); 此前同型缺口只在 refresh 全量发布时进 public、
dist 为 build 时旧拷贝。常驻 snapshot_loop 须官方重启才生效。
tasks-live 供给链 (加速前端12-A): snapshot_loop 2e 步每轮生产
(collector/tasks_live.py 只读投影承诺账本产 backend/data/tasks-live.json)
并经本脚本唯一写者同源双发 public 与已存在的 dist (亦在 DEFAULT_FILES
随全量发布); live_producers_loop 只镜像读数、不生产 tasks (防双写者)。
supervisor-liveness-live 供给链 (免费池11): snapshot_loop 2h 步每轮
子进程跑 scripts/supervisor_liveness_live.py 只读组装 backend/data/
supervisor-liveness-live.json (supervisor-liveness-live/v1, 监督存活
判定+display, 源读不到 degraded 明标照发) 并经本脚本唯一写者同源
双发 public 与已存在的 dist (亦在 DEFAULT_FILES 随全量发布)。
snapshot-loop-public 供给链 (加速学习27): snapshot_loop 心跳
backend/data/snapshot-loop-live.json 含 pid/本机绝对路径/指纹, 严禁
原样发布; 2g 步在心跳写完后跑 scripts/heartbeat_projection.py
白名单脱敏投影产 backend/data/snapshot-loop-public.json
(snapshot-loop-public/v1, 源坏 degraded 明标照发), 再经本脚本
唯一写者同源双发 public 与已存在的 dist (亦在 DEFAULT_FILES 随
全量发布); 投影/发布失败进心跳 heartbeatProjectionError 明标,
不连坐快照 ok。源缺失/坏供给删各同源根旧拷贝不冒充现行
(check_only 只查不删, 加速学习27返工)。前端读取方 UI 另批,
本批只通供给。

出口脱敏 (整改2): realtime-search-live.json 发布前再过一遍
collector/realtime_public.public_projection 白名单投影 (生产端
已默认脱敏, 此处兜底旧明细文件); 投影器加载失败拒绝发布并
删同源旧拷贝, 绝不原样上站。目录/启动参数/原始链接/内容
片段只留本地明细, 公开摘要与鉴权明细分开。
红线: 只拷白名单文件, 原子写 (tmp+rename), 缺文件明标跳过不造假。
拆公开出口 (2026-12-21): 真实 *-live.json 禁写仓内 public/dist, Pages
只放壳与合成样例; 真实目标须 --out 工作树外私网目录。被拒明标
refused-repo-out 并删旧拷贝。--sample 只写合成样例。

用法:
  python3 backend/hud/publish_web.py                # 数据目录 -> public/
  python3 backend/hud/publish_web.py --out public --out dist  # 同源双发 (--out 可重复)
  python3 backend/hud/publish_web.py --check        # 只查缺哪些, 缺则 rc=1
环境变量: CONSOLE_DATA_DIR 改数据目录 (默认 backend/data)。
"""
import argparse, datetime, json, os, pathlib, sys, tempfile

HERE = pathlib.Path(__file__).resolve().parent
DATA = pathlib.Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
REPO = HERE.parent.parent
# 前端 api.ts 实际同源 fetch 的文件 (getLiveState/getChannelLedger/getDashboard/getSansheng/getRealtimeSearch/getAwards)
DEFAULT_FILES = ["console-snapshot.json", "bot-quota-live.json", "dashboard-live.json", "sansheng-live.json",
                 "realtime-search-live.json", "score-ledger.json",
                 # 前端 GoalAutorunBanner 同源读 health-live (第二阶段 A)
                 "health-live.json",
                 # 技能库登记读数 (加速学习7-B, collector/skill_registry.py 产)
                 "skill-registry-live.json",
                 # 任务真源 (加速前端12-A, collector/tasks_live.py 只读投影承诺账本)
                 "tasks-live.json",
                 # advisory 附加核对 (DeepSeek编码5, scripts/advisory_live.py
                 # 只读组装, snapshot_loop 2f 步节流生产+双发)
                 "advisory-live.json",
                 # 监督存活 display (免费池11, scripts/
                 # supervisor_liveness_live.py 只读组装, snapshot_loop
                 # 2h 步每轮生产+双发)
                 "supervisor-liveness-live.json",
                 # 心跳脱敏投影 (加速学习27, scripts/heartbeat_projection.py
                 # 白名单投影 snapshot-loop-live, snapshot_loop 2g 步生产+双发;
                 # 原始心跳含 pid/绝对路径/指纹永不入发布清单)
                 "snapshot-loop-public.json"]


_REDACTORS = {}


def _redact_for_publish(name, doc):
    """同源发布前脱敏: 目前 realtime-search 走白名单投影。

    投影器是 collector/realtime_public.public_projection 单一
    真源, 此处动态加载复用; 加载/投影失败抛错, 调用方按坏
    供给处置 (不发布+删旧拷贝), 不回退原样发布。
    """
    if name != "realtime-search-live.json":
        return doc
    if "realtime" not in _REDACTORS:
        import importlib.util
        path = HERE.parent / "collector" / "realtime_public.py"
        spec = importlib.util.spec_from_file_location(
            "realtime_search_redactor", path)
        if spec is None or spec.loader is None:
            raise ValueError("realtime 脱敏投影器加载失败, 拒绝原样发布")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _REDACTORS["realtime"] = mod.public_projection
    return _REDACTORS["realtime"](doc)


def _atomic_bytes(dst, data):
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(dst)


def health_source(data_dir):
    """health-live 源解析 (唯一写者口径见头注); 返回 Path 或 None。"""
    env = os.environ.get("CONSOLE_HEALTH_SRC")
    candidates = []
    if env:
        candidates.append(pathlib.Path(env).expanduser())
    cfg = pathlib.Path(data_dir) / "publish-sources.json"
    try:
        doc = json.loads(cfg.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and doc.get("health-live.json"):
            candidates.append(pathlib.Path(str(doc["health-live.json"])).expanduser())
    except (OSError, ValueError):
        pass
    candidates += [pathlib.Path(data_dir) / "health-live.json",
                   REPO / "backend" / "orca" / "health-live.json"]
    for c in candidates:
        if c.exists():
            return c
    return None


from publish_guard import is_repo_out as _is_repo_out  # noqa: E402
from publish_guard import write_samples  # noqa: E402


def publish(files, out_dir, check_only=False, data_dir=None):
    """发布到一个或多个同源根: out_dir 可为单个路径或路径列表。
    多目录时同一份字节原子写每一处 (唯一写者同源双发), 坏供给时
    删每一处的旧拷贝, 不让任一服务目录拿旧状态冒充现状。"""
    data_dir = pathlib.Path(data_dir) if data_dir else DATA
    if isinstance(out_dir, (list, tuple)):
        outs = []
        for o in out_dir:
            op = pathlib.Path(o)
            if op not in outs:
                outs.append(op)
    else:
        outs = [pathlib.Path(out_dir)]
    rows, missing = [], []
    refused = [o for o in outs if _is_repo_out(o)]
    if refused and not check_only:
        # 真实数据不进工作树 public/dist: 删旧拷贝防冒充, 明标拒绝
        for name in files:
            for out in refused:
                (out / name).unlink(missing_ok=True)
            missing.append(name)
            rows.append({"file": name, "state": "refused-repo-out",
                         "src": str(data_dir / name),
                         "outs": [str(o) for o in refused]})
        outs = [o for o in outs if o not in refused]
        if not outs:
            return rows, missing
    for name in files:
        if name == "health-live.json":
            src = health_source(data_dir)
        else:
            src = data_dir / name
            src = src if src.exists() else None
        if src is None:
            # 源缺失删各同源根旧拷贝 (返工5, 与坏供给同口径):
            # 入口不许拿旧投影冒充现行; check_only 只查不删
            if not check_only:
                for out in outs:
                    (out / name).unlink(missing_ok=True)
            missing.append(name)
            rows.append({"file": name, "state": "missing",
                         "src": str(data_dir / name)})
            continue
        if check_only:
            rows.append({"file": name, "state": "available", "src": str(src)})
            continue
        try:
            raw = src.read_bytes()
            doc = json.loads(raw.decode("utf-8"))
            if name == "health-live.json" and (
                    not isinstance(doc, dict)
                    or doc.get("schema") != "console-health/v1"
                    or not isinstance(doc.get("goalAutorun"), dict)):
                raise ValueError("health 形状不对 (缺 schema/goalAutorun)")
            redacted = _redact_for_publish(name, doc)
            if redacted is not doc:
                doc = redacted
                raw = (json.dumps(doc, ensure_ascii=False, indent=1)
                       + "\n").encode("utf-8")
        except Exception as e:
            # 坏供给不发布, 且删各同源根旧拷贝防旧状态冒充现状
            for out in outs:
                (out / name).unlink(missing_ok=True)
            missing.append(name)
            rows.append({"file": name,
                         "state": f"bad-json:{type(e).__name__}",
                         "src": str(src)})
            continue
        if name == "health-live.json" and src.resolve() != (data_dir / name).resolve():
            _atomic_bytes(data_dir / name, raw)  # 唯一写者落数据目录
        for out in outs:
            _atomic_bytes(out / name, raw)
        row = {"file": name, "state": "published",
               "bytes": (outs[0] / name).stat().st_size, "src": str(src),
               "outs": [str(o) for o in outs]}
        if name == "health-live.json":
            row["at"] = doc.get("at")
            try:
                at = datetime.datetime.fromisoformat(
                    str(doc.get("at")).replace("Z", "+00:00"))
                row["ageSec"] = round((datetime.datetime.now(
                    datetime.timezone.utc) - at).total_seconds(), 1)
            except (ValueError, TypeError):
                row["ageSec"] = None
        rows.append(row)
    return rows, missing


def selftest():
    checks = []
    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"{'PASS' if cond else 'FAIL'} {name}")
    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        data, out, trial = td / "data", td / "public", td / "orca-trial"
        dist = td / "dist"
        data.mkdir(); trial.mkdir(); dist.mkdir()
        health = {"schema": "console-health/v1",
                  "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  "baseOk": True,
                  "goalAutorun": {"blocked": True, "state": "unknown",
                                  "label": "目标唤醒缺记录"}}
        (trial / "health-live.json").write_text(
            json.dumps(health), encoding="utf-8")
        (data / "publish-sources.json").write_text(json.dumps(
            {"health-live.json": str(trial / "health-live.json")}),
            encoding="utf-8")
        rows, missing = publish(["health-live.json"], [out, dist],
                                data_dir=data)
        check("health源经publish-sources落data+同源",
              not missing and rows[0]["state"] == "published"
              and json.loads((data / "health-live.json").read_text()) == health
              and json.loads((out / "health-live.json").read_text()) == health
              and rows[0]["ageSec"] is not None and rows[0]["ageSec"] < 60)
        check("health同源双发public与dist字节一致",
              (out / "health-live.json").read_bytes()
              == (dist / "health-live.json").read_bytes()
              and rows[0]["outs"] == [str(out), str(dist)])
        rows, missing = publish(["health-live.json"], out, check_only=True,
                                data_dir=data)
        check("check只查不写", rows[0]["state"] == "available" and not missing)
        (trial / "health-live.json").write_text("{bad", encoding="utf-8")
        rows, missing = publish(["health-live.json"], [out, dist],
                                data_dir=data)
        check("坏health不发布且删同源旧拷贝",
              missing == ["health-live.json"]
              and rows[0]["state"].startswith("bad-json")
              and not (out / "health-live.json").exists()
              and not (dist / "health-live.json").exists())
        # 源缺失删旧拷贝 (返工5): 先真发一轮, 再删源重发
        (data / "snapshot-loop-public.json").write_text(
            json.dumps({"schema": "snapshot-loop-public/v1",
                        "state": "ok"}), encoding="utf-8")
        rows, missing = publish(["snapshot-loop-public.json"],
                                [out, dist], data_dir=data)
        assert not missing and (out / "snapshot-loop-public.json").exists()
        (data / "snapshot-loop-public.json").unlink()
        rows, missing = publish(["snapshot-loop-public.json"],
                                [out, dist], data_dir=data)
        check("源缺失明标missing且删各同源根旧拷贝",
              missing == ["snapshot-loop-public.json"]
              and rows[0]["state"] == "missing"
              and not (out / "snapshot-loop-public.json").exists()
              and not (dist / "snapshot-loop-public.json").exists())
        (out / "snapshot-loop-public.json").write_text("{}", encoding="utf-8")
        rows, missing = publish(["snapshot-loop-public.json"], out,
                                check_only=True, data_dir=data)
        check("check源缺失只查不删旧拷贝",
              missing == ["snapshot-loop-public.json"]
              and (out / "snapshot-loop-public.json").exists())
        # 出口脱敏兜底 (整改2): 旧明细文件发布前白名单投影
        (data / "realtime-search-live.json").write_text(json.dumps({
            "schema": "console-realtime-search/v1",
            "stateDir": "/home/<user>/secret-dir",
            "daemon": {"running": True, "pid": 42,
                       "cmd": "python3 /home/<user>/realtime_watch.py --watch"},
            "counts": {"sources": 1, "errors": 1},
            "sources": [{"name": "甲源",
                         "url": "https://secret.example/feed?token=abc",
                         "status": "error", "lastError": "boom /home/<user>",
                         "hub": "https://hub.example"}],
            "events": [{"seq": 1, "source": "甲源",
                        "kind": "page_changed", "title": "私密标题",
                        "link": "https://secret.example/p",
                        "diff": "内容片段"}],
            "errors": [{"source": "甲源", "error": "boom"}],
        }, ensure_ascii=False), encoding="utf-8")
        rows, missing = publish(["realtime-search-live.json"],
                                [out, dist], data_dir=data)
        published = (out / "realtime-search-live.json").read_text(
            encoding="utf-8")
        check("realtime旧明细发布前脱敏投影",
              not missing and rows[0]["state"] == "published"
              and "secret.example" not in published
              and "/home/<user>" not in published
              and "私密标题" not in published
              and "内容片段" not in published
              and '"pid"' not in published
              and json.loads(published)["redacted"] is True
              and (dist / "realtime-search-live.json").read_bytes()
              == (out / "realtime-search-live.json").read_bytes())
        (data / "publish-sources.json").unlink()
        (data / "health-live.json").unlink()
        rows, missing = publish(["health-live.json"], out, data_dir=data)
        # 仓内 backend/orca/health-live.json 若存在则 available 亦可接受
        check("无源明标missing或仓内源available",
              bool(missing) or rows[0]["state"] == "published")
        (data / "tasks-live.json").write_text('{"real": true}',
                                              encoding="utf-8")
        rows, missing = publish(["tasks-live.json"], [REPO / "public"],
                                data_dir=data)
        check("真实数据写仓内public被拒且不落盘",
              missing == ["tasks-live.json"]
              and rows[0]["state"] == "refused-repo-out"
              and not (REPO / "public" / "tasks-live.json").exists())
    failed = [n for n, ok in checks if not ok]
    print(f"publish_web selftest {len(checks)-len(failed)}/{len(checks)} PASS")
    return 1 if failed else 0

def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", action="append", default=None, metavar="DIR",
                    help="目标同源根, 可重复传多个同源双发 "
                         "(默认 <仓根>/public; 持续供给传 --out public --out dist)")
    ap.add_argument("--files", nargs="*", default=DEFAULT_FILES,
                    help=f"覆盖发布清单 (默认 {' '.join(DEFAULT_FILES)})")
    ap.add_argument("--check", action="store_true", help="只查供给是否齐, 不写文件")
    ap.add_argument("--selftest", action="store_true", help="隔离自测")
    ap.add_argument("--sample", action="store_true",
                    help="只写合成样例到仓内 public (明标演示, 非真实数据)")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(selftest())
    if a.sample:
        n = write_samples(REPO / "public", DEFAULT_FILES, _atomic_bytes)
        print(f"wrote {n} synthetic samples -> {REPO / 'public'}")
        return
    outs = a.out or [os.environ.get(
        "CONSOLE_PRIVATE_OUT",
        str(pathlib.Path.home() / ".local/share/console-private-web"))]
    rows, missing = publish(a.files, outs, check_only=a.check)
    for r in rows:
        extra = (f" at={r['at']} ageSec={r['ageSec']}"
                 if r["file"] == "health-live.json" and "at" in r else "")
        print(f"{r['state']:<22} {r['file']}{extra}")
    if a.check:
        print("MISSING " + " ".join(missing) if missing else "ok 同源供给齐")
    else:
        print(f"wrote {len(rows) - len(missing)}/{len(rows)} -> {' + '.join(outs)}"
              + (f" (缺 {len(missing)}: {' '.join(missing)})" if missing else ""))
        print("提示: 真实数据只发工作树外私网目录, 仓内 public/dist 已拒写")
    sys.exit(1 if missing else 0)


if __name__ == "__main__":
    main()

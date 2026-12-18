#!/usr/bin/env python3
"""publish_web.py — 把数据目录的 *-live.json 发布到页面同源根 (2026-12-17 工部).

病点 (门下封驳): 前端 api.ts 同源读 /bot-quota-live.json、/dashboard-live.json 等,
但仓库内没有任何机制把 backend/data/ 的产物放到同源根——拉取者按现状跑,
额度页台账永远「未接通」。本脚本补上这一段供给路径:

  开发: 发布到 <仓根>/public/ (vite dev 直接以同源提供, build 自动带入 dist/)。
  部署: npm run build 后用 --out dist 把产物再拷进 dist/ (与 index.html 同级)。

红线: 只拷白名单文件, 原子写 (tmp+rename), 缺文件明标跳过不造假;
public/ 下的拷贝全部被 .gitignore 挡住——真实运行数据严禁进公开仓。

用法:
  python3 backend/hud/publish_web.py                # 数据目录 -> public/
  python3 backend/hud/publish_web.py --out dist     # -> dist/ (部署接线)
  python3 backend/hud/publish_web.py --check        # 只查缺哪些, 缺则 rc=1
环境变量: CONSOLE_DATA_DIR 改数据目录 (默认 backend/data)。
"""
import argparse, json, os, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent
DATA = pathlib.Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
REPO = HERE.parent.parent
# 前端 api.ts 实际同源 fetch 的文件 (getLiveState/getChannelLedger/getDashboard/getSansheng/getRealtimeSearch/getAwards)
DEFAULT_FILES = ["console-snapshot.json", "bot-quota-live.json", "dashboard-live.json", "sansheng-live.json",
                 "realtime-search-live.json", "score-ledger.json"]


def publish(files, out_dir, check_only=False):
    out = pathlib.Path(out_dir)
    rows, missing = [], []
    for name in files:
        src = DATA / name
        if not src.exists():
            missing.append(name)
            rows.append({"file": name, "state": "missing", "src": str(src)})
            continue
        if check_only:
            rows.append({"file": name, "state": "available", "src": str(src)})
            continue
        out.mkdir(parents=True, exist_ok=True)
        dst = out / name
        tmp = dst.with_name(dst.name + ".tmp")
        tmp.write_bytes(src.read_bytes())
        tmp.replace(dst)
        try:  # 只验形状可读, 不改内容
            json.loads(dst.read_text(encoding="utf-8"))
            rows.append({"file": name, "state": "published", "bytes": dst.stat().st_size})
        except Exception as e:
            dst.unlink(missing_ok=True)
            missing.append(name)
            rows.append({"file": name, "state": f"bad-json:{type(e).__name__}"})
    return rows, missing


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(REPO / "public"),
                    help="目标同源根 (默认 <仓根>/public; 部署传 dist)")
    ap.add_argument("--files", nargs="*", default=DEFAULT_FILES,
                    help=f"覆盖发布清单 (默认 {' '.join(DEFAULT_FILES)})")
    ap.add_argument("--check", action="store_true", help="只查供给是否齐, 不写文件")
    a = ap.parse_args()
    rows, missing = publish(a.files, a.out, check_only=a.check)
    for r in rows:
        print(f"{r['state']:<22} {r['file']}")
    if a.check:
        print("MISSING " + " ".join(missing) if missing else "ok 同源供给齐")
    else:
        print(f"wrote {len(rows) - len(missing)}/{len(rows)} -> {a.out}"
              + (f" (缺 {len(missing)}: {' '.join(missing)})" if missing else ""))
        print("提示: public/ 拷贝被 .gitignore 挡住, 严禁 add 进公开仓")
    sys.exit(1 if missing else 0)


if __name__ == "__main__":
    main()

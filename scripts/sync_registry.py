#!/usr/bin/env python3
"""sync_registry.py — 全体一致同步登记（绽 2026-12-20 21:26/21:27 定）。

技能、提示词、席位档案、制度、控制台界面、仓库同一套；唯一例外本地
数据不上传（运行快照/私人数据/密钥不入仓）。本程序是同步真源生成器：
扫 ~/workspace/custom-skills 全部技能（名/何时用=description/指纹）、
seat_payload.SEAT_SKILLS 每席必须调用绑定、每席提示词三件
（INSTRUCTION/BOT/MEMORY）仓库版 bots/ 与本机版 ~/workspace/bots
双指纹比对、制度文档指纹，生成 sync-registry-live.json 供控制台界面
真读（不写死）。--check 重算总指纹与已发布文件比对，漂移 exit 1 点名。

用法:
  python3 scripts/sync_registry.py            # 生成 public/+backend/data/
  python3 scripts/sync_registry.py --check    # 防漂移校验
  python3 scripts/sync_registry.py --selftest
"""
import hashlib, json, re, sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from seat_payload import SEAT_SKILLS, build_payload, fingerprint  # noqa: E402

SKILLS_DIR = Path.home() / "workspace" / "custom-skills"
LOCAL_BOTS = Path.home() / "workspace" / "bots"
REPO_BOTS = ROOT / "bots"
INSTITUTION = ["AGENTS.md", "规范.md", "架构.md", "README.md"]
OUTS = [ROOT / "public" / "sync-registry-live.json",
        ROOT / "backend" / "data" / "sync-registry-live.json"]


def sha(text): return hashlib.sha256(text.encode()).hexdigest()


def frontmatter(path):
    t = path.read_text(encoding="utf-8", errors="replace")
    name = desc = ""
    m = re.match(r"---\n(.*?)\n---", t, re.S)
    if m:
        for line in m.group(1).splitlines():
            if line.startswith("name:"): name = line[5:].strip()
            if line.startswith("description:"): desc = line[12:].strip()
    return name, desc, sha(t)


def scan_skills(base=SKILLS_DIR):
    out = []
    for p in sorted(base.rglob("SKILL.md")):
        rel = str(p.relative_to(base))
        name, desc, fp = frontmatter(p)
        # 指纹覆盖技能整目录有效文件，正文/脚本/参考改动不假绿
        h = hashlib.sha256()
        for f in sorted(p.parent.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                h.update(str(f.relative_to(p.parent)).encode())
                h.update(f.read_bytes())
        out.append({"path": rel, "name": name or p.parent.name,
                    "when": desc, "health": "ok" if name and desc else "nofm",
                    "fingerprint": h.hexdigest()[:16]})
    return out


# 提示词正文例外：本机通道专属句不入仓（本地数据例外），其余正文须一致
PROMPT_BODY_EXCEPTIONS = {"bingbu-1": "反重力主号专属纪律，本机版独有",
                          "gongbu-1": "审美把关措辞，本机版独有"}

def prompt_body_fp(bots_dir, slug):
    p = Path(bots_dir) / slug / "INSTRUCTION.md"
    if not p.is_file(): return None
    t = p.read_text(encoding="utf-8", errors="replace")
    t = re.sub(r"^## 上岗状态.*", "", t, flags=re.S | re.M)
    lines = [l for l in t.splitlines() if "通用骨架" not in l
             and "绑定通道" not in l and "来源制度" not in l
             and not l.startswith("# ")]
    return sha("\n".join(lines))[:16]

def seat_prompt_fp(bots_dir, slug):
    d = Path(bots_dir) / slug
    texts = {}
    for n in ("INSTRUCTION.md", "BOT.md", "MEMORY.md"):
        p = d / n
        if not p.is_file(): return None
        texts[n] = p.read_text(encoding="utf-8", errors="replace")
    try:
        return fingerprint(build_payload(slug, texts["INSTRUCTION.md"],
                                         texts["BOT.md"], texts["MEMORY.md"]))[:16]
    except Exception:
        return sha("".join(texts.values()))[:16]


def build():
    skills = scan_skills()
    by_path = {s["path"]: s for s in skills}
    seats = []
    for slug in sorted(set(list(SEAT_SKILLS) +
                           [p.name for p in REPO_BOTS.iterdir() if p.is_dir()])):
        bound = [{"path": r, "name": by_path.get(r, {}).get("name", r),
                  "when": by_path.get(r, {}).get("when", "技能文件缺失"),
                  "missing": r not in by_path}
                 for r in SEAT_SKILLS.get(slug, [])]
        repo_fp = seat_prompt_fp(REPO_BOTS, slug)
        local_fp = seat_prompt_fp(LOCAL_BOTS, slug)
        seats.append({"slug": slug, "skills": bound,
                      "promptRepo": repo_fp, "promptLocal": local_fp,
                      "promptDrift": bool(repo_fp and local_fp and repo_fp != local_fp),
                      "promptBodyRepo": prompt_body_fp(REPO_BOTS, slug),
                      "promptBodyLocal": prompt_body_fp(LOCAL_BOTS, slug),
                      "promptBodyException": PROMPT_BODY_EXCEPTIONS.get(slug)})
    inst = [{"path": f, "fingerprint": sha((ROOT / f).read_text(
        encoding="utf-8", errors="replace"))[:16]}
        for f in INSTITUTION if (ROOT / f).is_file()]
    core = {"skills": skills, "seats": seats, "institution": inst}
    return {"schema": "console-sync-registry/v1",
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "counts": {"skills": len(skills),
                       "skillsOk": sum(s["health"] == "ok" for s in skills),
                       "seats": len(seats),
                       "seatsWithSkills": sum(bool(s["skills"]) for s in seats),
                       "promptDriftSeats": sum(s["promptDrift"] for s in seats),
                       "promptBodyDriftSeats": sum(
                           s["promptBodyRepo"] != s["promptBodyLocal"]
                           and not s["promptBodyException"] for s in seats),
                       "missingBoundSkills": sum(b["missing"] for s in seats
                                                 for b in s["skills"]),
                       "boundUniqueSkills": len({b["path"] for s in seats
                                                 for b in s["skills"]}),
                       "boundSeatSkillPairs": sum(len(s["skills"]) for s in seats),
                       "unboundSkills": len(skills) - len(
                           {b["path"] for s in seats for b in s["skills"]})},
            **core,
            "fingerprint": sha(json.dumps(core, ensure_ascii=False, sort_keys=True))}


def main(argv):
    if "--selftest" in argv:
        d = build()
        assert d["counts"]["seats"] == 14, d["counts"]
        assert d["counts"]["missingBoundSkills"] == 0
        assert all(s["when"] for s in d["skills"] if s["health"] == "ok")
        print("selftest PASS", d["counts"]); return 0
    data = build()
    baseline = ROOT / "docs" / "sync-baseline.json"
    if "--update-baseline" in argv:
        baseline.write_text(json.dumps(
            {"fingerprint": data["fingerprint"], "counts": data["counts"],
             "note": "入仓基线只存指纹与计数，不含本地数据；技能/提示词/制度"
                     "变更同步后显式 --update-baseline 并随提交入仓"},
            ensure_ascii=False, indent=1), encoding="utf-8")
        print("baseline updated", data["fingerprint"][:16]); return 0
    if "--check" in argv:
        bad = []
        for out in OUTS:
            if not out.is_file(): bad.append(f"{out.name} 未发布"); continue
            old = json.loads(out.read_text(encoding="utf-8"))
            if old.get("fingerprint") != data["fingerprint"]:
                bad.append(f"{out} 指纹漂移（技能/提示词/制度已改未同步，跑 sync_registry.py）")
        if data["counts"]["promptBodyDriftSeats"]:
            names = [s["slug"] for s in data["seats"]
                     if s["promptBodyRepo"] != s["promptBodyLocal"]
                     and not s["promptBodyException"]]
            bad.append(f"提示词正文仓库版与本机版漂移席位：{names}（脱敏同步后再发布）")
        if not baseline.is_file():
            bad.append("入仓基线 docs/sync-baseline.json 缺失（先 --update-baseline）")
        elif json.loads(baseline.read_text(encoding="utf-8")).get(
                "fingerprint") != data["fingerprint"]:
            bad.append("与入仓基线指纹不一致（变更未同步入仓，或同步后未更新基线）")
        if bad:
            print("SYNC DRIFT:\n" + "\n".join(bad)); return 1
        print("sync check PASS", data["counts"]); return 0
    for out in OUTS:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("generated", data["counts"], "fp", data["fingerprint"][:16])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

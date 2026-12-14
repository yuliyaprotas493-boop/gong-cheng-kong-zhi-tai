#!/usr/bin/env python3
"""技能落盘通道: 把控制台确认过的新技能写进 ~/workspace/custom-skills/<slug>/SKILL.md
规则: slug 白名单字符、说明头必填、已存在不覆盖(除非 --force 且先备份)、原子写。
控制台 server 不能直写 workspace(特权层只读), 由总指挥 spawnTask 后跑本脚本,
或将来给 privileged 加 writeSkill 合同后直调同一校验逻辑。
用法: skill_writer.py --slug my-skill --name 显示名 --description 一句话用途 --body-file 正文.md [--dry-run] [--force]
"""
import argparse, os, re, shutil, sys, tempfile
from pathlib import Path

ROOT = Path(os.environ.get("CUSTOM_SKILLS_ROOT", Path.home() / "workspace/custom-skills"))
SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")

def build(slug, name, description, body):
    if not SLUG.match(slug):
        raise ValueError(f"slug 不合法(小写字母/数字/-/_ ,2-64字): {slug!r}")
    if len(description.strip()) < 6:
        raise ValueError("description 至少 6 字,一句话说清干什么、什么时候用")
    if "\n" in description or "---" in description:
        raise ValueError("description 只能一行,不能含 ---")
    body = body.strip()
    if len(body) < 20:
        raise ValueError("正文太短(<20字),不落盘空技能")
    return f"---\nname: {slug}\ndescription: {description.strip()}\n---\n\n# {name.strip() or slug}\n\n{body}\n"

def write_skill(slug, name, description, body, dry_run=False, force=False, root=ROOT):
    text = build(slug, name, description, body)
    dest_dir = root / slug
    dest = dest_dir / "SKILL.md"
    if dest.exists() and not force:
        raise FileExistsError(f"已存在不覆盖: {dest} (改它走正常编辑,或 --force 先备份)")
    if dry_run:
        return {"path": str(dest), "bytes": len(text.encode()), "dry_run": True, "preview": text[:400]}
    dest_dir.mkdir(parents=True, exist_ok=True)
    backup = None
    if dest.exists() and force:
        backup = str(dest.with_suffix(".md.bak"))
        shutil.copy2(dest, backup)
    fd, tmp = tempfile.mkstemp(dir=dest_dir, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, dest)  # 原子落盘
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    # 回读校验说明头
    head = dest.read_text(encoding="utf-8")[:500]
    assert f"name: {slug}" in head and "description:" in head, "回读校验失败"
    return {"path": str(dest), "bytes": dest.stat().st_size, "dry_run": False, "backup": backup}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", required=True); ap.add_argument("--name", default="")
    ap.add_argument("--description", required=True)
    ap.add_argument("--body-file"); ap.add_argument("--body", default="")
    ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    body = Path(a.body_file).read_text(encoding="utf-8") if a.body_file else a.body
    try:
        print(write_skill(a.slug, a.name, a.description, body, a.dry_run, a.force))
    except Exception as e:
        print(f"拒绝落盘: {e}", file=sys.stderr); sys.exit(2)

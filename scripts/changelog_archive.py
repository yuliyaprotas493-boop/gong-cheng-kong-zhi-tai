#!/usr/bin/env python3
"""更新记录归档压缩工具（蓝图第四阶段）。

背景：更新记录.md 已达 1.29MB / 540 条，且条目日期全在近 6 天内，
「近 30 天留仓」的字面口径一条也归档不了、解决不了体积。故采用双口径
取严（再加字节上限兜底）：

  留仓候选 = 日期在 keep-days（默认 30）天内
  留仓条数 <= keep-entries（默认 60）
  留仓后文件 <= max-keep-bytes（默认 200000）

条目顺序头尾都有新条目（头部 prepend、尾部 append 混写，标题只有日期
没有时分），选留用确定性排序键：

  (日期降序, min(序号, 总数-1-序号) 升序, 序号升序)

即同日期时离文件任一端越近越新、优先留仓；本次 12-20 的条目正好留
头部 30 条 + 尾部 30 条。留仓条目按原序、原文逐字拼接；归档条目按
原序逐字拼接后 gzip（mtime=0、filename=""，确定性字节）。

无日期条目：索引里 date=null、原文不改；排序/留仓资格借相邻有效日期
（前半向右找、后半向左找，即朝文件中间的旧方向借，保守不豁免堆积）。

写入顺序（--apply 才写，默认 dry-run 零写入）：
  1. 读主文件算 orig_sha 并规划；无可归档则 no-op（幂等）。
  2. 建 docs/archive/ 并取排他锁（防本工具双跑；写日志的追加方不持锁，
     靠第 6 步 sha 复核兜底，复核与 replace 之间仍有微秒级竞态残余）。
  3. 先写 .gz（内容寻址命名：更新记录-<起>-<止>-<plain_sha8>.md.gz），
     fsync 后回读验解压 sha。
  4. 原子写索引 docs/archive/更新记录索引.json（batches 只追加；
     同 original_sha+plain_sha 的批次已存在则去重不重复记）。
     索引在主文件替换之前落盘：此后崩溃时主文件仍是原文、索引多一批，
     重跑 --apply 靠去重自愈；反之索引后写时崩溃会丢索引记录不可自愈。
  5. 主文件新内容写同目录 tmp 并 fsync（头部归档说明含索引 sha256）。
  6. 复核主文件 sha 仍等于 orig_sha；不符（并发追加）则删 tmp、回滚
     索引、中止非 0 退出，绝不覆盖并发写入（.gz 留作内容寻址孤儿，
     无索引引用、无害，verify 只警告不判失败）。
  7. os.replace 主文件并 fsync 目录，放锁。

--verify 零丢失证明：每批 gz sha/解压 sha/逐条 (标题,日期,sha,字节)
与索引一致；每批 kept+archived 的原始序号恰为 0..N-1 的排列（划分
无漏无重）；批间链 kept(上一批) ⊆ original(下一批)（多重集）；
最后一批 kept ⊆ 现主文件条目多重集（用去尾随换行的 content_sha256，
容忍尾部追加时上一条多吸收空行），差集为归档后新增并明报；
现主文件若仍等于最后一批归档前原文则判「归档中断」失败并提示重跑；
头部说明存在、其中索引 sha 与索引文件实际 sha 一致、剥掉说明后的
preamble 与索引记录的 base_preamble sha 一致。

用法：
  python3 scripts/changelog_archive.py            # dry-run，只报计划
  python3 scripts/changelog_archive.py --apply    # 真归档
  python3 scripts/changelog_archive.py --verify   # 校验零丢失
  python3 scripts/changelog_archive.py --selftest # 临时目录自测
"""

from __future__ import annotations

import argparse
import collections
import datetime
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path

NOTICE_START = "<!-- CHANGELOG-ARCHIVE-NOTICE:START -->"
NOTICE_END = "<!-- CHANGELOG-ARCHIVE-NOTICE:END -->"
INDEX_NAME = "更新记录索引.json"
LOCK_NAME = ".changelog_archive.lock"
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
SELECTION_RULE = (
    "eligible: rank_date >= as_of - keep_days; rank key: "
    "(rank_date desc, min(index, n-1-index) asc, index asc); "
    "keep top keep_entries, then trim lowest-ranked while file > max_keep_bytes"
)


class ArchiveError(Exception):
    pass


class ConcurrentModification(ArchiveError):
    pass


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Entry:
    __slots__ = ("index", "raw", "title", "date", "date_ambiguous", "rank_date")

    def __init__(self, index: int, raw: bytes):
        self.index = index
        self.raw = raw
        first_line = raw.split(b"\n", 1)[0].decode("utf-8").rstrip("\r")
        self.title = first_line[3:].strip() if first_line.startswith("## ") else first_line[2:].strip()
        dates: list[datetime.date] = []
        for m in DATE_RE.finditer(self.title):
            try:
                d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                continue
            if d not in dates:
                dates.append(d)
        self.date = dates[0] if dates else None
        self.date_ambiguous = len(dates) > 1
        self.rank_date = self.date  # 无日期时由 assign_rank_dates 借邻

    @property
    def sha256(self) -> str:
        return sha256_hex(self.raw)

    @property
    def content_sha256(self) -> str:
        # 去尾随换行：尾部追加新条目时上一条会多吸收一个空行，精确 sha 随之
        # 变化；留仓条目在现文件中的存续核对用此值，归档 gz 仍逐字精确核对。
        return sha256_hex(self.raw.rstrip(b"\r\n"))

    @property
    def nbytes(self) -> int:
        return len(self.raw)

    def to_index(self) -> dict:
        return {
            "index": self.index,
            "title": self.title,
            "date": self.date.isoformat() if self.date else None,
            "rank_date": self.rank_date.isoformat() if self.rank_date else None,
            "date_ambiguous": self.date_ambiguous,
            "sha256": self.sha256,
            "content_sha256": self.content_sha256,
            "bytes": self.nbytes,
        }


def parse_changelog(data: bytes) -> tuple[bytes, list[Entry]]:
    """按行首 '## ' 切条目（跳过围栏代码块内的伪标题），二进制切片保原文。

    返回 (preamble_bytes, entries)；preamble 是首条 ## 之前的全部字节。
    条目 raw 从其 '## ' 行首到下一条行首（或 EOF），含尾随空行，逐字。
    """
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ArchiveError(f"文件不是合法 UTF-8，中止不猜编码: {e}") from e
    lines = data.splitlines(keepends=True)
    starts: list[int] = []  # 每条的字节偏移
    offset = 0
    fence: bytes | None = None
    for line in lines:
        stripped = line.lstrip()
        if fence is None and (stripped.startswith(b"```") or stripped.startswith(b"~~~")):
            fence = stripped[:3]
        elif fence is not None and stripped.startswith(fence):
            fence = None
        elif fence is None and (line.startswith(b"## ") or line.rstrip(b"\r\n") == b"##"):
            starts.append(offset)
        offset += len(line)
    if not starts:
        return data, []
    preamble = data[: starts[0]]
    entries = []
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else len(data)
        entries.append(Entry(i, data[s:e]))
    return preamble, entries


def assign_rank_dates(entries: list[Entry]) -> None:
    n = len(entries)
    for i, entry in enumerate(entries):
        if entry.date is not None:
            entry.rank_date = entry.date
            continue
        # 前半向右、后半向左（朝中间旧方向借）；找不到再反向；全无日期用 date.min
        step = 1 if i < n / 2 else -1
        found = None
        for direction in (step, -step):
            j = i + direction
            while 0 <= j < n:
                if entries[j].date is not None:
                    found = entries[j].date
                    break
                j += direction
            if found is not None:
                break
        entry.rank_date = found if found is not None else datetime.date.min


def plan_selection(
    entries: list[Entry],
    as_of: datetime.date,
    keep_days: int,
    keep_entries: int,
    max_keep_bytes: int,
    header_len: int,
) -> tuple[list[Entry], list[Entry]]:
    """返回 (kept 按原序, archived 按原序)。header_len 为新 preamble 长度估计，
    字节上限的精确收口在 build 循环里再验一遍。"""
    n = len(entries)
    cutoff = as_of - datetime.timedelta(days=keep_days)
    eligible = [e for e in entries if e.rank_date >= cutoff]
    ranked = sorted(
        eligible,
        key=lambda e: (-e.rank_date.toordinal(), min(e.index, n - 1 - e.index), e.index),
    )
    kept_ranked = ranked[:keep_entries]
    while len(kept_ranked) > 1 and header_len + sum(e.nbytes for e in kept_ranked) > max_keep_bytes:
        kept_ranked.pop()  # 末尾是排序最低者
    kept_idx = {e.index for e in kept_ranked}
    kept = [e for e in entries if e.index in kept_idx]
    archived = [e for e in entries if e.index not in kept_idx]
    return kept, archived


def strip_notice(preamble: bytes) -> bytes:
    """剥掉归档说明块（标记行到标记行 + 其后一个空行），还原 base preamble。"""
    start_marker = NOTICE_START.encode()
    end_marker = NOTICE_END.encode()
    s = preamble.find(start_marker)
    if s < 0:
        return preamble
    # 回退到标记行行首
    line_start = preamble.rfind(b"\n", 0, s) + 1
    e = preamble.find(end_marker, s)
    if e < 0:
        return preamble
    nl = preamble.find(b"\n", e)
    after = len(preamble) if nl < 0 else nl + 1
    if preamble[after : after + 1] == b"\n":
        after += 1  # 插入时多加的那个空行
    return preamble[:line_start] + preamble[after:]


def insert_notice(base_preamble: bytes, notice_block: bytes) -> bytes:
    """把说明块插到首行标题（及其后空行）之后；strip_notice 可精确还原。"""
    block = notice_block + b"\n"  # 块后一个空行
    if not base_preamble:
        return block
    first_nl = base_preamble.find(b"\n")
    if first_nl >= 0 and base_preamble.startswith(b"# "):
        pos = first_nl + 1
        if base_preamble[pos : pos + 1] == b"\n":
            pos += 1
        return base_preamble[:pos] + block + base_preamble[pos:]
    return block + base_preamble


def build_notice(
    *,
    keep_days: int,
    keep_entries: int,
    max_keep_bytes: int,
    kept_count: int,
    archived_total: int,
    archive_rel: str,
    index_rel: str,
    index_sha256: str,
) -> bytes:
    text = (
        f"{NOTICE_START}\n"
        f"> **归档说明**：本文件只保留最新 {kept_count} 条（双口径取严：近 {keep_days} 天内"
        f" 且 最多 {keep_entries} 条 且 ≤{max_keep_bytes} 字节；同日期时离文件头/尾越近越新，"
        f"规则见 `scripts/changelog_archive.py`）。更早的 {archived_total} 条已归档到"
        f" `{archive_rel}`（gzip，解压即原文逐字），索引 `{index_rel}`"
        f"（sha256: {index_sha256}）含每条标题/日期/sha256/字节与原文件 sha256。"
        f"校验零丢失：`python3 scripts/changelog_archive.py --verify`。"
        f"新条目请加在说明块之后（文件头或尾均可），勿插到说明块之前。\n"
        f"{NOTICE_END}\n"
    )
    return text.encode("utf-8")


def gzip_deterministic(plain: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", compresslevel=9, mtime=0, fileobj=buf) as gz:
        gz.write(plain)
    return buf.getvalue()


def fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path: Path, data: bytes) -> None:
    # mkstemp 默认 0600：保留原文件权限，新文件 0644，避免替换后他人读不了
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        fsync_dir(path.parent)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def serialize_index(index: dict) -> bytes:
    return (json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def load_index(index_path: Path) -> dict | None:
    if not index_path.exists():
        return None
    try:
        index = json.loads(index_path.read_bytes().decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise ArchiveError(f"索引 {index_path} 解析失败，中止不覆盖: {e}") from e
    if not isinstance(index, dict) or not isinstance(index.get("batches"), list):
        raise ArchiveError(f"索引 {index_path} 结构异常（缺 batches 列表），中止不覆盖")
    return index


def relpath(target: Path, start: Path) -> str:
    return os.path.relpath(target, start)


class Plan:
    """一次归档的完整计划（dry-run 与 apply 共用同一构建，保证所见即所写）。"""

    def __init__(self, changelog: Path, archive_dir: Path, args: argparse.Namespace):
        self.changelog = changelog
        self.archive_dir = archive_dir
        self.args = args
        self.data = changelog.read_bytes()
        self.orig_sha = sha256_hex(self.data)
        preamble, entries = parse_changelog(self.data)
        self.preamble = preamble
        self.base_preamble = strip_notice(preamble)
        self.entries = entries
        assign_rank_dates(entries)
        self.as_of = args.as_of
        self._build()

    def _build(self) -> None:
        args = self.args
        # 先用保守 header 估计选留，再精确构建；超字节上限则逐条淘汰最低排序者重建
        header_estimate = len(self.base_preamble) + 2048
        kept, archived = plan_selection(
            self.entries, self.as_of, args.keep_days, args.keep_entries,
            args.max_keep_bytes, header_estimate,
        )
        while True:
            self.kept, self.archived = kept, archived
            if not archived:
                self.plain = b""
                self.gz_bytes = b""
                self.archive_name = None
                self.new_data = self.data
                self.index_candidate = None
                return
            self.plain = b"".join(e.raw for e in archived)
            self.plain_sha = sha256_hex(self.plain)
            self.gz_bytes = gzip_deterministic(self.plain)
            self.gz_sha = sha256_hex(self.gz_bytes)
            actual_dates = [e.date for e in archived if e.date is not None]
            d_lo = min(actual_dates) if actual_dates else self.as_of
            d_hi = max(actual_dates) if actual_dates else self.as_of
            self.archive_name = (
                f"更新记录-{d_lo:%Y%m%d}-{d_hi:%Y%m%d}-{self.plain_sha[:8]}.md.gz"
            )
            self.batch = {
                "batch_id": self.archive_name[: -len(".md.gz")],
                "created_at": args.now,
                "as_of": self.as_of.isoformat(),
                "keep_days": args.keep_days,
                "keep_entries": args.keep_entries,
                "max_keep_bytes": args.max_keep_bytes,
                "selection_rule": SELECTION_RULE,
                "original_file_sha256": self.orig_sha,
                "original_file_bytes": len(self.data),
                "original_entry_count": len(self.entries),
                "base_preamble_sha256": sha256_hex(self.base_preamble),
                "base_preamble_bytes": len(self.base_preamble),
                "archive_file": self.archive_name,
                "archive_file_sha256": self.gz_sha,
                "archive_file_bytes": len(self.gz_bytes),
                "archive_plain_sha256": self.plain_sha,
                "archive_plain_bytes": len(self.plain),
                "archived_entry_count": len(archived),
                "kept_entry_count": len(kept),
                "archived_entries": [e.to_index() for e in archived],
                "kept_entries": [e.to_index() for e in kept],
            }
            # 索引候选：旧批次原样保留 + 本批（去重在 apply 时按现有索引判定，
            # dry-run 时按磁盘现有索引同样判定，保证计划与实写一致）
            existing = load_index(self.archive_dir / INDEX_NAME)
            batches = list(existing["batches"]) if existing else []
            already = any(
                b.get("original_file_sha256") == self.orig_sha
                and b.get("archive_plain_sha256") == self.plain_sha
                for b in batches
            )
            self.batch_already_indexed = already
            if not already:
                batches.append(self.batch)
            archived_total = sum(b.get("archived_entry_count", 0) for b in batches)
            self.index_candidate = {
                "version": 1,
                "tool": "scripts/changelog_archive.py",
                "changelog_file": self.changelog.name,
                "batches": batches,
            }
            index_bytes = serialize_index(self.index_candidate)
            self.index_bytes = index_bytes
            self.index_sha = sha256_hex(index_bytes)
            notice = build_notice(
                keep_days=args.keep_days,
                keep_entries=args.keep_entries,
                max_keep_bytes=args.max_keep_bytes,
                kept_count=len(kept),
                archived_total=archived_total,
                archive_rel=relpath(self.archive_dir / self.archive_name, self.changelog.parent),
                index_rel=relpath(self.archive_dir / INDEX_NAME, self.changelog.parent),
                index_sha256=self.index_sha,
            )
            new_preamble = insert_notice(self.base_preamble, notice)
            self.new_data = new_preamble + b"".join(e.raw for e in kept)
            if len(self.new_data) <= args.max_keep_bytes or len(kept) <= 1:
                return
            # 精确字节仍超限：淘汰排序最低的留仓条目后重建
            n = len(self.entries)
            lowest = max(
                kept,
                key=lambda e: (-e.rank_date.toordinal(), min(e.index, n - 1 - e.index), e.index),
            )
            kept = [e for e in kept if e.index != lowest.index]
            archived = sorted(archived + [lowest], key=lambda e: e.index)

    def summary(self) -> dict:
        kept_dates = collections.Counter(
            e.date.isoformat() if e.date else None for e in self.kept
        )
        archived_dates = collections.Counter(
            e.date.isoformat() if e.date else None for e in self.archived
        )
        return {
            "file": str(self.changelog),
            "original_bytes": len(self.data),
            "original_sha256": self.orig_sha,
            "original_entries": len(self.entries),
            "kept_entries": len(self.kept),
            "kept_bytes": sum(e.nbytes for e in self.kept),
            "kept_indices": [e.index for e in self.kept],
            "kept_dates": {str(k): v for k, v in sorted(kept_dates.items(), key=lambda kv: str(kv[0]))},
            "archived_entries": len(self.archived),
            "archived_dates": {str(k): v for k, v in sorted(archived_dates.items(), key=lambda kv: str(kv[0]))},
            "undated_total": sum(1 for e in self.entries if e.date is None),
            "undated_kept": sum(1 for e in self.kept if e.date is None),
            "archive_file": self.archive_name,
            "archive_plain_bytes": len(self.plain),
            "archive_plain_sha256": getattr(self, "plain_sha", None),
            "archive_gz_bytes": len(self.gz_bytes),
            "archive_gz_sha256": getattr(self, "gz_sha", None),
            "new_file_bytes": len(self.new_data),
            "new_file_sha256": sha256_hex(self.new_data),
            "index_sha256": getattr(self, "index_sha", None),
            "batch_already_indexed": getattr(self, "batch_already_indexed", False),
            "as_of": self.as_of.isoformat(),
            "keep_days": self.args.keep_days,
            "keep_entries": self.args.keep_entries,
            "max_keep_bytes": self.args.max_keep_bytes,
        }


def do_apply(changelog: Path, archive_dir: Path, args: argparse.Namespace,
             _before_main_replace=None) -> dict:
    plan = Plan(changelog, archive_dir, args)
    if not plan.archived:
        return {"status": "noop", "reason": "无可归档条目（已归档过或全部在留仓口径内）",
                **plan.summary()}
    archive_dir.mkdir(parents=True, exist_ok=True)
    lock_path = archive_dir / LOCK_NAME
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as e:
        raise ArchiveError(
            f"锁文件已存在 {lock_path}：另一个归档进程在跑，或上次崩溃残留；"
            "确认无进程后手动删除再重试"
        ) from e
    try:
        os.write(lock_fd, f"{os.getpid()}\n".encode())
        os.close(lock_fd)
        # 持锁后重读重规划，消除规划与加锁之间的窗口
        plan = Plan(changelog, archive_dir, args)
        if not plan.archived:
            return {"status": "noop", "reason": "持锁重读后无可归档条目", **plan.summary()}

        index_path = archive_dir / INDEX_NAME
        prev_index_bytes = index_path.read_bytes() if index_path.exists() else None

        # 3. 写 .gz（内容寻址，已存在则验 sha 一致后复用）
        gz_path = archive_dir / plan.archive_name
        if gz_path.exists():
            if sha256_hex(gz_path.read_bytes()) != plan.gz_sha:
                raise ArchiveError(f"归档文件已存在但 sha 不符（损坏或撞名），中止: {gz_path}")
        else:
            atomic_write(gz_path, plan.gz_bytes)
        # 回读验解压
        plain_back = gzip.decompress(gz_path.read_bytes())
        if sha256_hex(plain_back) != plan.plain_sha:
            raise ArchiveError(f"归档文件回读解压 sha 不符，中止（主文件未动）: {gz_path}")

        # 4. 原子写索引（主文件替换之前，崩溃可重跑去重自愈）
        atomic_write(index_path, plan.index_bytes)

        # 5-7. 主文件 tmp -> 复核 orig_sha -> replace；不符回滚索引并中止
        fd, tmp = tempfile.mkstemp(dir=str(changelog.parent), prefix=changelog.name + ".tmp-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(plan.new_data)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, changelog.stat().st_mode & 0o777)
            if _before_main_replace is not None:
                _before_main_replace()  # 仅自测注入并发追加
            current_sha = sha256_hex(changelog.read_bytes())
            if current_sha != plan.orig_sha:
                raise ConcurrentModification(
                    f"主文件在归档期间被并发修改（sha {plan.orig_sha[:12]}… -> "
                    f"{current_sha[:12]}…），中止不覆盖；索引已回滚，"
                    f".gz 留作内容寻址孤儿 {plan.archive_name}，重跑 --apply 即可"
                )
            os.replace(tmp, changelog)
            tmp = None
            fsync_dir(changelog.parent)
        except BaseException:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            # 回滚索引到归档前状态（主文件未被本工具替换时才走到这里）
            try:
                if prev_index_bytes is None:
                    index_path.unlink(missing_ok=True)
                else:
                    atomic_write(index_path, prev_index_bytes)
            except OSError:
                pass
            raise
        return {"status": "applied", **plan.summary()}
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def do_verify(changelog: Path, archive_dir: Path) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    index_path = archive_dir / INDEX_NAME
    index = load_index(index_path)
    if index is None:
        return {"status": "fail", "errors": [f"索引不存在: {index_path}"], "warnings": []}
    index_bytes = index_path.read_bytes()
    index_sha = sha256_hex(index_bytes)
    batches = index["batches"]
    if not batches:
        errors.append("索引 batches 为空")

    data = changelog.read_bytes()
    preamble, entries = parse_changelog(data)
    assign_rank_dates(entries)
    main_multiset = collections.Counter(e.content_sha256 for e in entries)

    prev_kept: collections.Counter | None = None
    indexed_gz: set[str] = set()
    for bi, batch in enumerate(batches):
        tag = f"批次{bi + 1}({batch.get('batch_id')})"
        archived_idx = batch.get("archived_entries", [])
        kept_idx = batch.get("kept_entries", [])
        # 划分完整性：序号恰为 0..N-1 排列
        indices = sorted(e["index"] for e in archived_idx + kept_idx)
        if indices != list(range(batch.get("original_entry_count", -1))):
            errors.append(f"{tag}: kept+archived 序号不是 0..{batch.get('original_entry_count', 0) - 1} 的完整排列")
        if len(archived_idx) != batch.get("archived_entry_count"):
            errors.append(f"{tag}: archived_entry_count 与条目列表长度不符")
        if len(kept_idx) != batch.get("kept_entry_count"):
            errors.append(f"{tag}: kept_entry_count 与条目列表长度不符")
        # gz 与解压
        gz_name = batch.get("archive_file")
        indexed_gz.add(gz_name)
        gz_path = archive_dir / gz_name
        if not gz_path.exists():
            errors.append(f"{tag}: 归档文件缺失 {gz_path}")
        else:
            gz_bytes = gz_path.read_bytes()
            if sha256_hex(gz_bytes) != batch.get("archive_file_sha256"):
                errors.append(f"{tag}: .gz sha256 与索引不符")
            if len(gz_bytes) != batch.get("archive_file_bytes"):
                errors.append(f"{tag}: .gz 字节数与索引不符")
            try:
                plain = gzip.decompress(gz_bytes)
            except OSError as e:
                errors.append(f"{tag}: .gz 解压失败 {e}")
                plain = None
            if plain is not None:
                if sha256_hex(plain) != batch.get("archive_plain_sha256"):
                    errors.append(f"{tag}: 解压后 sha256 与索引不符")
                if len(plain) != batch.get("archive_plain_bytes"):
                    errors.append(f"{tag}: 解压后字节数与索引不符")
                _, plain_entries = parse_changelog(plain)
                got = [
                    (e.title, e.date.isoformat() if e.date else None, e.sha256, e.nbytes)
                    for e in plain_entries
                ]
                want = [
                    (e["title"], e["date"], e["sha256"], e["bytes"]) for e in archived_idx
                ]
                if got != want:
                    errors.append(f"{tag}: 解压条目（标题/日期/sha/字节/顺序）与索引 archived_entries 不一致")
        # 批间链：上一批 kept ⊆ 本批 original（多重集）
        original_multiset = collections.Counter(
            e.get("content_sha256", e["sha256"]) for e in archived_idx + kept_idx
        )
        if prev_kept is not None and prev_kept - original_multiset:
            errors.append(f"{tag}: 上一批留仓条目在本批原文件中缺失 {sum((prev_kept - original_multiset).values())} 条（链断裂）")
        prev_kept = collections.Counter(
            e.get("content_sha256", e["sha256"]) for e in kept_idx
        )
        if bi == len(batches) - 1:
            last = batch
            last_original = original_multiset
            last_kept = prev_kept

    additions = 0
    if batches:
        missing = last_kept - main_multiset
        if missing:
            errors.append(f"最后一批留仓条目在现主文件中缺失 {sum(missing.values())} 条")
        additions = sum((main_multiset - last_kept).values())
        if main_multiset == last_original and last.get("archived_entry_count", 0) > 0:
            errors.append("现主文件仍等于最后一批归档前原文：疑似归档中断（索引已写、主文件未换），重跑 --apply 可自愈")
        # 头部说明与 preamble
        preamble_text = preamble.decode("utf-8", errors="replace")
        if NOTICE_START not in preamble_text or NOTICE_END not in preamble_text:
            errors.append("主文件头部缺归档说明块")
        elif index_sha not in preamble_text:
            errors.append("头部说明中的索引 sha256 与索引文件实际 sha256 不一致（索引被改或说明过期）")
        if sha256_hex(strip_notice(preamble)) != last.get("base_preamble_sha256"):
            errors.append("剥掉说明后的 preamble 与索引 base_preamble_sha256 不一致")

    if archive_dir.exists():
        for gz in sorted(archive_dir.glob("*.md.gz")):
            if gz.name not in indexed_gz:
                warnings.append(f"未被索引引用的 .gz 孤儿（并发中止残留，无害）: {gz.name}")

    total_archived = sum(b.get("archived_entry_count", 0) for b in batches)
    result = {
        "status": "pass" if not errors else "fail",
        "errors": errors,
        "warnings": warnings,
        "batches": len(batches),
        "index_sha256": index_sha,
        "current_file_bytes": len(data),
        "current_entries": len(entries),
        "total_archived_entries": total_archived,
        "last_batch_original_entries": batches[-1].get("original_entry_count") if batches else None,
        "last_batch_kept_entries": batches[-1].get("kept_entry_count") if batches else None,
        "last_batch_archived_entries": batches[-1].get("archived_entry_count") if batches else None,
        "additions_since_last_archive": additions,
    }
    return result


def print_summary(title: str, summary: dict) -> None:
    print(f"== {title} ==")
    for key in (
        "status", "reason", "file", "as_of", "keep_days", "keep_entries", "max_keep_bytes",
        "original_bytes", "original_entries", "original_sha256",
        "kept_entries", "kept_bytes", "kept_dates", "kept_indices",
        "archived_entries", "archived_dates", "undated_total", "undated_kept",
        "archive_file", "archive_plain_bytes", "archive_plain_sha256",
        "archive_gz_bytes", "archive_gz_sha256",
        "new_file_bytes", "new_file_sha256", "index_sha256", "batch_already_indexed",
    ):
        if key in summary:
            print(f"{key}: {summary[key]}")


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" {detail}" if detail and not cond else ""))
        if not cond:
            failures.append(name)

    # notice 往返
    for base in (b"# \xe6\x9b\xb4\xe6\x96\xb0\xe8\xae\xb0\xe5\xbd\x95\n\n", b"", b"# T\n\nintro\n\n", b"intro\n\n"):
        notice = build_notice(keep_days=30, keep_entries=60, max_keep_bytes=200000,
                              kept_count=1, archived_total=2, archive_rel="docs/archive/x.gz",
                              index_rel="docs/archive/i.json", index_sha256="0" * 64)
        check(f"notice往返 base={base[:12]!r}", strip_notice(insert_notice(base, notice)) == base)

    def make_args(**over) -> argparse.Namespace:
        base = dict(keep_days=30, keep_entries=4, max_keep_bytes=200000,
                    as_of=datetime.date(2026, 12, 20), now="2026-12-20T22:48:00+08:00")
        base.update(over)
        return argparse.Namespace(**base)

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        changelog = root / "更新记录.md"
        archive_dir = root / "docs" / "archive"
        # 头 prepend 新、中间旧+无日期+围栏伪标题、尾 append 新；含一条重复文本
        body = (
            "# 更新记录\n\n"
            "## 2026-12-20 头新甲\n甲正文\n\n"
            "## 2026-12-20 头新乙\n乙正文\n\n"
            "## 2026-11-01 旧条目\n旧正文\n```\n## 围栏内伪标题不切分\n```\n\n"
            "## 无日期条目\n无日期正文\n\n"
            "## 2026-12-19 中间条目\n中间正文\n\n"
            "## 2026-12-20 重复条目\n重复正文\n\n"
            "## 2026-12-20 重复条目\n重复正文\n\n"
            "## 尾新条目（2026-12-20）\n尾正文\n"
        )
        changelog.write_bytes(body.encode())
        orig_sha = sha256_hex(changelog.read_bytes())

        # dry-run 零写入
        plan = Plan(changelog, archive_dir, make_args())
        check("dry-run不建归档目录", not archive_dir.exists())
        check("dry-run不改主文件", sha256_hex(changelog.read_bytes()) == orig_sha)
        check("围栏伪标题不切分（共8条）", len(plan.entries) == 8, f"got {len(plan.entries)}")
        check("留仓4条", len(plan.kept) == 4, f"kept={[e.index for e in plan.kept]}")
        # 排序：12-20 条目序号 0,1,5,6,7，dist 分别 0,1,2,1,0 -> 留 0,7,1,6（dist0,0,1,1，序号升序）
        check("双端选留序号", [e.index for e in plan.kept] == [0, 1, 6, 7],
              f"got {[e.index for e in plan.kept]}")
        check("无日期条目被归档且date=null",
              any(e.date is None for e in plan.archived))

        # apply + verify
        result = do_apply(changelog, archive_dir, make_args())
        check("apply成功", result["status"] == "applied")
        v = do_verify(changelog, archive_dir)
        check("verify通过", v["status"] == "pass", str(v["errors"]))
        check("verify零丢失计数", v["last_batch_original_entries"] == 8
              and v["last_batch_kept_entries"] == 4
              and v["last_batch_archived_entries"] == 4)
        _, kept_entries = parse_changelog(changelog.read_bytes())
        check("留仓原文逐字（重复条目只留一份）",
              [e.title for e in kept_entries] ==
              ["2026-12-20 头新甲", "2026-12-20 头新乙", "2026-12-20 重复条目", "尾新条目（2026-12-20）"])

        # 幂等：第二次 apply no-op，主文件与索引 sha 不变
        main_sha1 = sha256_hex(changelog.read_bytes())
        index_sha1 = sha256_hex((archive_dir / INDEX_NAME).read_bytes())
        result2 = do_apply(changelog, archive_dir, make_args())
        check("重复运行幂等no-op", result2["status"] == "noop")
        check("幂等不改主文件/索引",
              sha256_hex(changelog.read_bytes()) == main_sha1
              and sha256_hex((archive_dir / INDEX_NAME).read_bytes()) == index_sha1)
        check("幂等后verify仍通过", do_verify(changelog, archive_dir)["status"] == "pass")

        # 归档后追加新条目，verify 应报新增而非失败
        with open(changelog, "ab") as f:
            f.write("\n## 2026-12-20 归档后新增\n新正文\n".encode())
        v2 = do_verify(changelog, archive_dir)
        check("追加后verify通过且报新增1", v2["status"] == "pass"
              and v2["additions_since_last_archive"] == 1, str(v2))

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        changelog = root / "更新记录.md"
        archive_dir = root / "docs" / "archive"
        body = "# 更新记录\n\n" + "".join(
            f"## 2026-12-20 条目{i}\n正文{i}\n\n" for i in range(10)
        )
        changelog.write_bytes(body.encode())

        def concurrent_append() -> None:
            with open(changelog, "ab") as f:
                f.write("## 2026-12-20 并发追加\n并发正文\n".encode())

        try:
            do_apply(changelog, archive_dir, make_args(keep_entries=4),
                     _before_main_replace=concurrent_append)
            check("并发改动中止", False, "未抛异常")
        except ConcurrentModification:
            check("并发改动中止", True)
        _, entries_after = parse_changelog(changelog.read_bytes())
        check("并发追加未被覆盖（11条全在）", len(entries_after) == 11)
        check("中止后索引已回滚（不存在）", not (archive_dir / INDEX_NAME).exists())
        # 重跑应成功且 verify 通过（孤儿 gz 只警告）
        result = do_apply(changelog, archive_dir, make_args(keep_entries=4))
        check("中止后重跑apply成功", result["status"] == "applied")
        v = do_verify(changelog, archive_dir)
        check("重跑后verify通过", v["status"] == "pass", str(v["errors"]))

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        changelog = root / "更新记录.md"
        archive_dir = root / "docs" / "archive"
        body = "# 更新记录\n\n" + "".join(
            f"## 2026-12-20 大条目{i}\n" + "字" * 3000 + "\n\n" for i in range(10)
        )
        changelog.write_bytes(body.encode())
        plan = Plan(changelog, archive_dir,
                    make_args(keep_entries=60, max_keep_bytes=20000))
        check("字节上限淘汰至≤20000", len(plan.new_data) <= 20000,
              f"new={len(plan.new_data)} kept={len(plan.kept)}")
        # keep-days：超期条目即使条数未满也归档
        changelog.write_bytes(
            "# 更新记录\n\n## 2026-12-20 新\n新\n\n## 2026-10-01 超期\n旧\n".encode())
        plan2 = Plan(changelog, archive_dir, make_args(keep_entries=60))
        check("超keep-days条目归档", [e.index for e in plan2.archived] == [1])

    print(f"selftest: {'ALL PASS' if not failures else 'FAILURES ' + str(failures)}")
    return 0 if not failures else 1


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="更新记录归档压缩（默认 dry-run）")
    parser.add_argument("--file", type=Path, default=repo_root / "更新记录.md",
                        help="更新记录文件（默认仓库根 更新记录.md）")
    parser.add_argument("--archive-dir", type=Path, default=repo_root / "docs" / "archive",
                        help="归档目录（默认 docs/archive）")
    parser.add_argument("--keep-days", type=int, default=30, help="留仓天数口径（默认30）")
    parser.add_argument("--keep-entries", type=int, default=60, help="留仓条数上限（默认60）")
    parser.add_argument("--max-keep-bytes", type=int, default=200000,
                        help="留仓后文件字节上限（默认200000）")
    parser.add_argument("--as-of", type=datetime.date.fromisoformat,
                        default=datetime.date.today(), help="基准日期 YYYY-MM-DD（默认今天）")
    parser.add_argument("--now", default=datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                        help="索引 created_at（默认当前时间）")
    parser.add_argument("--apply", action="store_true", help="真写入（默认 dry-run 零写入）")
    parser.add_argument("--verify", action="store_true", help="校验归档零丢失（只读）")
    parser.add_argument("--selftest", action="store_true", help="临时目录自测")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()
    changelog = args.file
    archive_dir = args.archive_dir
    try:
        if args.verify:
            result = do_verify(changelog, archive_dir)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"verify: {result['status']}")
                for k, v in result.items():
                    if k not in ("status", "errors", "warnings"):
                        print(f"{k}: {v}")
                for w in result["warnings"]:
                    print(f"WARNING {w}")
                for e in result["errors"]:
                    print(f"ERROR {e}")
            return 0 if result["status"] == "pass" else 1
        if args.apply:
            result = do_apply(changelog, archive_dir, args)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print_summary("apply 结果", result)
            return 0
        plan = Plan(changelog, archive_dir, args)
        summary = {"status": "dry-run（未写任何文件）", **plan.summary()}
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print_summary("dry-run 计划（--apply 才写）", summary)
        return 0
    except ConcurrentModification as e:
        print(f"中止（并发修改）: {e}", file=sys.stderr)
        return 3
    except ArchiveError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

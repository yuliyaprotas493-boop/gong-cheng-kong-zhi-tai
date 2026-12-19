"""execution_loop_coverage.py — execution_loop.py 第二刀抽出的批次覆盖判定簇（外审修复9）。

自 scripts/execution_loop.py 逐字搬移（行为零变化）：监督核验 detail 的
成员提及/显式未覆盖/覆盖复算（指南落地8 口径）。仅依赖 re 与簇内互调，
纯文本判定、无 IO/时钟/账本读写。常量 _NEG_COVER_FORMS 单源在本模块，
execution_loop import re-export 全部 7 名，原入口与外部 import 路径不变。
本模块不反向 import execution_loop，无循环导入；import 时无副作用。
已知边界：monkeypatch execution_loop._explicit_uncovered 等旧模块名不会
影响本模块内部互调（全仓 grep 零此类打桩点，现行行为零变化，同第一刀口径）。
"""
import re

__all__ = [
    "_id_mentioned", "_NEG_COVER_FORMS", "_explicit_uncovered",
    "_mention_covered", "_check_coverage", "_uncovered_marked",
    "_record_coverage",
]


def _id_mentioned(text, mid):
    """成员 id 边界精确匹配（指南落地8）：id 前后不得紧贴
    [A-Za-z0-9_-]，B-m10 的提及不算覆盖 B-m1（子串误判堵死）；
    中文紧贴（B-m1已开工）算提及。"""
    if not mid:
        return False
    return re.search(r"(?<![A-Za-z0-9_-])" + re.escape(str(mid))
                     + r"(?![A-Za-z0-9_-])", str(text or "")) is not None


_NEG_COVER_FORMS = ("未覆盖", "未核", "没核", "未检查", "没检查")


def _explicit_uncovered(members, detail):
    """显式未覆盖集（指南落地8返工条件1）：「未覆盖：…」段点名
    ∪「<id>未覆盖/未核/没核/未检查/没检查」紧贴形（否定形只认
    紧贴闭类，不扩自由语义猜测）。按成员原序返回。"""
    members = [str(m) for m in (members or [])]
    text = str(detail or "")
    explicit = set()
    for seg in re.findall(r"未覆盖([^；;。\n]*)", text):
        for m in members:
            if _id_mentioned(seg, m):
                explicit.add(m)
    for m in members:
        if re.search(r"(?<![A-Za-z0-9_-])" + re.escape(m)
                     + r"\s*(?:" + "|".join(_NEG_COVER_FORMS) + r")",
                     text):
            explicit.add(m)
    return [m for m in members if m in explicit]


def _mention_covered(members, detail):
    """detail 提及覆盖（剔除未覆盖段与否定紧贴形后边界精确匹配；
    否定紧贴形先剔，防「<id>未覆盖」剔段后残留 id 误判提及）。"""
    members = [str(m) for m in (members or [])]
    cleaned = str(detail or "")
    for m in members:
        cleaned = re.sub(r"(?<![A-Za-z0-9_-])" + re.escape(m)
                         + r"\s*(?:" + "|".join(_NEG_COVER_FORMS) + r")",
                         "", cleaned)
    cleaned = re.sub(r"未覆盖[^；;。\n]*", "", cleaned)
    return [m for m in members if _id_mentioned(cleaned, m)]


def _check_coverage(members, detail, checked=None):
    """逐路核验覆盖复算（指南落地8+返工条件1）：覆盖=(detail 提及
    ∪ 结构化 checked 声明) − 显式未覆盖集（显式未覆盖成员不算
    覆盖，否定紧贴形不算覆盖）。返回 (覆盖, 未覆盖) 均按成员
    原序。旧核验记录无覆盖字段时同口径按 detail 复算。heartbeat
    入账前另对显式未覆盖与提及/checked 相交作矛盾拒绝。"""
    members = [str(m) for m in (members or [])]
    explicit = set(_explicit_uncovered(members, detail))
    declared = {str(x).strip() for x in (checked or []) if str(x).strip()}
    mentioned = set(_mention_covered(members, detail))
    covered = [m for m in members
               if (m in declared or m in mentioned)
               and m not in explicit]
    uncovered = [m for m in members if m not in covered]
    return covered, uncovered


def _uncovered_marked(detail, uncovered, members=None):
    """未覆盖明标判定：每个未覆盖成员都被显式未覆盖集点名
    （「未覆盖：ids」段或否定紧贴形）；只写「未覆盖：无」而实际
    有未覆盖成员不算明标（伪造堵死）。"""
    if not uncovered:
        return True
    marked = set(_explicit_uncovered(
        list(members) if members is not None else list(uncovered),
        detail))
    return all(m in marked for m in uncovered)


def _record_coverage(members, record):
    """一条核验记录的覆盖（返工条件1）：覆盖字段/detail 提及与
    detail 显式未覆盖矛盾时以未覆盖为准（显式未覆盖成员不算
    覆盖、close 拒）；记录自报未覆盖成员同样不算覆盖。旧记录
    无覆盖字段按 detail 同口径复算（旧批次兼容）。"""
    members = [str(m) for m in (members or [])]
    if not isinstance(record, dict):
        return [], list(members)
    explicit = set(_explicit_uncovered(members, record.get("detail")))
    decl_unc = record.get("未覆盖成员")
    if isinstance(decl_unc, list):
        explicit |= {str(x).strip() for x in decl_unc if str(x).strip()}
    cov = record.get("覆盖成员")
    if isinstance(cov, list):
        covset = {str(x).strip() for x in cov}
        covered = [m for m in members
                   if m in covset and m not in explicit]
    else:
        base, _unc = _check_coverage(members, record.get("detail"))
        covered = [m for m in base if m not in explicit]
    return covered, [m for m in members if m not in covered]

"""源费用增量口径（整改2路4，自 cost_ledger 抽出守棘轮）。"""


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def source_cost_deltas(rows):
    """每行源费用的增量: 源 costUsd 是会话累计值, 不是每次新增。

    新行 sourceCostUsd 已是增量、sourceCostCumulativeUsd 存累计原值;
    旧行 sourceCostUsd 本身是累计, 按 (agent,sessionId,source) 与上一
    累计做差 (首次取全额, 回退按重置快照取全额)。返回 {行下标: 增量}。
    """
    last, out = {}, {}
    for i, r in enumerate(rows):
        if not r.get("countInTotals"):
            continue
        cum = _num(r.get("sourceCostCumulativeUsd"))
        val = _num(r.get("sourceCostUsd"))
        if cum is None and val is None:
            continue
        key = (r.get("agent"), r.get("sessionId"), r.get("source"))
        if cum is not None:
            out[i] = float(val) if val is not None else 0.0
            last[key] = float(cum)
        elif r.get("source") != "sessions-live.json":
            out[i] = float(val)  # 非累计来源按行原样, 不误做差
        else:
            prev = last.get(key)
            out[i] = float(val) if prev is None or val < prev else float(val) - prev
            last[key] = float(val)
    return out



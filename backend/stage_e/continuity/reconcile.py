"""结果不明步骤/调用的人工核对落账（D5 口径）。

只有两类结论可写入：
- not_executed：核对者能证明该步骤没有产生任何效果（例如本地纯计算步骤
  没有输出文件、调用可证明未发出）→ 步骤回到 pending，允许重新调度；
- completed：核对者找到了产物/回执 → 步骤记 done，必须给出存在的证据文件。
核对必须写明 reviewed_by 与 reason，作为 decision 记入胶囊，可追溯。
本模块不自行判断“是否已执行”，判断由核对者负责。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .canonical import canonical_bytes, sha256_file
from .capsule import CapsuleError, _safe_join, put_blob, seal
from .resume import load_latest


def reconcile(root: Path, *, step_id: str, outcome: str, reviewed_by: str, reason: str,
              artifacts_base: Path, evidence: str | None = None) -> dict:
    if outcome not in ("not_executed", "completed"):
        raise CapsuleError("outcome must be not_executed or completed")
    if not reviewed_by.strip() or not reason.strip():
        raise CapsuleError("reviewed_by and reason are required")
    capsule = load_latest(root)
    step = next((s for s in capsule["steps"] if s["id"] == step_id), None)
    if step is None:
        raise CapsuleError(f"unknown step {step_id}")
    if step["state"] not in ("running", "unknown"):
        raise CapsuleError(f"step {step_id} is {step['state']}, not awaiting reconciliation")
    draft = json.loads(canonical_bytes(capsule))
    target = next(s for s in draft["steps"] if s["id"] == step_id)
    if outcome == "not_executed":
        target["state"] = "pending"
    else:
        if not evidence:
            raise CapsuleError("completed reconciliation requires evidence path")
        p = _safe_join(Path(artifacts_base), evidence)
        if not p.is_file():
            raise CapsuleError(f"evidence not found: {evidence}")
        target["state"] = "done"
        target["output_blob"] = put_blob(root, p.read_bytes())
        target["evidence"] = sorted(set(target.get("evidence", [])) | {evidence})
    draft["decisions"].append({
        "id": f"reconcile-{step_id}-{capsule['seq'] + 1}",
        "text": f"核对 {step_id}：{outcome}；理由：{reason}",
        "by": reviewed_by, "at": int(time.time())})
    arts = []
    base = Path(artifacts_base)
    if base.exists():
        for p in sorted(base.iterdir()):
            if p.is_file() and p.name != "session-log.jsonl" and not p.name.startswith("."):
                arts.append({"path": p.name, "role": "task-output"})
    draft["artifacts"] = arts
    return seal(root, draft, artifacts_base=artifacts_base)

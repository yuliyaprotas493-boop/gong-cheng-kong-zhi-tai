#!/usr/bin/env python3
"""stage-e continuity CLI.

  python3 -m stage_e.continuity.cli seal    --root R --draft draft.json [--repo .] [--artifacts-base DIR]
  python3 -m stage_e.continuity.cli resume  --root R --artifacts-base DIR [--repo .] [--since-seq N] [--json]
  python3 -m stage_e.continuity.cli verify-chain --root R
  python3 -m stage_e.continuity.cli compact --root R [--keep 3] [--apply]
  python3 -m stage_e.continuity.cli prune-blobs --root R [--apply]
  python3 -m stage_e.continuity.cli footprint --root R
  python3 -m stage_e.continuity.cli reconcile --root R --artifacts-base DIR --step S3 \
      --outcome not_executed|completed --by NAME --reason TEXT [--evidence PATH]
  python3 -m stage_e.continuity.cli verify  --spec spec.json [--report out.json]

exit: 0 ok / 1 verification failed or needs decision / 2 integrity or input error
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "stage_e.continuity"

from . import compact as compact_mod
from .canonical import canonical_bytes
from .capsule import CapsuleError, seal, verify_chain
from .resume import ResumeError, resume
from .verify import verify


def _dump(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="stage-e-continuity")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seal"); s.add_argument("--root", required=True); s.add_argument("--draft", required=True)
    s.add_argument("--repo"); s.add_argument("--artifacts-base")
    r = sub.add_parser("resume"); r.add_argument("--root", required=True); r.add_argument("--artifacts-base", required=True)
    r.add_argument("--repo"); r.add_argument("--source-base"); r.add_argument("--since-seq", type=int)
    r.add_argument("--json", action="store_true")
    v = sub.add_parser("verify-chain"); v.add_argument("--root", required=True)
    c = sub.add_parser("compact"); c.add_argument("--root", required=True); c.add_argument("--keep", type=int, default=3)
    c.add_argument("--apply", action="store_true")
    p = sub.add_parser("prune-blobs"); p.add_argument("--root", required=True); p.add_argument("--apply", action="store_true")
    f = sub.add_parser("footprint"); f.add_argument("--root", required=True)
    k = sub.add_parser("reconcile"); k.add_argument("--root", required=True); k.add_argument("--artifacts-base", required=True)
    k.add_argument("--step", required=True); k.add_argument("--outcome", required=True, choices=["not_executed", "completed"])
    k.add_argument("--by", required=True); k.add_argument("--reason", required=True); k.add_argument("--evidence")
    x = sub.add_parser("verify"); x.add_argument("--spec", required=True); x.add_argument("--report")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "seal":
            draft = json.loads(Path(a.draft).read_text("utf-8"))
            cap = seal(Path(a.root), draft, repo=Path(a.repo) if a.repo else None,
                       artifacts_base=Path(a.artifacts_base) if a.artifacts_base else None)
            _dump({"seq": cap["seq"], "integrity": cap["integrity"], "prev": cap["prev"]})
            return 0
        if a.cmd == "resume":
            rep = resume(Path(a.root), artifacts_base=Path(a.artifacts_base),
                         repo=Path(a.repo) if a.repo else None,
                         source_base=Path(a.source_base) if a.source_base else None,
                         since_seq=a.since_seq)
            if a.json:
                _dump(rep)
            else:
                sys.stdout.write(rep["brief"])
            return 0 if rep["status"] in ("continue", "complete", "waiting") else 1
        if a.cmd == "verify-chain":
            rep = verify_chain(Path(a.root)); _dump(rep)
            return 0 if rep["ok"] else 2
        if a.cmd == "compact":
            _dump(compact_mod.compact(Path(a.root), keep=a.keep, apply=a.apply)); return 0
        if a.cmd == "prune-blobs":
            _dump(compact_mod.prune_orphan_blobs(Path(a.root), apply=a.apply)); return 0
        if a.cmd == "footprint":
            _dump(compact_mod.footprint(Path(a.root))); return 0
        if a.cmd == "reconcile":
            from .reconcile import reconcile
            cap = reconcile(Path(a.root), step_id=a.step, outcome=a.outcome, reviewed_by=a.by,
                            reason=a.reason, artifacts_base=Path(a.artifacts_base), evidence=a.evidence)
            _dump({"seq": cap["seq"], "integrity": cap["integrity"]})
            return 0
        if a.cmd == "verify":
            spec = json.loads(Path(a.spec).read_text("utf-8"))
            rep = verify(spec, report_path=Path(a.report) if a.report else None)
            _dump({k: rep[k] for k in ("verdict", "failing", "efficiency", "capsule")})
            return 0 if rep["verdict"] == "PASS" else 1
    except (CapsuleError, ResumeError) as e:
        sys.stderr.write(f"continuity error: {e}\n")
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

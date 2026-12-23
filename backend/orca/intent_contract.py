"""Local registration only. Run python3 intent_contract.py --policy /absolute/file.json.

An owner-only 0600 JSON file contains exactly mode (discuss, suggest or
execute), grant (the fields of intent_entry.Grant), and contract (the approved
text DAG). The grant carries the original contract_digest. No stdin, model,
scheduler, enrollment, dynamic material lookup or acceptance.
"""
import json
import os
from pathlib import Path
import stat
import sys
import time

import intent_entry
from channel_tasks import goal_contract, text_organization
from delegated_materials import _file


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate policy key")
    return obj


def register(path):
    if "SSH_ORIGINAL_COMMAND" in os.environ:
        raise PermissionError("local registration only")
    path = Path(path)
    raw, stamp = _file(path, 1024 * 1024)
    policy = json.loads(raw, object_pairs_hook=_unique)
    if set(policy) != {"mode", "grant", "contract"} or policy["mode"] not in ("discuss", "suggest", "execute"):
        raise ValueError("invalid local policy")
    grant = intent_entry.Grant(**policy["grant"])
    db, contract = Path(grant.ledger), policy["contract"]
    info = db.lstat()
    if (str(db.resolve(strict=True)) != grant.ledger or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1 or info.st_uid != os.getuid()):
        raise PermissionError("original owner ledger required")
    if (contract.get("allowSubscription", False) is not False
            or {"images", "imageScope", "contextFiles"} & contract.keys()
            or grant.contract_digest != intent_entry.digest(contract)):
        raise ValueError("approved free text contract required")
    goal_contract.validate(contract, text_organization.permits)
    if (type(grant.expires) is not int or grant.expires < contract["expiresAt"]
            or time.time() >= contract["expiresAt"]):
        raise PermissionError("invalid grant lifetime")
    current = path.lstat()
    if (stat.S_IMODE(current.st_mode) != 0o600
            or stamp != [current.st_dev, current.st_ino, current.st_ctime_ns, current.st_size]):
        raise PermissionError("unchanged owner policy required")
    decision, row = intent_entry.submit(db, grant.channel, contract, subject=grant.subject,
        project=grant.project, generation=grant.generation, mode=policy["mode"], grant=grant)
    if not row:
        if policy["mode"] == "execute":
            raise PermissionError("execution denied")
        return {"state": decision["stop_reason"]}
    return {"state": "registered", "goalId": row["id"]}


def main():
    try:
        flag, path = sys.argv[1:]
        if flag != "--policy":
            raise ValueError("expected --policy")
        result = register(path)
    except Exception:
        # Never include paths, contract contents or grant details in CLI output.
        print('{"state":"unconfirmed"}')
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

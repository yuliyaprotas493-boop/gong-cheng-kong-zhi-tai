"""Target-side limits for a local, single-use, text-only advisory handoff."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import stat
from urllib.parse import urlsplit

import ag_ui
from channel_tasks import ChannelTasks
from channels.goal_contract import digest
import dispatch_fence
import model_resources as mr
import resource_config
import spend_account as account


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("ambiguous handoff data")
    return value


def _invalid_number(value):
    raise ValueError("nonfinite value in handoff data")


def private(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or info.st_mode & 0o077 or info.st_size > 1024 * 1024):
            raise PermissionError("private handoff file required")
        return json.load(handle, object_pairs_hook=_unique, parse_constant=_invalid_number)


def directory(endpoint):
    root = Path(endpoint.environment)
    ledger = Path(endpoint.ledger)
    if (str(root.resolve(strict=True)) != endpoint.environment or ledger.parent != root
            or not ledger.is_file() or ledger.is_symlink() or ledger.stat().st_nlink != 1):
        raise PermissionError("invalid local endpoint")
    return root


def scope(grant):
    # A change of owner, model, snapshot or generation must not mint a retry.
    key = digest([grant.source.ledger, grant.goal_id, grant.step])
    invocation = "handoff-" + key
    return invocation, account.scope(grant.target.ledger, {"requestId": invocation})


def describe(grant, channel, seat):
    source, target = grant.source, grant.target
    origin, root = directory(source), directory(target)
    if root.is_relative_to(origin) or origin.is_relative_to(root):
        raise PermissionError("separate target environment required")
    if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise PermissionError("private target environment required")
    task = ChannelTasks(source.ledger).get_task(grant.goal_id)["goalContract"]
    step = next(item for item in task["contract"]["steps"] if item["key"] == grant.step)
    source_registry, _, _, source_generation = dispatch_fence.snapshot(origin, mr, resource_config)
    if source.model not in {b["model"] for b in source_registry["seats"][step["seat"]]["bindings"]}:
        raise PermissionError("source model changed")
    membership = ChannelTasks(target.ledger).get_channel(channel)
    if seat not in membership["members"]:
        raise PermissionError("target membership required")
    registry, index, _, generation = dispatch_fence.snapshot(root, mr, resource_config)
    bindings = registry["seats"][seat]["bindings"]
    if len(bindings) != 1 or resource_config.binding_problem(bindings[0], index):
        raise PermissionError("one fixed advisory route required")
    binding = bindings[0]
    selected = index[binding["sourceId"]]
    if selected["adapter"] != "ag-ui" or selected["funding"] != "free" or binding["model"] != target.model:
        raise PermissionError("free AG-UI text route required")
    route = ag_ui.host_route(selected, target.model, "default")
    endpoint = urlsplit(route["url"])
    if (endpoint.scheme != "http" or endpoint.hostname not in ("127.0.0.1", "::1")
            or route.get("reportsModel") is not True):
        raise PermissionError("local model attestation required")
    invocation, key = scope(grant)
    for name in ("resource-receipts", "resource-pools", "bot-workspaces"):
        if (root / name).is_symlink():
            raise PermissionError("invalid target storage")
    usage = account.goal_usage(root, target.ledger, dict(requestId=invocation))
    price, error = account.routing_snapshot(root, key)
    if error or not price or not usage or "capMicros" not in usage:
        raise PermissionError("independent target request budget required")
    with account._connection(root) as db:
        if db.execute("SELECT calls FROM requests WHERE scope=?", (key,)).fetchone()[0] != 1:
            raise PermissionError("single-call target budget required")
    cap = int(usage["capMicros"])
    reserve = price.quote(binding, selected)
    if not reserve or reserve > cap:
        raise PermissionError("target reservation exceeds permit")
    permit = dict(version=1, purpose="text_advice", grant=digest(asdict(grant)), target=asdict(target),
                  channel=channel, membership=digest(membership), seat=seat, step=grant.step,
                  sourceGeneration=source_generation, generation=generation, sourceId=selected["id"],
                  route=digest(route), expires=grant.expires,
                  scope=key, unit=usage["unit"], capMicros=cap, reserveMicros=reserve,
                  account=digest(account._identity(root)), revision=price.revision)
    return permit, selected, binding


def client(permit, source, cwd):
    # No local agent subprocess, filesystem interface, prior conversation or
    # host tools. AG-UI creates fresh run/thread IDs and rejects tool events.
    if os.listdir(cwd):
        raise PermissionError("empty workspace required")
    os.chmod(cwd, 0o500)
    route = ag_ui.host_route(source, permit["target"]["model"], "default")
    if digest(route) != permit["route"]:
        raise PermissionError("route changed")
    agent = ag_ui.Client(source)
    url = urlsplit(route["url"])
    if (agent.conn.host != url.hostname or agent.conn.port != (url.port or 80)
            or agent.path != (url.path or "/") or not agent.reports_model
            or agent.headers.get("Authorization") != ("Bearer " + route["token"] if "token" in route else None)):
        raise PermissionError("target changed")
    return agent


def funded(root, permit, record):
    """Rollback may preserve the target identity and policy while losing a charge."""
    import accepted_cost
    with account._connection(root) as db:
        balance = account._balance(db)
        if (not account.reconciled(db, balance) or digest(balance["identity"]) != permit["account"]
                or balance["unit"] != permit["unit"]
                or balance["revision"] != permit["revision"]):
            return False
        rows = db.execute("SELECT * FROM charges WHERE scope=? LIMIT 2", (permit["scope"],)).fetchall()
        if len(rows) != 1:
            return False
        charge = dict(rows[0])
        return (charge["invocation"] == record["invocation"] and charge["published"] == 1
                and charge["reserved"] == permit["reserveMicros"] and charge["revision"] == permit["revision"]
                and accepted_cost._settlement_valid(charge)
                and accepted_cost._funding(record, charge, permit["unit"]) == "free"
                and (balance["held"] >= charge["reserved"] if charge["actual"] is None
                     else balance["spent"] >= charge["actual"]))


def unsent(root, permit, record, invocation, action):
    """Only an original preflight with no hold is eligible for another attempt.

    The checkpoint pins the exact receipt. run_bound revalidates the original
    prompt fingerprint and the no-send evidence under the receipt lock.
    """
    from receipt_recovery import retry_safe
    if ("budget" in record or record.get("action") != action
            or not retry_safe(record, invocation, permit["seat"])):
        return False
    with account._connection(root) as db:
        row = account._balance(db)
        return (account.reconciled(db, row) and digest(row["identity"]) == permit["account"]
                and row["unit"] == permit["unit"] and row["revision"] == permit["revision"]
                and not db.execute("SELECT 1 FROM charges WHERE invocation=? OR scope=?",
                                   (invocation, permit["scope"])).fetchone())

"""One enrolled goal per restricted SSH key. No listener or shell evaluation."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND / "channels"), str(BACKEND / "orca")]
import goal_runner as runner
import goal_wakeup as wake
from goal_queue import authority_row
from channel_tasks import ChannelTasks


def token(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def event_cursor(value, *, default=None):
    if value == "":
        return default
    if len(value) > 20 or not value.isascii() or not value.isdigit():
        raise ValueError("invalid event cursor")
    return int(value)


def delivery_rows(policy, goal, root, children, store):
    if not policy or policy["planDigest"] != goal["digest"]:
        return []
    import goal_engineering as ge
    by_id = {task["id"]: task for task in children}
    rows = []
    for spec in ge.delivery_specs(policy):
        task = by_id.get(spec["taskId"])
        if task is None:
            raise ValueError("engineering task is not part of this goal")
        proof = task.get("engineeringDelivery")
        valid = ge._record_matches(policy, spec, task, root["id"]) and runner.step_state(store, task) == "accepted"
        state = ("delivery_recorded" if valid else "requires_recheck" if proof is not None
                 else "awaiting_review" if runner.step_state(store, task) != "accepted" else "pending")
        rows.append({"step": task["goalStep"]["key"], "taskId": task["id"],
                     "deliveryId": proof["deliveryId"] if valid else None, "state": state,
                     "patchSha256": proof.get("patchSha256") if valid else None,
                     "baseCommit": proof.get("baseCommit") if valid else policy["baseCommit"]})
    return rows


def _access(path, goal_id, digest, *, readonly, observe_only=False):
    if not Path(path).is_absolute():
        raise ValueError
    config = wake.read_config(path)
    row = next(r for r in config["goals"] if r["id"] == goal_id)
    if row["authorizationDigest"] != digest or not Path(config["db"]).is_file():
        raise ValueError
    store = ChannelTasks.goal_view(config["db"], goal_id) if readonly else ChannelTasks(config["db"])
    loaded = runner.load_goal(store, goal_id)
    if wake.authorization_digest(config["db"], loaded[0]) != digest:
        raise ValueError
    from channels import goal_origin
    if not goal_origin.recognized(config["db"], loaded[1], channel=loaded[0]["channel_id"]):
        raise ValueError("goal origin requires review")
    if "intentMaterials" in loaded[1]:
        from intent_materials import require_current
        require_current(config["db"], loaded[1])
    if "delegationBinding" in loaded[1] or "delegation" in row:
        from delegated_goal import live
        if (loaded[1].get("delegationBinding", {}).get("config") != str(Path(path).resolve())
                or not live(config, row, loaded[0], readonly=observe_only)):
            raise ValueError("delegation changed")
    return config, row, store, loaded


def _inbox(store, loaded, digest):
    root, goal, children = loaded
    ids = {root["id"], *(t["id"] for t in children)}
    items = [item for item in store.attention_queue() if item["task_id"] in ids
             and item["type"] in ("approval", "question")]
    proof = token([digest, root["revision"], goal["digest"], items,
                   [(t["id"], t["revision"]) for t in children]])
    return {"token": proof, "items": items}


def _proof(config, row, root):
    from delegated_goal import evidence
    proof = evidence(config, row, root)
    accepted = root["state"] == "completed" and bool(root["goalContract"].get("acceptanceEvidence"))
    history = root["goalContract"].get("acceptanceSnapshot") if accepted else None
    if history is not None and (not isinstance(history, str) or len(history) != 64
                                or any(c not in "0123456789abcdef" for c in history)):
        raise ValueError("invalid acceptance snapshot")
    snapshot = proof.get("snapshot")
    verified = bool(snapshot and (snapshot == history if accepted else proof["ready"]))
    return dict(verified=verified, canAccept=verified and not accepted,
                acceptanceSnapshot=history, evidenceSnapshot=snapshot, checks=proof.get("checks", []))


def _read_proof(config, row, store, loaded):
    root, goal, children = loaded
    if "delegation" in row:
        return _proof(config, row, root)
    if root["state"] == "completed" and goal.get("acceptanceEvidence"):
        # Ordinary sign-offs have no delegated snapshot. Recheck every active
        # step against the ledger, never just the still-readable subset.
        from step_proof import current
        return dict(verified=bool(children) and current(store, config["dataDir"], children),
                    canAccept=False)
    return None


def _status(config, row, store, loaded, owner):
    root, goal, children = loaded
    goal_id = root["id"]
    report = runner.snapshot_status(store, goal_id, (root, goal, children), data_dir=config["dataDir"], check_proof=False)
    if "delegation" not in row and report["phase"] == "waiting_user_acceptance":
        from step_proof import current
        if not current(store, config["dataDir"], children):
            report["phase"] = "blocked"
    departments = {}
    for step in report["steps"]:
        label = runner.mr.org.SEATS[step["seat"]][0]
        departments.setdefault(label, []).append(step["state"])
    status = {"phase": report["phase"], "revision": root["revision"],
            "departments": departments, "dispatchCount": report["dispatchCount"],
            "remoteStopVerified": False}
    proof = None
    if report["phase"] in ("waiting_user_acceptance", "user_accepted"):
        proof = _read_proof(config, row, store, loaded)
    if proof is not None:
        if report["phase"] == "waiting_user_acceptance" and not proof["canAccept"]:
            report["phase"] = status["phase"] = "blocked"
        if owner:
            status.update({k: proof[k] for k in ("verified", "canAccept", "acceptanceSnapshot") if k in proof})
    if owner:
        import spend_account
        usage = spend_account.goal_usage(config["dataDir"], config["db"], goal["contract"])
        if usage is not None:
            status["budget"] = usage
    return status, report, proof


def confirm_read(path, config, row, store, loaded, proof=None, *, phase=None):
    """Close the interval spent fetching a private result before its release."""
    root, goal, _ = loaded
    if proof is not None and _read_proof(config, row, store, loaded) != proof:
        raise ValueError("delivery evidence changed during read")
    if "delegation" not in row and phase == "waiting_user_acceptance":
        from step_proof import current
        if not current(store, config["dataDir"], loaded[2]):
            raise ValueError("delivery evidence changed during read")
    if "intentMaterials" in goal or "delegationBinding" in goal or proof is not None:
        current, _, latest, fresh = _access(path, root["id"], row["authorizationDigest"], readonly=True)
        if runner.gc.plan_snapshot(latest, fresh[0]) != runner.gc.plan_snapshot(store, root):
            raise ValueError("plan changed during read")
    else:
        current = wake.read_config(path)
    if not wake.enrollment_matches(current, config, row):
        raise ValueError("enrollment changed")


def require_delivery(path, config, row, delivery_id):
    """Reopen the ledger and verify the same proof as results, including partial goals."""
    current, enrolled, store, loaded = _access(path, row["id"], row["authorizationDigest"], readonly=True)
    if not wake.enrollment_matches(current, config, row):
        raise ValueError("enrollment changed")
    root, goal, children = loaded
    rows = delivery_rows(enrolled.get("engineering"), goal, root, children, store)
    if not delivery_id or not any(item["deliveryId"] == delivery_id for item in rows):
        raise ValueError("current delivery required")
    proof = _read_proof(current, enrolled, store, loaded)
    if proof is None:
        from step_proof import current as verified
        accepted = [task for task in children if runner.step_state(store, task) == "accepted"]
        valid = verified(store, current["dataDir"], accepted)
    else:
        valid = proof["verified"]
    if not valid:
        raise ValueError("independent evidence required")
    confirm_read(path, current, enrolled, store, loaded, proof)


def owner_sync(path, goal_id, digest, cursor=None):
    """Local owner projection. Only the first value is a wire response."""
    config, row, store, loaded = _access(path, goal_id, digest, readonly=True)
    events = store.mobile_events_since(goal_id, cursor)
    inbox = _inbox(store, loaded, digest)
    status, report, proof = _status(config, row, store, loaded, True)
    confirm_read(path, config, row, store, loaded, proof, phase=status["phase"])
    sync = {"status": status, "inbox": inbox, "planRevision": report["planRevision"],
            "expiresAt": report["expiresAt"], "maxDispatches": report["maxDispatches"],
            "events": events}
    return sync, store, loaded, report, proof


def execute(path, goal_id, digest, command, *, owner=False):
    action, _, args = command.partition(" ")
    if owner and action == "sync":
        return owner_sync(path, goal_id, digest, event_cursor(args))[0]
    readonly = command == "status" or (owner and (action == "events" or command == "inbox"))
    config, row, store, loaded = _access(path, goal_id, digest, readonly=readonly)
    root, goal, children = loaded
    if owner and command != "status":
        if (command == "terminal" or command.startswith(("terminal-send ",
                                                            "terminal-context "))):
            import terminal_session
            return terminal_session.request(config, digest, command)
        if action == "events":
            events = store.mobile_events_since(goal_id, event_cursor(args, default=0))
            confirm_read(path, config, row, store, loaded)
            return events
        inbox_view = _inbox(store, loaded, digest)
        if command == "inbox":
            confirm_read(path, config, row, store, loaded)
            return inbox_view
        snapshot, inbox = inbox_view["token"], inbox_view["items"]
        engineering = row.get("engineering")
        deliveries = delivery_rows(engineering, goal, root, children, store)
        if command == "files" or command.startswith(("file ", "remember ")):
            import seat_files
            proof = _read_proof(config, row, store, loaded)
            if proof is not None and not proof["verified"]:
                raise ValueError("independent evidence required")

            def guard():
                if proof is None:
                    from step_proof import require
                    require(store, config["dataDir"], accepted.values())
                confirm_read(path, config, row, store, loaded, proof)
            accepted = {t["goalStep"]["key"]: t for t in children if runner.step_state(store, t) == "accepted"}
            if command.startswith("remember "):
                _, key, expected = command.split(" ")
                return seat_files.remember(config, root, accepted[key], expected, store=store, guard=guard)
            result = seat_files.download(row.get("attachments", {}), accepted, command,
                                         seat_files.artifact_root(config["dataDir"]))
            guard()
            return result
        if action == "diff":
            import engineering_artifact as ea
            import engineering_patch as ep
            delivered = [item for item in deliveries if item["state"] == "delivery_recorded"]
            requested = args.strip()
            if not requested and len(deliveries) == 1:
                requested = deliveries[0]["deliveryId"] or ""
            selected = next((item for item in delivered if item["deliveryId"] == requested), None)
            if selected is None:
                raise ValueError
            spec = next(spec for spec in __import__("goal_engineering").delivery_specs(engineering)
                        if spec["taskId"] == selected["taskId"])
            patch = ep.read_regular(Path(spec["destination"]) / "patch/candidate.patch", 4 * ea.MAX_TOTAL)
            if ea.sha(patch) != selected["patchSha256"]:
                raise ValueError
            require_delivery(path, config, row, selected["deliveryId"])
            return {"deliveryId": selected["deliveryId"], "base": selected["baseCommit"],
                    "patchSha256": selected["patchSha256"], "diff": patch.decode()}
        if command == "results":
            results = []
            proof = _read_proof(config, row, store, loaded)
            initial_proof = proof
            accepted = [t for t in children if runner.step_state(store, t) == "accepted"]
            if proof is None:
                from step_proof import current
                if not current(store, config["dataDir"], accepted):
                    proof = dict(verified=False, canAccept=False)
            for task in accepted:
                if proof is None or proof["verified"]:
                    results.append({"step": task["goalStep"]["key"],
                                    "sha256": task["textExecution"]["outputDigest"],
                                    "output": runner.tt.read_output(Path(config["dataDir"]), task, store)})
            view = {"results": results}
            if engineering and (proof is None or proof["verified"]):
                view["deliveries"] = deliveries
                if len(deliveries) == 1:
                    view["deliveryId"] = deliveries[0]["deliveryId"]
            if proof is not None:
                view.update(proof)
                snapshot = [snapshot, authority_row(row)]
            if "delegation" not in row and proof is None:
                from step_proof import require
                require(store, config["dataDir"], accepted)
            confirm_read(path, config, row, store, loaded, initial_proof)
            return {"token": token([snapshot, view]), **view}
        if action in ("answer", "approve", "reject", "accept"):
            proof, _, payload = args.partition(" ")
            if (len(payload) > 2048 or not payload.strip()
                    or not wake.enrollment_matches(wake.read_config(path), config, row)):
                raise ValueError
            if action == "accept":
                results = execute(path, goal_id, digest, "results", owner=True)
                if results.get("canAccept", "delegation" not in row) is not True:
                    raise ValueError("independent evidence required")
                if time.time() >= goal["contract"]["expiresAt"] or proof != results["token"] or len(results["results"]) != len(children):
                    raise ValueError
                if engineering:
                    required = delivery_rows(engineering, goal, root, children, store)
                    actual = results.get("deliveries", [])
                    if (len(actual) != len(required) or not required
                            or any(item.get("state") != "delivery_recorded" or not item.get("deliveryId")
                                   for item in actual)
                            or len({item["deliveryId"] for item in actual}) != len(required)):
                        raise ValueError("engineering deliveries pending")
                store.accept_goal(goal_id, expected_revision=root["revision"], evidence=payload, data_dir=config["dataDir"],
                                  delegation_snapshot=results.get("evidenceSnapshot"))
            else:
                if proof != snapshot or time.time() >= goal["contract"]["expiresAt"]:
                    raise ValueError
                item_id, _, answer = payload.partition(" ")
                item = next(i for i in inbox if i["id"] == item_id)
                if action == "answer" and item["type"] == "question" and answer.strip():
                    store.answer_question(item_id, answer)
                elif not answer and item["type"] == "approval":
                    store.decide_approval(item_id, action == "approve", item["items"])
                else:
                    raise ValueError
            return {"recorded": action}
    if command != "status":
        action, revision = command.split(" ")
        if action == "cancel" and not owner:
            raise ValueError
        if revision != str(root["revision"]) or wake.read_config(path) != config:
            raise ValueError
        if action == "pause" and root["state"] in ("queued", "waiting"):
            store.pause(goal_id, expected_revision=root["revision"])
        elif action == "resume" and root["state"] == "paused":
            # Ledger resume traverses the branch. Never revive a blocked child.
            blocker = runner.goal_response.resume_blocker(
                root, store.branch_of(goal_id)[1:], goal["contract"]["expiresAt"], time.time(),
                _inbox(store, loaded, digest)["items"])
            if blocker:
                raise ValueError(blocker)
            store.resume(goal_id, expected_revision=root["revision"])
        elif action == "cancel":
            store.cancel(goal_id, expected_revision=root["revision"])
        else:
            raise ValueError
        root, goal, children = runner.load_goal(store, goal_id)
    loaded = root, goal, children
    status, _, proof = _status(config, row, store, loaded, owner)
    confirm_read(path, config, row, store, loaded, proof, phase=status["phase"])
    return status


if __name__ == "__main__":
    try:
        if len(sys.argv) not in (4, 5) or (len(sys.argv) == 5 and sys.argv[4] != "--owner"):
            raise ValueError
        command = os.environ["SSH_ORIGINAL_COMMAND"]
        parts = command.split()
        watch = parts[0] if parts else ""
        if watch in ("watch", "watch-inbox", "watch-sync", "watch-terminal"):
            if ((watch == "watch-sync" and len(parts) > 2)
                    or (watch != "watch-sync" and len(parts) != 1)
                    or (watch != "watch" and len(sys.argv) != 5)):
                raise ValueError
            cursor = event_cursor(parts[1]) if watch == "watch-sync" and len(parts) == 2 else None
            previous = None
            for _ in range(60):
                action = {"watch": "status", "watch-inbox": "inbox",
                          "watch-sync": "sync" if cursor is None else f"sync {cursor}",
                          "watch-terminal": "terminal"}[watch]
                result = execute(*sys.argv[1:4], action, owner=len(sys.argv) == 5)
                if result != previous:
                    print(json.dumps(result, ensure_ascii=False), flush=True)
                    previous = result
                if watch == "watch-sync" and isinstance(result.get("events"), dict):
                    cursor = result["events"]["cursor"]
                time.sleep(5)
            sys.exit(0)
        result = execute(*sys.argv[1:4], command, owner=len(sys.argv) == 5)
    except Exception:
        print('{"error":"unconfirmed_refresh_status"}')
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False))

"""Local ACP peer used only by benchmark_muse_lanes. No network or tools."""
import fcntl
import json
import os
import resource
import signal
import sys
import time


def serve(root, model, amount):
    if not 0 <= amount <= 384:
        raise ValueError("invalid local peer payload")
    limit = max(64, amount + 48) << 20
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    signal.alarm(75)
    begin = time.monotonic_ns()
    payload = bytearray(amount << 20)
    for offset in range(0, len(payload), 4096):
        payload[offset] = 1
    ready = time.monotonic_ns()
    session = f"lane-{os.getpid()}"
    options = [
        dict(id="model", category="model", type="select", currentValue="default",
             options=[dict(value=x) for x in ("default", model)]),
        dict(id="effort", category="thought_level", type="select", currentValue="low",
             options=[dict(value=x) for x in ("low", "mid", "high")]),
    ]
    sent = False
    for line in sys.stdin:
        request = json.loads(line)
        op, params = request["method"], request["params"]
        if op == "initialize":
            result = {"protocolVersion": 1}
        elif op == "session/new":
            result = {"sessionId": session, "configOptions": options}
        elif op == "session/set_config_option":
            field = next(o for o in options if o["id"] == params["configId"])
            field["currentValue"] = params["value"]
            result = {"configOptions": options}
        elif op == "session/prompt":
            if sent or params["sessionId"] != session or options[0]["currentValue"] != model:
                raise RuntimeError("unexpected prompt")
            instruction = json.loads(params["prompt"][0]["text"])["instruction"]
            sent = True
            with open(root + "/gate", "rb") as gate:
                # One atomic arrival record per process, after receiving the prompt.
                with open(root + "/arrivals", "wb", buffering=0) as fifo:
                    fifo.write(f"{os.getpid()} {begin} {ready} {time.monotonic_ns()}\n".encode())
                fcntl.flock(gate, fcntl.LOCK_SH)
            update = dict(sessionUpdate="agent_message_chunk", content=dict(type="text", text=f"{session}:{instruction}"))
            print(json.dumps(dict(jsonrpc="2.0", method="session/update",
                                  params=dict(sessionId=session, update=update))), flush=True)
            result = {"stopReason": "end_turn"}
        elif op == "session/cancel":
            raise RuntimeError("unexpected cancellation")
        else:
            raise RuntimeError("unknown method")
        print(json.dumps(dict(jsonrpc="2.0", id=request["id"], result=result)), flush=True)


if __name__ == "__main__":
    serve(sys.argv[1], sys.argv[2], int(sys.argv[3]))

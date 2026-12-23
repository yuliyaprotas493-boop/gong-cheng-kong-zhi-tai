"""Loopback-only fixture for benchmark_muse_short.py. No provider configuration."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys

MODEL = "offline-arithmetic"
PATH = "/fixture/short"


def connect():
    # The benchmark binds an ephemeral IPv4 socket before starting its workers.
    return HTTPConnection("127.0.0.1", int(os.environ["MUSE_SHORT_FIXTURE_PORT"]), timeout=10)


def request(client, idx, prompt):
    body = json.dumps([idx, MODEL, prompt]).encode()
    client.request("POST", PATH, body)
    response = client.getresponse()
    return response.status, json.loads(response.read())


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1:3] != ["chat", MODEL]:
        raise SystemExit("Only the offline arithmetic fixture is supported")
    conn = connect()
    try:
        print(request(conn, int(Path.cwd().name), sys.argv[3]))
    finally:
        conn.close()

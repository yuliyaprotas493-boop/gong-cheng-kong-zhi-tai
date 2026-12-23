"""Offline fan-out microbenchmark, including serialization but excluding network."""
import json
from pathlib import Path
import resource
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/orca"))
from sse_server import ChannelStore, EventBus, format_sse


def run():
    bus = EventBus()
    store = ChannelStore(bus, {})
    start = time.perf_counter()
    delivered = 0
    for i in range(700):
        event = store.set_state("sessions", {"text": str(i) + "x"*131072})
        for _ in range(4):
            if hasattr(bus, "frames"):
                batch, gap = bus.frames(i)
                if gap or len(batch) != 1 or batch[0].seq != i+1:
                    raise RuntimeError("missed update")
                wire = batch[0].wire
            else:
                wire = format_sse(event)
            delivered += len(wire)
    return dict(events=700, subscribers=4, deliveryBytes=delivered,
                ms=round(1000*(time.perf_counter()-start), 2),
                peakKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                cachedBytes=getattr(bus, "retained_bytes", None))


if __name__ == "__main__":
    print(json.dumps(run()))

"""Constrain a local offline benchmark's user processes. No system changes."""
import os
from pathlib import Path
import resource
import threading


class Envelope:
    """All executable children are leaves. Every Popen must have one ticket.

    Each process inherits the same irreversible RLIMIT_AS ceiling for this
    disposable run. Peers may lower it further. Count concurrent starts before
    spawning so two threads cannot take the same final slot. These limits do
    not govern kernel memory, page cache, other programs or an external model.
    """
    usable_mib = 6144

    def __init__(self, lanes, amount, worker):
        from elastic_host import available_mib

        self.processes = lanes + 4  # host, ACP peers, concurrent Rust leaves
        self.local = threading.local()
        self.pending = self.max_seen = self.starts = 0
        self.headroom = available_mib()
        old = resource.getrlimit(resource.RLIMIT_AS)
        limits = [self.usable_mib // self.processes, 512]
        limits.extend(x >> 20 for x in old if x != resource.RLIM_INFINITY)
        self.cap = min(limits)
        if self.cap < 64 or amount + 48 > self.cap or amount + 16 > worker:
            raise ValueError("payload needs 48 MiB process headroom and 16 MiB worker headroom")
        if self.headroom < lanes * (amount + 48) + 1536:
            raise ValueError("insufficient physical headroom for this offline payload")
        resource.setrlimit(resource.RLIMIT_AS, (self.cap << 20, self.cap << 20))

    def reserve(self, monitor):
        with monitor.monitor_lock:
            monitor.children = [p for p in monitor.children if p.poll() is None]
            total = 1 + len(monitor.children) + self.pending + 1
            if total > self.processes:
                raise RuntimeError("offline child-process budget exceeded")
            self.pending += 1
            self.max_seen = max(self.max_seen, total)
            self.local.active = True

    def release(self, monitor, proc):
        with monitor.monitor_lock:
            if proc is not None:
                monitor.children.append(proc)
                self.starts += 1
            self.pending -= 1
            self.local.active = False

    def require_ticket(self):
        if not getattr(self.local, "active", False):
            raise RuntimeError("untracked offline process")

    def report(self, peers, amount):
        # All prompt arrivals have been received and the release gate is
        # closed. Check the actual kernel limits, not just requested values.
        pids = [os.getpid(), *(peer.p.pid for peer in peers)]
        seen, total, anonymous, host = [], 0, 0, 0
        for pid in pids:
            soft, hard = resource.prlimit(pid, resource.RLIMIT_AS)
            if not 0 < soft <= hard <= self.cap << 20:
                raise RuntimeError("unexpected address-space limit")
            seen.append(hard >> 20)
            fields = dict(s.split(":", 1) for s in Path(f"/proc/{pid}/status").read_text().splitlines())
            virtual = int(fields["VmSize"].split()[0])
            total += virtual
            if pid == os.getpid():
                host = virtual
            else:
                resident = int(fields["RssAnon"].split()[0])
                if resident < amount * 1024:
                    raise RuntimeError("local ACP peer payload is not resident")
                anonymous += resident
        return dict(processCap=self.processes, perProcessMiB=self.cap,
                    processTreeAddressCeilingMiB=self.cap * self.processes,
                    headroomBeforeMiB=self.headroom, checkedHostAndPeers=len(seen),
                    hostVirtualKiB=host, peerAnonymousRssKiB=anonymous,
                    barrierHostAndPeersVirtualKiB=total, peerHardLimitMiB=max(seen[1:]))

    def finish(self, monitor):
        if self.pending or self.starts != sum(monitor.spawns.values()) or monitor.children:
            raise RuntimeError("process accounting did not close")
        return dict(registeredStarts=self.starts, maxConcurrentIncludingStarts=self.max_seen)

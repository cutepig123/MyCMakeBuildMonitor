import os
import threading


class LinuxSysMonitor:
    """Poll /proc for new processes; attach to any that match the cmake fingerprint."""

    def __init__(self, registry, match_re, interval=0.4):
        self.registry = registry
        self.match_re = match_re
        self.interval = interval
        self._seen = set()
        self._stop = threading.Event()

    def start(self):
        t = threading.Thread(target=self._run, daemon=True)
        t.start()
        return t

    def stop(self):
        self._stop.set()

    def _snapshot(self):
        pids = set()
        try:
            for d in os.listdir("/proc"):
                if d.isdigit():
                    pids.add(int(d))
        except OSError:
            return pids
        return pids

    def _comm(self, pid):
        try:
            with open(f"/proc/{pid}/comm", "r") as f:
                return f.read().strip()
        except OSError:
            return None

    def _run(self):
        self._seen = self._snapshot()
        while not self._stop.wait(self.interval):
            try:
                current = self._snapshot()
                for pid in current - self._seen:
                    name = self._comm(pid)
                    if name and self.match_re.match(name):
                        self.registry.ensure_attached(pid, "sysmon")
                self._seen = current
            except Exception as e:
                print(f"[warn] linux sysmon error: {e}")

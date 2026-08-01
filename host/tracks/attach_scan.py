import threading
import time


class AttachScanner:
    """Track A: periodically enumerate processes and attach to matching cmake instances."""

    def __init__(self, device, registry, match_re, interval=0.3):
        self.device = device
        self.registry = registry
        self.match_re = match_re
        self.interval = interval
        self._stop = threading.Event()

    def start(self):
        t = threading.Thread(target=self._run, daemon=True)
        t.start()
        return t

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.wait(self.interval):
            try:
                for p in self.device.enumerate_processes():
                    if self.match_re.match(p.name or ""):
                        self.registry.ensure_attached(p.pid, "scan")
            except Exception as e:
                print(f"[warn] attach scan error: {e}")

import threading
import time


class Throttle:
    def __init__(self, rate=200):
        self.rate = max(rate, 1)
        self.tokens = float(rate)
        self.last = time.monotonic()
        self.suppressed = 0
        self.last_summary = time.monotonic()
        self._lock = threading.Lock()

    def allow(self):
        now = time.monotonic()
        with self._lock:
            elapsed = now - self.last
            self.tokens = min(self.rate, self.tokens + elapsed * self.rate)
            self.last = now
            if self.tokens >= 1:
                self.tokens -= 1
                return True
            self.suppressed += 1
            return False

    def pop_summary(self):
        now = time.monotonic()
        with self._lock:
            if self.suppressed and now - self.last_summary >= 1.0:
                n = self.suppressed
                self.suppressed = 0
                self.last_summary = now
                return n
        return 0

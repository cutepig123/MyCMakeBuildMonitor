import sys

from .sys_linux import LinuxSysMonitor
from .sys_win import WindowsSysMonitor


class SysMonitor:
    """Track B: system-wide process-creation monitor, independent of Frida."""

    def __init__(self, registry, match_re, interval=0.4):
        if sys.platform.startswith("win"):
            self._backend = WindowsSysMonitor(registry, match_re, interval)
        else:
            self._backend = LinuxSysMonitor(registry, match_re, interval)

    def start(self):
        return self._backend.start()

    def stop(self):
        self._backend.stop()

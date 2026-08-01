import ctypes
import os
import threading
from ctypes import wintypes

_psapi = ctypes.WinDLL("psapi")
_kernel32 = ctypes.WinDLL("kernel32")


def _enum_pids():
    count = 1024
    while True:
        buf = (wintypes.DWORD * count)()
        needed = wintypes.DWORD()
        if not _psapi.EnumProcesses(buf, ctypes.sizeof(buf), ctypes.byref(needed)):
            return []
        num = needed.value // 4
        if num < count:
            return [int(x) for x in buf[:num] if x]
        count *= 2


def _name(pid):
    h = _kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(32768)
        if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
    finally:
        _kernel32.CloseHandle(h)
    return None


class WindowsSysMonitor:
    """Poll EnumProcesses for new processes; attach to any matching the cmake fingerprint."""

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

    def _run(self):
        self._seen = set(_enum_pids())
        while not self._stop.wait(self.interval):
            try:
                current = set(_enum_pids())
                for pid in current - self._seen:
                    name = _name(pid)
                    if name and self.match_re.match(name):
                        self.registry.ensure_attached(pid, "sysmon")
                self._seen = current
            except Exception as e:
                print(f"[warn] windows sysmon error: {e}")

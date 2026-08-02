import ctypes
import os
import threading

from .cmdparse import is_work_process, parse_argv, target_text
from .formatter import _decode, _sanitize


def _log_text(s, limit):
    if not s:
        return ""
    s = s.replace('"', "`").replace("\n", " ").replace("\r", " ")
    if len(s) <= limit:
        return s
    return s[-limit:]  # keep the tail: the obj/exe name is at the end


def _pid_alive(pid):
    if pid <= 0:
        return False
    if os.name == "nt":
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        ctypes.windll.kernel32.CloseHandle(h)
        return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class FBuildMapper:
    def __init__(self, log, jobs="auto", msg_limit=1024):
        self.log = log
        self.jobs = jobs
        self.msg_limit = msg_limit
        self.procs = {}
        self.argv_map = {}
        self.output = {}
        self.active_names = set()
        self.done = 0
        self.running = 0
        self._lock = threading.Lock()

    def _unique_name(self, display):
        # The monitor pairs FINISH_JOB with the first active START_JOB that has the
        # same event name. Two concurrent jobs with an identical label would therefore
        # complete the wrong bar, so keep every concurrently-active name unique.
        base = _log_text(display, 120)
        if base not in self.active_names:
            self.active_names.add(base)
            return base
        n = 2
        while True:
            candidate = _log_text("%s (#%d)" % (base[:118], n), 120)
            if candidate not in self.active_names:
                self.active_names.add(candidate)
                return candidate
            n += 1

    def _qualifies(self, name, argv):
        if self.jobs == "all":
            return bool(argv)
        return is_work_process(name, argv)

    def _display(self, name, argv):
        if argv:
            info = parse_argv(name or "", argv)
            # FASTBuild Monitor treats the event name as a FILE NAME (bar label via
            # Path.GetFileName, double-click to open, output anchoring). It must be a
            # single path — not "src -> obj" — matching real FastBuild node names
            # (the output file). Fall back to target_text only when there is no output.
            out = info.get("output")
            if out:
                return _log_text(out, 120)
            text = target_text(info, max_len=120)
            if text and text != "?":
                return _log_text(text, 120)
        return _log_text(name or "?", 120)

    def _start(self, pid, name, argv):
        if not self._qualifies(name, argv):
            return
        display = self._unique_name(self._display(name, argv))
        self.procs[pid]["display"] = display
        self.procs[pid]["started"] = True
        self.running += 1
        self.log.start_job(display)

    def set_argv(self, pid, argv):
        # Called from the parent's proc_create event. The job starts here, without
        # waiting for an attach to the child (short-lived compilers often exit
        # before the attach completes).
        with self._lock:
            self.argv_map[pid] = argv
            p = self.procs.get(pid)
            if p is None:
                p = self.procs[pid] = {"name": None, "display": None, "started": False, "finished": False}
            if not p.get("started") and not p.get("finished"):
                self._start(pid, p.get("name") or "", argv)

    def on_attach(self, pid, name):
        with self._lock:
            p = self.procs.get(pid)
            if p is None:
                p = self.procs[pid] = {"name": name or "?", "display": None, "started": False, "finished": False}
            elif p.get("name") is None and name:
                p["name"] = name
            if not p.get("started") and not p.get("finished"):
                argv = self.argv_map.get(pid)
                if argv:
                    self._start(pid, name or "", argv)

    def _finish(self, pid, p):
        if not p.get("started") or p.get("finished"):
            return
        p["finished"] = True
        self.running -= 1
        self.done += 1
        self.active_names.discard(p["display"])
        out = self.output.pop(pid, "")
        self.log.finish_job(p["display"], output=_log_text(out, self.msg_limit))

    def on_detach(self, pid):
        with self._lock:
            p = self.procs.get(pid)
            if p is None:
                return
            self._finish(pid, p)

    def handle_event(self, ev):
        t = ev.get("t")
        if t == "proc_create":
            child = ev.get("child_pid")
            if child:
                self.set_argv(child, ev.get("argv") or [])
        elif t == "print":
            pid = ev.get("pid")
            if not pid:
                return
            data = ev.get("data")
            text = None
            if data:
                text = _sanitize(_decode(bytes(data)))
            else:
                text = ev.get("line") or ""
            with self._lock:
                buf = self.output.get(pid, "")
                buf = (buf + text)[-4096:]
                self.output[pid] = buf

    def progress_tick(self):
        with self._lock:
            # Finish jobs whose process exited before we ever attached to it.
            for pid, p in list(self.procs.items()):
                if p.get("started") and not p.get("finished") and not _pid_alive(pid):
                    self._finish(pid, p)
            running = self.running
            done = self.done
        if running == 0 and done == 0:
            self.log.progress(0.0)
            return
        pct = 100.0 * done / max(1, done + running)
        self.log.progress(pct)

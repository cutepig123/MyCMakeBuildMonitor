import threading
import time

from .cmdparse import parse_argv, target_text


def _fmt_elapsed(seconds):
    if seconds is None:
        return "--:--"
    s = int(seconds)
    return f"{s // 60:02d}:{s % 60:02d}"


class Dashboard:
    def __init__(self, interval=0.5, color=True, max_done=8, columns=100):
        self.interval = interval
        self.color = color
        self.max_done = max_done
        self.columns = columns
        self.procs = {}
        self.argv_map = {}
        self._done = []
        self.done_count = 0
        self.start_time = time.time()
        self._lock = threading.Lock()

    def set_argv(self, pid, argv):
        with self._lock:
            self.argv_map[pid] = argv
            p = self.procs.get(pid)
            if p:
                p["argv"] = argv
                p["info"] = parse_argv(p["name"], argv)

    def on_attach(self, pid, name):
        with self._lock:
            self.procs[pid] = {
                "pid": pid,
                "name": name or "?",
                "start": time.time(),
                "argv": None,
                "info": None,
                "last_read": None,
                "last_read_ts": 0.0,
            }
            argv = self.argv_map.get(pid)
            if argv:
                self.procs[pid]["argv"] = argv
                self.procs[pid]["info"] = parse_argv(name or "", argv)

    def on_detach(self, pid):
        with self._lock:
            p = self.procs.pop(pid, None)
            if not p:
                return
            self.done_count += 1
            info = p.get("info") or parse_argv(p.get("name") or "", p.get("argv") or [])
            self._done.append((pid, p.get("name") or "?", info, p.get("start")))
            if len(self._done) > self.max_done:
                self._done.pop(0)

    def handle_event(self, ev):
        t = ev.get("t")
        if t == "proc_create":
            child = ev.get("child_pid")
            if child:
                self.set_argv(child, ev.get("argv") or [])
        elif t == "file_read":
            pid = ev.get("pid")
            if pid:
                with self._lock:
                    p = self.procs.get(pid)
                    if p:
                        p["last_read"] = ev.get("path")
                        p["last_read_ts"] = time.time()

    def _row(self, p, now):
        pid = p["pid"]
        name = (p["name"] or "?")[:14]
        elapsed = _fmt_elapsed(now - p["start"])
        info = p.get("info") or {}
        action = (info.get("action") or "?")[:10]
        target = target_text(info)
        if p.get("last_read") and now - p.get("last_read_ts", 0) < 3:
            target += f"  (reading {p['last_read'][-34:]})"
        return f"{pid:<7}{name:<15}{elapsed:<8}{action:<11}{target}"

    def render(self):
        now = time.time()
        with self._lock:
            procs = sorted(self.procs.values(), key=lambda x: x["start"])
            done = list(self._done)
            done_count = self.done_count
        uptime = _fmt_elapsed(now - self.start_time)

        lines = [
            f"frida-hook-print dashboard   uptime {uptime}   running={len(procs)} done={done_count}",
            "-" * 78,
            f"{'PID':<7}{'NAME':<15}{'TIME':<8}{'ACTION':<11}TARGET",
        ]
        for p in procs:
            lines.append(self._row(p, now))
        if done:
            lines.append("-" * 78)
            lines.append("recently finished:")
            for pid, name, info, start in done:
                lines.append(f"  {name[:14]:<15} {target_text(info)}")
        return "\n".join(lines) + "\n"

    def summary(self):
        with self._lock:
            procs = list(self.procs.values())
            done_count = self.done_count
        lines = ["==== dashboard summary ===="]
        for p in procs:
            info = p.get("info") or {}
            lines.append(f"  [{p['pid']}] {p['name']} running: {target_text(info)}")
        lines.append(f"  finished tools: {done_count}")
        return "\n".join(lines)

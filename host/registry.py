import os
import threading
import time

import frida

from .config import agent_config


class Registry:
    def __init__(self, device, agent_source, cfg, on_event, on_attach=None, on_detach=None):
        self.device = device
        self.agent_source = agent_source
        self.cfg = cfg
        self.on_event = on_event
        self.on_attach = on_attach
        self.on_detach = on_detach
        self.own_pid = os.getpid()
        self.max_retries = cfg["retries"]
        self.backoff = cfg["backoff"]
        self.hooked = set()
        self.pending = {}
        self.sessions = {}
        self.source = {}
        self.tree = {}
        self._lock = threading.Lock()
        self._name_cache = {}
        self._name_ts = {}
        self._name_ttl = 1.0
        self._stop = threading.Event()

    def close(self):
        self._stop.set()
        for _pid, (session, _script) in list(self.sessions.items()):
            try:
                session.detach()
            except Exception:
                pass

    def ensure_attached(self, pid, source):
        if pid <= 0:
            return
        if pid == self.own_pid:
            return
        with self._lock:
            if pid in self.hooked or pid in self.pending:
                return
            self.pending[pid] = 0
            self.source[pid] = source
        threading.Thread(target=self._attach_worker, args=(pid, source), daemon=True).start()

    def _attach_worker(self, pid, source):
        delay = self.backoff
        for attempt in range(self.max_retries):
            if self._stop.is_set():
                break
            try:
                session = self.device.attach(pid)
                script = session.create_script(self.agent_source)
                script.on("message", lambda msg, data, p=pid: self.dispatch(p, msg, data))
                script.load()
                self._post_config(script, pid)
                with self._lock:
                    self.pending.pop(pid, None)
                    self.hooked.add(pid)
                    self.sessions[pid] = (session, script)
                session.on("detached", self._make_detached_handler(pid))
                if self.on_attach:
                    try:
                        self.on_attach(pid)
                    except Exception:
                        pass
                return
            except frida.ProcessNotFoundError:
                with self._lock:
                    self.pending.pop(pid, None)
                return
            except frida.ProcessExitedError:
                with self._lock:
                    self.pending.pop(pid, None)
                return
            except Exception as e:
                if attempt >= self.max_retries - 1:
                    with self._lock:
                        self.pending.pop(pid, None)
                    print(f"[warn] attach pid={pid} ({source}) failed: {e}")
                    return
                time.sleep(delay)
                delay *= 2

    def _make_detached_handler(self, pid):
        def on_detached(*args):
            reason = args[0] if args else "unknown"
            self._on_detached(pid, reason)

        return on_detached

    def _on_detached(self, pid, reason):
        with self._lock:
            self.hooked.discard(pid)
            self.sessions.pop(pid, None)
        if self.on_detach:
            try:
                self.on_detach(pid)
            except Exception:
                pass

    def _post_config(self, script, pid):
        name = self.get_name(pid) or ""
        cfg_msg = agent_config(self.cfg, name)
        try:
            script.post(cfg_msg)
        except Exception:
            pass

    def get_name(self, pid):
        now = time.monotonic()
        if pid in self._name_cache and now - self._name_ts.get(pid, 0) < self._name_ttl:
            return self._name_cache[pid]
        name = None
        try:
            for p in self.device.enumerate_processes():
                if p.pid == pid:
                    name = p.name
                    break
        except Exception:
            pass
        self._name_cache[pid] = name
        self._name_ts[pid] = now
        return name

    def dispatch(self, pid, message, data):
        if message.get("type") != "send":
            return
        payload = message.get("payload") or {}
        t = payload.get("t")
        if t == "proc_create":
            child = payload.get("child_pid")
            if child:
                self.ensure_attached(child, "child")
                with self._lock:
                    self.tree.setdefault(pid, set()).add(child)
        if t in ("file_read", "print") and data:
            payload["data"] = data
        try:
            self.on_event(payload)
        except Exception as e:
            print(f"[warn] on_event error: {e}")

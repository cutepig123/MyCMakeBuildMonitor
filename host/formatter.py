import locale
import os
import sys
import threading
import time


def _is_binary(chunk):
    if not chunk:
        return False
    bad = 0
    for b in chunk[:1024]:
        if b == 0 or b < 9 or (b > 126 and b < 160):
            bad += 1
    return bad / len(chunk[:1024]) > 0.15


def _sanitize(text):
    out = []
    for ch in text:
        c = ord(ch)
        if c in (9, 10, 13) or (32 <= c != 127):
            out.append(ch)
        else:
            out.append("\\x%02x" % c)
    return "".join(out)


def _decode(chunk):
    try:
        return chunk.decode("utf-8")
    except UnicodeDecodeError:
        pass
    encodings = ("gbk", "cp1252", "latin-1")
    for enc in encodings:
        try:
            return chunk.decode(enc)
        except UnicodeDecodeError:
            continue
    return chunk.decode("utf-8", "replace")


class Formatter:
    def __init__(self, preview_len=512, color=True):
        self.preview_len = preview_len
        self.color = color and sys.stdout.isatty()
        self._lock = threading.Lock()
        self._last_dedup = {}
        self._dedup_window = 0.15
    def _ts(self):
        return time.strftime("%H:%M:%S", time.localtime()) + ".%03d" % (time.time() * 1000 % 1000)

    def _tag(self, name, pid):
        return f"[{self._ts()}][{name} pid={pid}]"

    def _maybe_dedup(self, key, line):
        now = time.time()
        last = self._last_dedup.get(key)
        if last is not None and now - last < self._dedup_window:
            return True
        self._last_dedup[key] = now
        return False

    def _emit(self, line):
        with self._lock:
            print(line, flush=True)

    def read(self, ev):
        name = ev.get("proc") or "?"
        pid = ev.get("pid")
        path = ev.get("path") or "?"
        offset = ev.get("offset", 0)
        length = ev.get("len", 0)
        line = f"{self._tag(name, pid)}[read] {path} @{offset} +{length}"
        if self._maybe_dedup(("read", pid, path, offset, length), line):
            return
        self._emit(line)
        data = ev.get("data")
        preview = ev.get("preview") or ""
        if data:
            raw = bytes(data)
            total = len(raw)
            chunk = raw[: self.preview_len]
            truncated = total > self.preview_len
            if _is_binary(chunk):
                body = f"      [BINARY {total} bytes]"
            else:
                body = "      " + _sanitize(_decode(chunk))
                if truncated:
                    body += " ..."
            self._emit(body)
        elif preview:
            self._emit("      " + preview)

    def proc(self, ev):
        name = ev.get("proc") or "?"
        pid = ev.get("pid")
        event = ev.get("event")
        child = ev.get("child_pid")
        argv = ev.get("argv") or []
        if event in ("fork", "vfork", "spawn", "create"):
            line = f"{self._tag(name, pid)}[{event}] child pid={child}"
            extra = " ".join(argv) if argv else ""
            if extra:
                line += " :: " + extra
        else:
            line = f"{self._tag(name, pid)}[exec] " + (" ".join(argv) if argv else "?")
        if not self._maybe_dedup(("proc", event, pid, child), line):
            self._emit(line)

    def print(self, ev):
        name = ev.get("proc") or "?"
        pid = ev.get("pid")
        stream = ev.get("stream") or "?"
        data = ev.get("data")
        line_field = ev.get("line")
        line = f"{self._tag(name, pid)}[{stream}] "
        if data:
            raw = bytes(data)
            chunk = raw[: self.preview_len]
            truncated = len(raw) > self.preview_len
            if _is_binary(chunk):
                line += f"[BINARY {len(raw)} bytes]"
            else:
                line += _sanitize(_decode(chunk))
                if truncated:
                    line += " ..."
        elif line_field:
            line += line_field
        else:
            return
        if not self._maybe_dedup(("print", pid, stream, line), line):
            self._emit(line)

    def info(self, text):
        self._emit(f"[{self._ts()}] {text}")

    def handle(self, ev):
        t = ev.get("t")
        if t == "file_read":
            self.read(ev)
        elif t == "proc_create":
            self.proc(ev)
        elif t == "print":
            self.print(ev)

import os
import threading
import time

# ---------------------------------------------------------------------------
# FASTBuild "-monitor" protocol writer
#
# Mirrors the producer in fastbuild/fastbuild:
#   Code/Tools/FBuild/FBuildCore/FLog.cpp                     (FLog::Monitor)
#   Code/Tools/FBuild/FBuildCore/WorkerPool/JobQueue.cpp      (START_JOB / FINISH_JOB)
#   Code/Tools/FBuild/FBuildCore/WorkerPool/JobQueueRemote.cpp(FINISH_JOB SUCCESS/ERROR)
#   Code/Tools/FBuild/FBuildCore/FBuild.cpp                   (PROGRESS_STATUS)
#   Code/Tools/FBuild/FBuildCore/Graph/ObjectNode.cpp         (GRAPH)
#
# Every line is: "<FILETIME> <COMMAND> ...\n"
#   - FILETIME = Windows 100ns ticks since 1601-01-01 UTC (Time::GetCurrentFileTime(),
#     which uses GetSystemTime() == UTC), monotonically increasing.
#   - The consumer (FASTBuildMonitor VSIX, FASTBuildMonitorControl.xaml.cs) tokenizes
#     each line with Regex ["].+?["]|[^ ]+  (no escapes inside quotes), so a job/event
#     name must never contain '"', '\n' or '\r'.
# ---------------------------------------------------------------------------

# 1601-01-01 -> 1970-01-01 in 100ns units (Windows FILETIME epoch offset).
EPOCH_AS_FILETIME = 116444736000000000

_DEFAULT_PATH = os.path.join(os.environ.get("TEMP", "."), "FastBuild", "FastBuildLog.log")


def _filetime(now_utc=None):
    # Exact integer math, same as the reference:
    #   (time.time_ns() // 100) + EPOCH_AS_FILETIME
    if now_utc is None:
        return (time.time_ns() // 100) + EPOCH_AS_FILETIME
    # datetime input kept for callers/tests; use microsecond-to-100ns carefully.
    from datetime import datetime, timezone

    return int((now_utc - datetime(1601, 1, 1, tzinfo=timezone.utc)).total_seconds() * 10_000_000)


def _ansi():
    try:
        return "mbcs"
    except LookupError:
        return "utf-8"


# Valid FINISH_JOB results (FBuild.cpp -> JobQueue.cpp / JobQueueRemote.cpp,
# plus TIMEOUT written by Protocol/Client.cpp). The consumer maps:
#   FAILED/ERROR -> red, SUCCESS/SUCCESS_COMPLETE -> green,
#   SUCCESS_CACHED/SUCCESS_PREPROCESSED -> cached color, TIMEOUT -> gray.
RESULT_SUCCEEDED = "SUCCESS"
RESULT_SUCCEEDED_COMPLETED = "SUCCESS_COMPLETE"
RESULT_SUCCEEDED_CACHED = "SUCCESS_CACHED"
RESULT_SUCCEEDED_PREPROCESSED = "SUCCESS_PREPROCESSED"
RESULT_FAILED = "FAILED"
RESULT_ERROR = "ERROR"
RESULT_ABORTED = "ABORTED"
RESULT_TIMEOUT = "TIMEOUT"


class FastBuildLog:
    def __init__(self, path=None):
        self.path = path or _DEFAULT_PATH
        self._lock = threading.Lock()
        self._fh = None
        self._last_ts = 0
        self._last_progress = 0.0

    def start(self, host_pid):
        d = os.path.dirname(self.path)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        # Truncate the file: the consumer detects a rewritten file by comparing the
        # first bytes / length, and ResetState()s to re-parse from the top.
        self._fh = open(self.path, "w", encoding=_ansi(), errors="replace", newline="\n")
        self._write("START_BUILD 1 %d" % host_pid)

    def _next_ts(self):
        ts = _filetime()
        if ts <= self._last_ts:
            ts = self._last_ts + 1
        self._last_ts = ts
        return ts

    def _write(self, message):
        with self._lock:
            if self._fh is None:
                return
            self._fh.write("%d %s\n" % (self._next_ts(), message))
            self._fh.flush()

    def start_job(self, name):
        self._write('START_JOB local "%s"' % name)

    def finish_job(self, name, result=RESULT_SUCCEEDED, output=""):
        # The producer always writes the message buffer argument (may be empty):
        #   FINISH_JOB %s local "%s" "%s"
        self._write('FINISH_JOB %s local "%s" "%s"' % (result, name, output or ""))

    def progress(self, pct):
        now = time.monotonic()
        with self._lock:
            if now - self._last_progress < 1.0:
                return
            self._last_progress = now
        # FBuild.cpp: FLOG_MONITOR( "PROGRESS_STATUS %f \n", m_SmoothedProgressCurrent )
        self._write("PROGRESS_STATUS %.6f" % max(0.0, min(99.9, pct)))

    def graph(self, group, counter, unit, value):
        # ObjectNode.cpp: GRAPH <group> "<counter>" <unit> <value>
        self._write('GRAPH %s "%s" %s %.6f' % (group, counter, unit, value))

    def stop(self):
        with self._lock:
            if self._fh is None:
                return
            self._fh.write("%d STOP_BUILD\n" % self._next_ts())
            self._fh.flush()
            self._fh.close()
            self._fh = None

    def close(self):
        self.stop()

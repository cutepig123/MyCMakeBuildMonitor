import os
import re
import tempfile

from host.cmdparse import is_work_process, target_text, parse_argv
from host.config import parse_args
from host.fastbuild_log import FastBuildLog, _ansi
from host.fbmapper import FBuildMapper

LOCAL = "local"


class MiniMonitor:
    def __init__(self):
        self.running = False
        self.start_pid = 0
        self.cores = []
        self.completed = []
        self.unknown = []
        self.progress = []
        self.timestamps = []
        self.max_cores = 0

    def feed(self, text):
        for line in text.split("\n"):
            if not line.strip():
                continue
            tokens = re.findall(r'"(?:[^"]+)"|[^ ]+', line)
            if len(tokens) < 2:
                continue
            ts = int(tokens[0])
            cmd = tokens[1]
            self.timestamps.append(ts)
            if cmd == "START_BUILD":
                self.start_pid = int(tokens[3])
                self.running = int(tokens[2]) == 1
            elif cmd == "STOP_BUILD":
                self.running = False
            elif cmd == "START_JOB" and self.running:
                name = tokens[3][1:-1]
                for i, c in enumerate(self.cores):
                    if c is None:
                        self.cores[i] = name
                        break
                else:
                    self.cores.append(name)
                self.max_cores = max(self.max_cores, len(self.cores))
            elif cmd == "FINISH_JOB" and self.running:
                name = tokens[4][1:-1]
                for i, c in enumerate(self.cores):
                    if c == name:
                        self.cores[i] = None
                        self.completed.append(name)
                        break
                else:
                    self.unknown.append(("unmatched_finish", name))
            elif cmd == "PROGRESS_STATUS":
                self.progress.append(float(tokens[2]))
            else:
                self.unknown.append(("unknown_cmd", cmd))


def make_log(tmp, name="fblog.log"):
    path = os.path.join(tmp, name)
    return FastBuildLog(path)


def read_log(path):
    with open(path, "r", encoding=_ansi(), errors="replace") as f:
        return f.read()


def test_writer_format():
    tmp = tempfile.mkdtemp()
    log = make_log(tmp)
    log.start(1234)
    log.start_job("a.cpp -> a.obj")
    log.finish_job("a.cpp -> a.obj")
    log.stop()
    text = read_log(log.path)
    lines = text.splitlines()
    assert len(lines) == 4
    assert lines[0].endswith("START_BUILD 1 1234")
    assert lines[-1].endswith("STOP_BUILD")
    toks0 = re.findall(r'"(?:[^"]+)"|[^ ]+', lines[0])
    assert toks0[0].isdigit() and toks0[1] == "START_BUILD"
    print("writer_format OK")


def test_monotonic_timestamps():
    tmp = tempfile.mkdtemp()
    log = make_log(tmp)
    log.start(1)
    ts = []
    for _ in range(50):
        log.start_job("x")
        ts.append(log._last_ts)
    assert all(b >= a for a, b in zip(ts, ts[1:]))
    print("monotonic OK")


def test_mapper_parallel_build():
    tmp = tempfile.mkdtemp()
    log = make_log(tmp)
    log.start(999)
    m = FBuildMapper(log, jobs="auto")

    m.set_argv(1, ["cmake", "--build", ".", "--target", "app"])
    m.on_attach(1, "cmake.exe")

    jobs = [
        (10, ["cl.exe", "/c", "main.cpp", "/Fobuild\\main.obj"]),
        (11, ["cl.exe", "/c", "util.cpp", "/Fobuild\\util.obj"]),
        (12, ["cl.exe", "/c", "net.cpp", "/Fobuild\\net.obj"]),
    ]
    for pid, argv in jobs:
        m.on_attach(pid, "cl.exe")
        m.set_argv(pid, argv)

    m.on_attach(20, "ninja.exe")
    m.set_argv(20, ["ninja", "-j4"])
    m.on_attach(21, "cmd.exe")
    m.set_argv(21, ["cmd", "/c", "echo hi"])

    m.progress_tick()
    for pid, _argv in jobs:
        m.on_detach(pid)
    m.on_detach(1)
    m.on_detach(20)
    m.on_detach(21)
    m.progress_tick()
    log.stop()

    mon = MiniMonitor()
    mon.feed(read_log(log.path))
    assert mon.running is False
    assert mon.start_pid == 999
    assert not mon.unknown, mon.unknown
    assert len(mon.completed) == 4, mon.completed
    assert "main.obj" in mon.completed
    assert "app" in mon.completed
    assert mon.max_cores >= 3
    assert mon.progress and mon.progress[0] >= 0.0
    assert all(b >= a for a, b in zip(mon.timestamps, mon.timestamps[1:]))
    print("mapper_parallel_build OK")


def test_sanitization():
    tmp = tempfile.mkdtemp()
    log = make_log(tmp)
    log.start(5)
    m = FBuildMapper(log, jobs="auto")
    m.on_attach(30, 'cl"bad'.replace('"', '`') + ".exe")
    m.set_argv(30, ["cl.exe", "/c", 'weird"name.cpp'])
    m.handle_event({"t": "print", "pid": 30, "data": b'line1\n"quoted"\nline2\n'})
    m.on_detach(30)
    log.stop()
    text = read_log(log.path)
    mon = MiniMonitor()
    mon.feed(text)
    assert not mon.unknown, mon.unknown
    assert len(mon.completed) == 1
    assert all('"' not in name for name in mon.completed)
    print("sanitization OK")


def test_finish_job_always_has_output_arg():
    # The producer always writes the 3rd quoted argument (possibly empty ""):
    #   FINISH_JOB %s local "%s" "%s"
    tmp = tempfile.mkdtemp()
    log = make_log(tmp)
    log.start(1)
    log.start_job("a.cpp -> a.obj")
    log.finish_job("a.cpp -> a.obj")
    log.stop()
    text = read_log(log.path)
    line = [l for l in text.splitlines() if "FINISH_JOB" in l][0]
    toks = re.findall(r'"(?:[^"]+)"|[^ ]+', line)
    assert len(toks) == 6
    assert toks[1] == "FINISH_JOB"
    assert toks[2] == "SUCCESS"
    assert toks[3] == LOCAL
    assert toks[5] == '""'
    print("finish_job_always_has_output_arg OK")


def test_progress_status_is_float():
    tmp = tempfile.mkdtemp()
    log = make_log(tmp)
    log.start(1)
    log.progress(33.3)
    log.stop()
    text = read_log(log.path)
    line = [l for l in text.splitlines() if "PROGRESS_STATUS" in l][0]
    assert re.search(r"PROGRESS_STATUS \d+\.\d{6}", line), line
    print("progress_status_is_float OK")


def test_duplicate_concurrent_names_disambiguated():
    tmp = tempfile.mkdtemp()
    log = make_log(tmp)
    log.start(7)
    m = FBuildMapper(log, jobs="auto")
    argv = ["cl.exe", "/c", "same.cpp", "/Fobuild\\same.obj"]
    for pid in (10, 11):
        m.on_attach(pid, "cl.exe")
        m.set_argv(pid, list(argv))
    assert len(m.active_names) == 2
    assert "same.obj" in m.active_names
    assert "same.obj (#2)" in m.active_names
    m.on_detach(10)
    m.on_detach(11)
    log.stop()
    text = read_log(log.path)
    starts = re.findall(r'START_JOB local "([^"]+)"', text)
    finishes = re.findall(r'FINISH_JOB SUCCESS local "([^"]+)"', text)
    assert starts == ["same.obj", "same.obj (#2)"]
    assert sorted(finishes) == sorted(starts)
    print("duplicate_concurrent_names_disambiguated OK")


def test_graph_command_format():
    tmp = tempfile.mkdtemp()
    log = make_log(tmp)
    log.start(1)
    log.graph("FASTBuild", "Distributable Jobs MemUsage", "MB", 12.5)
    log.stop()
    text = read_log(log.path)
    line = [l for l in text.splitlines() if "GRAPH" in l][0]
    toks = re.findall(r'"(?:[^"]+)"|[^ ]+', line)
    assert toks[1] == "GRAPH"
    assert toks[2] == "FASTBuild"
    assert toks[3] == '"Distributable Jobs MemUsage"'
    assert toks[4] == "MB"
    print("graph_command_format OK")


def test_tracker_wrapped_cl_qualifies():
    # MSBuild wraps cl/link in Tracker.exe and puts args in a ".rsp"; the real tool
    # is embedded later in the command line, and cmake -E helpers must be ignored.
    cl = [r'"C:\...\Tracker.exe"', "@cfg.tmp", "/c", r'"C:\...\CL.exe"', "@C:\\x\\cl.rsp"]
    assert is_work_process("", cl)
    lnk = [r'"C:\...\Tracker.exe"', "/a", "@cfg.tmp", "/c", r'"C:\...\link.exe"', "@rsp"]
    assert is_work_process("", lnk)
    helper = ['"C:/cmake.exe"', "-E", "copy_if_different", "a.dll", "b.dll"]
    assert not is_work_process("", helper)
    wrapper = ["cmd.exe", "/Q", "/D", "/C", r"C:\...\tmp.exec.cmd"]
    assert not is_work_process("", wrapper)
    print("tracker_wrapped_cl_qualifies OK")


def test_rsp_expansion_for_display(tmp_path=None):
    tmp = tempfile.mkdtemp()
    rsp = os.path.join(tmp, "cl.rsp")
    with open(rsp, "w", encoding="utf-16") as f:
        f.write('/nologo /EHsc /c "D:\\src\\Flow.cpp" /Fo"D:\\build\\flow.dir\\Debug\\\\"')
    argv = [r'"C:\...\Tracker.exe"', "@cfg.tmp", "/c", r'"C:\...\CL.exe"', "@" + rsp]
    info = parse_argv("", argv)
    text = target_text(info, max_len=120)
    # /Fo names an output directory, so the obj takes the source's basename.
    assert text == "Flow.cpp -> Flow.obj", text
    print("rsp_expansion_for_display OK")


def test_job_finishes_when_process_exits():
    tmp = tempfile.mkdtemp()
    log = make_log(tmp)
    log.start(3)
    m = FBuildMapper(log, jobs="auto")
    # A compile that is never attached: the job must start from the parent's
    # proc_create event and finish via the liveness poll.
    m.set_argv(999999, ["cl.exe", "/c", "main.cpp", "/Fomain.obj"])
    assert m.running == 1
    m.progress_tick()
    assert m.done == 1 and m.running == 0
    log.stop()
    text = read_log(log.path)
    assert "START_JOB local \"main.obj\"" in text
    assert "FINISH_JOB SUCCESS local \"main.obj\"" in text
    print("job_finishes_when_process_exits OK")


def test_monitor_match_sanitized_and_adds_orchestrators():
    # The user's regex may have stray spaces, and the monitor must always attach to
    # the long-lived build drivers (MSBuild/ninja/cmake) so child cl/link are seen.
    cfg = parse_args(["--fastbuild-monitor", "--match", "ninja  | cmake | cl"])
    assert "|".join(p.strip() for p in "ninja  | cmake | cl".split("|")) in cfg["match_re"].pattern
    for name in ("cmake.exe", "MSBuild.exe", "ninja.exe", "make.exe", "cl.exe"):
        assert cfg["match_re"].match(name), name
    assert not cfg["match_re"].match("powershell.exe")
    # non-monitor mode keeps the original regex untouched
    cfg2 = parse_args([])
    assert cfg2["match_re"].pattern == r"^(cmake|cmake3|ctest|cpack|ccmake)$"
    print("monitor_match_sanitized_and_adds_orchestrators OK")


if __name__ == "__main__":
    test_writer_format()
    test_monotonic_timestamps()
    test_mapper_parallel_build()
    test_sanitization()
    test_finish_job_always_has_output_arg()
    test_progress_status_is_float()
    test_duplicate_concurrent_names_disambiguated()
    test_graph_command_format()
    test_tracker_wrapped_cl_qualifies()
    test_rsp_expansion_for_display()
    test_job_finishes_when_process_exits()
    test_monitor_match_sanitized_and_adds_orchestrators()
    print("ALL_FASTBUILD_TESTS_OK")

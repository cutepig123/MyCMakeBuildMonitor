"""Generate fake FASTBuild monitor log data for testing FASTBuild Monitor
without running a real build.

Writes a simulated build session (random cl/link/cmake jobs, parallel cores,
progress and occasional failures) to the monitor log the same way the real
frida-hook-print --fastbuild-monitor does, then keeps the log live for N seconds.
Open FASTBuild Monitor (VSIX/Standalone) while this runs to watch the Gantt.

Usage:
    python fake_fastbuild_log.py [--seconds 30] [--workers 6] [--seed 1] [--log PATH]
"""

import argparse
import os
import random
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from host.fastbuild_log import FastBuildLog, RESULT_FAILED, RESULT_SUCCEEDED

# ---------------------------------------------------------------------------
# Fake build "inventory"
# ---------------------------------------------------------------------------

COMPILE_UNITS = [
    ("main", "build\\main.obj"),
    ("ui\\renderer", "build\\ui\\renderer.obj"),
    ("ui\\panel", "build\\ui\\panel.obj"),
    ("core\\engine", "build\\core\\engine.obj"),
    ("core\\math", "build\\core\\math.obj"),
    ("net\\client", "build\\net\\client.obj"),
    ("net\\server", "build\\net\\server.obj"),
    ("io\\config", "build\\io\\config.obj"),
    ("io\\asset", "build\\io\\asset.obj"),
    ("sys\\window", "build\\sys\\window.obj"),
    ("sys\\input", "build\\sys\\input.obj"),
    ("utils\\pool", "build\\utils\\pool.obj"),
    ("utils\\log", "build\\utils\\log.obj"),
    ("third\\json", "build\\third\\json.obj"),
    ("third\\toml", "build\\third\\toml.obj"),
    ("game\\player", "build\\game\\player.obj"),
    ("game\\world", "build\\game\\world.obj"),
    ("game\\fx", "build\\game\\fx.obj"),
]

EXE_JOBS = [
    ("engine.lib", "bin\\app.exe"),
    ("engine.lib", "bin\\game.dll"),
    ("engine.lib", "bin\\tool.exe"),
]

WARNINGS = [
    "C4267: 'argument': conversion from 'size_t' to 'uint32_t'",
    "C4244: 'return': conversion from 'double' to 'float'",
    "warning: unused parameter 'ctx'",
    "warning: missing-field-initializers",
]


def _pick(rng):
    roll = rng.random()
    if roll < 0.72:  # most jobs are compiles -> event name is the output file
        _, obj = rng.choice(COMPILE_UNITS)
        return (obj, RESULT_SUCCEEDED)
    if roll < 0.90:  # some links
        _, exe = rng.choice(EXE_JOBS)
        return (exe, RESULT_SUCCEEDED)
    if roll < 0.95:  # occasional cmake step
        return (rng.choice(["cmake build", "cmake configure"]), RESULT_SUCCEEDED)
    # rare failure to exercise the FAILED (red) state
    _, obj = rng.choice(COMPILE_UNITS)
    return (obj, RESULT_FAILED)


# ---------------------------------------------------------------------------
# Simulated build session
# ---------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(description="Write fake FASTBuild monitor log data.")
    p.add_argument("--seconds", type=float, default=30.0, help="simulated build duration (s)")
    p.add_argument("--workers", type=int, default=0,
                   help="max parallel jobs (default: min(8, cpu_count))")
    p.add_argument("--seed", type=int, default=None, help="random seed for reproducibility")
    p.add_argument("--log", default=None,
                   help="monitor log path (default %%TEMP%%\\FastBuild\\FastBuildLog.log)")
    args = p.parse_args(argv)

    workers = args.workers or min(8, os.cpu_count() or 4)
    rng = random.Random(args.seed)

    log = FastBuildLog(args.log)
    log.start(os.getpid())
    print("[fake-fastbuild] log -> %s (workers=%d, %.0fs)" % (log.path, workers, args.seconds), flush=True)

    lock = threading.Lock()
    active_names = set()
    done = 0
    active = []  # list of threads
    deadline = time.monotonic() + args.seconds

    def unique_name(base):
        # The monitor pairs FINISH_JOB with the first active START_JOB that has the
        # same name, so concurrently-running jobs must have unique labels (mirrors
        # host/fbmapper._unique_name).
        if base not in active_names:
            active_names.add(base)
            return base
        n = 2
        while True:
            cand = "%s (#%d)" % (base[:118], n)
            if cand not in active_names:
                active_names.add(cand)
                return cand
            n += 1

    def launch_job():
        nonlocal done
        base, result = _pick(rng)
        with lock:
            display = unique_name(base)
        dur = rng.uniform(0.6, 3.5)
        log.start_job(display)

        def run():
            time.sleep(dur)
            if result == RESULT_FAILED:
                log.finish_job(display, result=RESULT_FAILED,
                               output=rng.choice(WARNINGS))
            else:
                log.finish_job(display)
            nonlocal done
            with lock:
                active_names.discard(display)
                done += 1

        t = threading.Thread(target=run, daemon=True)
        with lock:
            active.append(t)
        t.start()

    # a "root" cmake build bar that spans the whole session
    log.start_job("cmake build")

    while time.monotonic() < deadline:
        # keep the pool full
        with lock:
            free = workers - sum(1 for t in active if t.is_alive())
        for _ in range(free):
            launch_job()
        with lock:
            running = sum(1 for t in active if t.is_alive())
            if done + running:
                pct = 100.0 * done / (done + running)
        log.progress(pct)
        time.sleep(0.4)

    # let in-flight jobs drain (bounded)
    t0 = time.monotonic()
    while time.monotonic() - t0 < 10:
        with lock:
            running = sum(1 for t in active if t.is_alive())
        if running == 0:
            break
        time.sleep(0.2)

    log.finish_job("cmake build")
    log.progress(99.9)
    log.stop()
    print("[fake-fastbuild] done: %d jobs" % done, flush=True)


if __name__ == "__main__":
    main()

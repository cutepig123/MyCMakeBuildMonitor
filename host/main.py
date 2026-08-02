import os
import sys
import time

import frida

from . import build_agent
from .config import parse_args
from .dashboard import Dashboard
from .fastbuild_log import FastBuildLog
from .fbmapper import FBuildMapper
from .formatter import Formatter
from .registry import Registry
from .throttle import Throttle
from .tracks.attach_scan import AttachScanner
from .tracks.sys_monitor import SysMonitor


def _force_utf8_output():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv=None):
    _force_utf8_output()
    cfg = parse_args(argv)

    if not (cfg["read_enabled"] or cfg["proc_enabled"] or cfg["print_enabled"]):
        print("error: all interception types disabled")
        return 2

    bundle_path = build_agent.build_agent()
    with open(bundle_path, "r", encoding="utf-8") as f:
        agent_source = f.read()

    device = frida.get_local_device()
    tty = sys.stdout.isatty()

    event_sinks = []
    attach_sinks = []
    detach_sinks = []
    dashboard = None
    fb_mapper = None
    fb_log = None

    if cfg["fastbuild_monitor"]:
        fb_log = FastBuildLog(cfg["fastbuild_log"])
        fb_log.start(os.getpid())
        fb_mapper = FBuildMapper(fb_log, jobs=cfg["fastbuild_jobs"])
        event_sinks.append(fb_mapper.handle_event)
        attach_sinks.append(fb_mapper.on_attach)
        detach_sinks.append(fb_mapper.on_detach)
        print(f"[fastbuild-monitor] log -> {fb_log.path}", flush=True)

    if cfg["dashboard"]:
        dashboard = Dashboard(interval=cfg["dash_interval"], color=tty)
        event_sinks.append(dashboard.handle_event)
        attach_sinks.append(dashboard.on_attach)
        detach_sinks.append(dashboard.on_detach)
    else:
        formatter = Formatter(preview_len=cfg["preview_len"])
        throttle = Throttle(rate=cfg["rate"])

        def on_event_formatter(ev):
            if throttle.allow():
                formatter.handle(ev)

        event_sinks.append(on_event_formatter)

    def on_event(ev):
        for sink in event_sinks:
            try:
                sink(ev)
            except Exception as e:
                print(f"[warn] sink error: {e}")

    def on_attach(pid):
        name = registry.get_name(pid)
        for sink in attach_sinks:
            try:
                sink(pid, name)
            except Exception as e:
                print(f"[warn] attach sink error: {e}")

    def on_detach(pid):
        for sink in detach_sinks:
            try:
                sink(pid)
            except Exception as e:
                print(f"[warn] detach sink error: {e}")

    registry = Registry(device, agent_source, cfg, on_event, on_attach=on_attach, on_detach=on_detach)

    for pid in cfg["pids"]:
        registry.ensure_attached(pid, "manual")

    spawn_pid = None
    if cfg["spawn"]:
        cmd = cfg["spawn_cmd"]
        if not cmd:
            print("error: --spawn requires a command")
            return 2
        spawn_pid = device.spawn(cmd)
        print(f"[spawn] {cmd} -> pid={spawn_pid}")
        registry.ensure_attached(spawn_pid, "spawn")
        if dashboard:
            dashboard.set_argv(spawn_pid, cmd)
        if fb_mapper:
            fb_mapper.set_argv(spawn_pid, cmd)
        device.resume(spawn_pid)

    if dashboard:
        print(
            f"[dashboard] match={cfg['match']!r} | read={cfg['read_enabled']} "
            f"proc={cfg['proc_enabled']} print={cfg['print_enabled']} | ctrl+c to quit",
            flush=True,
        )
    else:
        formatter.info(
            f"monitoring cmake (match={cfg['match_re'].pattern!r}) | read={cfg['read_enabled']} proc={cfg['proc_enabled']} "
            f"print={cfg['print_enabled']} mode={cfg['print_mode']} | ctrl+c to stop"
        )

    threads = []
    if not cfg["no_scan"]:
        threads.append(AttachScanner(device, registry, cfg["match_re"], cfg["scan_interval"]).start())
    if not cfg["no_sysmon"]:
        threads.append(SysMonitor(registry, cfg["match_re"], cfg["sys_interval"]).start())

    hide_cursor = "\x1b[?25l" if tty else ""
    show_cursor = "\x1b[?25h" if tty else ""
    clear_screen = "\x1b[2J\x1b[H" if tty else ""

    def progress_tick():
        if fb_mapper:
            fb_mapper.progress_tick()

    try:
        if dashboard:
            if tty:
                print(hide_cursor, end="", flush=True)
            while True:
                if tty:
                    print(clear_screen, end="")
                print(dashboard.render(), end="", flush=True)
                progress_tick()
                time.sleep(dashboard.interval)
        else:
            while True:
                n = throttle.pop_summary()
                if n:
                    formatter.info(f"suppressed {n} events (rate limit {cfg['rate']}/s)")
                progress_tick()
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        registry.close()
        if fb_log:
            fb_log.stop()
        if dashboard:
            if tty:
                print(show_cursor, end="", flush=True)
            print()
            print(dashboard.summary(), flush=True)
        else:
            n = throttle.pop_summary()
            if n:
                formatter.info(f"suppressed {n} events (rate limit {cfg['rate']}/s)")
            formatter.info(f"stopped | hooked={len(registry.hooked)} | tree={len(registry.tree)} nodes")
    return 0


if __name__ == "__main__":
    sys.exit(main())

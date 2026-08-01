import signal
import sys
import time

import frida

from . import build_agent
from .config import parse_args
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
    formatter = Formatter(preview_len=cfg["preview_len"])
    throttle = Throttle(rate=cfg["rate"])

    def on_event(ev):
        if not throttle.allow():
            return
        formatter.handle(ev)

    registry = Registry(device, agent_source, cfg, on_event)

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
        device.resume(spawn_pid)

    formatter.info(
        f"monitoring cmake (match={cfg['match']!r}) | read={cfg['read_enabled']} proc={cfg['proc_enabled']} "
        f"print={cfg['print_enabled']} mode={cfg['print_mode']} | ctrl+c to stop"
    )

    threads = []
    if not cfg["no_scan"]:
        threads.append(AttachScanner(device, registry, cfg["match_re"], cfg["scan_interval"]).start())
    if not cfg["no_sysmon"]:
        threads.append(SysMonitor(registry, cfg["match_re"], cfg["sys_interval"]).start())

    try:
        while True:
            n = throttle.pop_summary()
            if n:
                formatter.info(f"suppressed {n} events (rate limit {cfg['rate']}/s)")
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        registry.close()
        n = throttle.pop_summary()
        if n:
            formatter.info(f"suppressed {n} events (rate limit {cfg['rate']}/s)")
        formatter.info(
            f"stopped | hooked={len(registry.hooked)} | tree={len(registry.tree)} nodes"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

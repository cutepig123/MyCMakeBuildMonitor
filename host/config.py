import argparse
import re

DEFAULTS = {
    "match": r"^(cmake|cmake3|ctest|cpack|ccmake)$",
    "scan_interval": 0.3,
    "sys_interval": 0.4,
    "preview_len": 512,
    "max_report": 4096,
    "read_enabled": True,
    "proc_enabled": True,
    "print_enabled": True,
    "print_mode": "write",
    "exclude": [],
    "rate": 200,
    "retries": 5,
    "backoff": 0.2,
}


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        prog="frida-hook-print",
        description="Monitor cmake and its children: file reads, process creation, printf output.",
    )
    p.add_argument("--pid", type=int, action="append", default=[], help="attach an existing pid (repeatable)")
    p.add_argument("--spawn", action="store_true", help="spawn the following command then monitor it")
    p.add_argument("command", nargs="*", help="command to spawn after '--' when --spawn is used")
    p.add_argument("--match", default=DEFAULTS["match"], help="process-name regex for cmake discovery")
    p.add_argument("--no-read", dest="read_enabled", action="store_false", help="disable file-read interception")
    p.add_argument("--no-proc", dest="proc_enabled", action="store_false", help="disable process-creation interception")
    p.add_argument("--no-print", dest="print_enabled", action="store_false", help="disable printf interception")
    p.add_argument("--print-mode", choices=["write", "printf"], default=DEFAULTS["print_mode"], help="printf capture mode")
    p.add_argument("--preview", type=int, default=DEFAULTS["preview_len"], help="max preview bytes shown per line")
    p.add_argument("--max-report", type=int, default=DEFAULTS["max_report"], help="max bytes forwarded to host per event")
    p.add_argument("--exclude", action="append", default=[], help="exclude paths containing this substring")
    p.add_argument("--rate", type=int, default=DEFAULTS["rate"], help="max events printed per second before throttling")
    p.add_argument("--scan-interval", type=float, default=DEFAULTS["scan_interval"], help="attach-scan interval (s)")
    p.add_argument("--sys-interval", type=float, default=DEFAULTS["sys_interval"], help="system monitor poll interval (s)")
    p.add_argument("--no-sysmon", action="store_true", help="disable track B (system-wide process monitor)")
    p.add_argument("--no-scan", action="store_true", help="disable track A (periodic attach scan)")
    p.add_argument("--retries", type=int, default=DEFAULTS["retries"], help="attach retry count")
    p.add_argument("--backoff", type=float, default=DEFAULTS["backoff"], help="attach retry backoff base (s)")

    args = p.parse_args(argv)

    cfg = dict(DEFAULTS)
    cfg.update(
        {
            "pids": args.pid,
            "spawn": args.spawn,
            "spawn_cmd": list(args.command),
            "match": args.match,
            "read_enabled": args.read_enabled,
            "proc_enabled": args.proc_enabled,
            "print_enabled": args.print_enabled,
            "print_mode": args.print_mode,
            "preview_len": args.preview,
            "max_report": args.max_report,
            "exclude": args.exclude,
            "rate": args.rate,
            "scan_interval": args.scan_interval,
            "sys_interval": args.sys_interval,
            "no_sysmon": args.no_sysmon,
            "no_scan": args.no_scan,
            "retries": args.retries,
            "backoff": args.backoff,
        }
    )
    try:
        cfg["match_re"] = re.compile(cfg["match"])
    except re.error:
        cfg["match_re"] = re.compile(re.escape(cfg["match"]))
    return cfg


def agent_config(cfg, name):
    return {
        "type": "config",
        "config": {
            "name": name,
            "preview_len": cfg["preview_len"],
            "max_report": cfg["max_report"],
            "read_enabled": cfg["read_enabled"],
            "proc_enabled": cfg["proc_enabled"],
            "print_enabled": cfg["print_enabled"],
            "print_mode": cfg["print_mode"],
            "exclude": cfg["exclude"],
        },
    }

import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from host import build_agent  # noqa: E402
from host.config import parse_args  # noqa: E402
from host.registry import Registry  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TARGET_CODE = (
    "import subprocess,sys,time\n"
    "time.sleep(1.2)\n"
    "with open('requirements.txt','rb') as f: f.read()\n"
    "sys.stdout.write('SMOKE_OUTPUT\\n'); sys.stdout.flush()\n"
    "sys.stderr.write('SMOKE_ERR\\n'); sys.stderr.flush()\n"
    "subprocess.Popen([sys.executable,'-c','import time; time.sleep(3)'])\n"
    "time.sleep(6)\n"
)


def main():
    bundle_path = build_agent.build_agent()
    with open(bundle_path, "r", encoding="utf-8") as f:
        agent_source = f.read()

    import frida

    device = frida.get_local_device()
    proc = subprocess.Popen([sys.executable, "-c", TARGET_CODE], cwd=ROOT)
    time.sleep(0.8)

    cfg = parse_args(["--no-scan", "--no-sysmon"])
    events = []
    registry = Registry(device, agent_source, cfg, events.append)
    registry.ensure_attached(proc.pid, "manual")

    deadline = time.time() + 9
    seen_read = seen_out = seen_err = seen_proc = False
    while time.time() < deadline:
        for ev in events:
            if ev.get("t") == "file_read" and "requirements.txt" in (ev.get("path") or ""):
                seen_read = True
            if ev.get("t") == "proc_create":
                seen_proc = True
            if ev.get("t") == "print":
                data = ev.get("data")
                text = bytes(data).decode("utf-8", "replace") if data else (ev.get("line") or "")
                if "SMOKE_OUTPUT" in text:
                    seen_out = True
                if "SMOKE_ERR" in text:
                    seen_err = True
        if seen_read and seen_out and seen_err and seen_proc:
            break
        time.sleep(0.2)

    proc.terminate()
    registry.close()

    ok = all([seen_read, seen_out, seen_err, seen_proc])
    print(
        f"file_read={'OK' if seen_read else 'FAIL'} "
        f"stdout={'OK' if seen_out else 'FAIL'} "
        f"stderr={'OK' if seen_err else 'FAIL'} "
        f"proc_create={'OK' if seen_proc else 'FAIL'}"
    )
    if not ok:
        print("captured events:")
        for ev in events:
            print("  ", ev.get("t"), ev.get("path"), ev.get("line"), ev.get("event"), ev.get("child_pid"))
        sys.exit(1)
    print("SMOKE_TEST_OK")


if __name__ == "__main__":
    main()

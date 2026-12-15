#!/usr/bin/env python3
"""Lightweight read-only status dashboard for the Gerych Lab DGX Spark.

Zero external dependencies. Caches status snapshots for 15 seconds, HTML-escapes all
dynamic values, omits job names, and avoids sudo for Slurm/GPU/memory queries.
"""

from __future__ import annotations

import grp
import html
import json
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


LAB_NAME = os.environ.get("LAB_NAME", "Gerych Lab")
BIND_HOST = os.environ.get("STATUS_WEB_HOST", "0.0.0.0")
BIND_PORT = _env_int("STATUS_WEB_PORT", 8080)
CACHE_SECONDS = _env_int("STATUS_CACHE_SECONDS", 15)
USER_QUOTA_HARD_GB = _env_int("USER_QUOTA_HARD_GB", 300)
DISK_WARNING_PERCENT = _env_int("DISK_WARNING_PERCENT", 85)
LAB_STUDENT_GROUP = os.environ.get("LAB_STUDENT_GROUP", "lab-students")
HOME_PATH = os.environ.get("HOME_PATH", "/home")


def run_cmd(cmd: list[str], timeout: int = 5) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return proc.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def parse_squeue_running(raw: str) -> dict[str, Any] | None:
    if not raw.strip():
        return None
    line = raw.strip().splitlines()[0]
    parts = line.split("|")
    if len(parts) < 4:
        return None
    return {
        "user": parts[0].strip(),
        "elapsed": parts[1].strip(),
        "remaining": parts[2].strip(),
        "qos": parts[3].strip(),
    }


def parse_squeue_pending(raw: str) -> list[dict[str, str]]:
    queue: list[dict[str, str]] = []
    for line in raw.strip().splitlines():
        parts = line.split("|")
        if len(parts) < 3:
            continue
        queue.append(
            {
                "user": parts[0].strip(),
                "qos": parts[1].strip(),
                "time_limit": parts[2].strip(),
            }
        )
    return queue


def parse_nvidia_smi(raw: str) -> dict[str, int | None]:
    if not raw.strip():
        return {"gpu_util_pct": None, "temp_c": None}
    parts = [p.strip() for p in raw.strip().splitlines()[0].split(",")]
    util = int(parts[0]) if len(parts) >= 1 and parts[0].isdigit() else None
    temp = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else None
    return {"gpu_util_pct": util, "temp_c": temp}


def parse_meminfo(raw: str) -> dict[str, Any]:
    vals: dict[str, int] = {}
    for line in raw.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        tokens = rest.strip().split()
        if tokens and tokens[0].isdigit():
            vals[key.strip()] = int(tokens[0])

    total_kb = vals.get("MemTotal", 0)
    avail_kb = vals.get("MemAvailable", 0)
    used_kb = max(total_kb - avail_kb, 0)
    pct = int(round((used_kb / total_kb) * 100)) if total_kb > 0 else 0
    return {
        "used_gb": round(used_kb / (1024 * 1024), 1),
        "total_gb": round(total_kb / (1024 * 1024), 1),
        "used_pct": pct,
    }


def read_meminfo() -> dict[str, Any]:
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            return parse_meminfo(fh.read())
    except OSError:
        return {"used_gb": 0.0, "total_gb": 0.0, "used_pct": 0}


def get_unscheduled_gpu_processes() -> list[dict[str, str]]:
    raw = run_cmd(
        ["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"]
    )
    if not raw:
        return []
    flagged: list[dict[str, str]] = []
    for line in raw.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2 or not parts[0].isdigit():
            continue
        pid = parts[0]
        proc_name = parts[1]
        try:
            with open(f"/proc/{pid}/cgroup", encoding="utf-8") as fh:
                cgroup_text = fh.read()
        except OSError:
            continue
        if "slurm" not in cgroup_text:
            flagged.append({"pid": pid, "name": proc_name})
    return flagged


def get_disk_summary(path: str = HOME_PATH) -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(path)
        total_gb = round(usage.total / (1024**3), 1)
        used_gb = round(usage.used / (1024**3), 1)
        used_pct = int(round((usage.used / usage.total) * 100)) if usage.total > 0 else 0
    except OSError:
        total_gb, used_gb, used_pct = 0.0, 0.0, 0
    return {
        "used_gb": used_gb,
        "total_gb": total_gb,
        "used_pct": used_pct,
        "warning": used_pct >= DISK_WARNING_PERCENT,
    }


def get_lab_student_usernames() -> set[str]:
    try:
        return set(grp.getgrnam(LAB_STUDENT_GROUP).gr_mem)
    except KeyError:
        return set()


def parse_repquota_output(raw: str, allowed_users: set[str] | None = None) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("***", "Block", "User", "-", "#")):
            continue
        parts = stripped.split()
        # Standard repquota columns: <user> <flags> <used_kb> <soft_kb> <hard_kb> ...
        if len(parts) < 5:
            continue
        user = parts[0]
        if allowed_users and user not in allowed_users:
            continue
        # Handle optional grace column shifts by locating numeric block fields
        if parts[1] in {"--", "+-", "-+", "++"} and parts[2].isdigit():
            used_kb = int(parts[2])
            hard_kb = int(parts[4]) if parts[4].isdigit() else 0
        else:
            continue
        used_gb = round(used_kb / (1024 * 1024), 1)
        limit_gb = round(hard_kb / (1024 * 1024)) if hard_kb > 0 else USER_QUOTA_HARD_GB
        entries.append({"user": user, "used_gb": used_gb, "limit_gb": limit_gb})
    entries.sort(key=lambda e: e["used_gb"], reverse=True)
    return entries


def get_user_storage() -> list[dict[str, Any]]:
    mount_target = run_cmd(["findmnt", "-n", "-o", "TARGET", "-T", HOME_PATH]) or "/"
    raw = run_cmd(["sudo", "-n", "/usr/sbin/repquota", "-u", mount_target])
    if not raw:
        return []
    students = get_lab_student_usernames()
    return parse_repquota_output(raw, allowed_users=students if students else None)


def collect_status() -> dict[str, Any]:
    # Note: %j (job name) is intentionally omitted to avoid exposing sensitive project titles.
    running_raw = run_cmd(["squeue", "-h", "-t", "R", "-o", "%u|%M|%L|%q"])
    pending_raw = run_cmd(["squeue", "-h", "-t", "PD", "-o", "%u|%q|%l"])
    gpu_raw = run_cmd(
        ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"]
    )
    return {
        "lab_name": LAB_NAME,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "running": parse_squeue_running(running_raw),
        "queue": parse_squeue_pending(pending_raw),
        "gpu": parse_nvidia_smi(gpu_raw),
        "memory": read_meminfo(),
        "disk": get_disk_summary(),
        "storage": get_user_storage(),
        "unscheduled_gpu": get_unscheduled_gpu_processes(),
    }


def render_bar(pct: int | None, width: int = 20) -> str:
    if pct is None:
        return "-" * width + "  n/a"
    clamped = max(0, min(100, pct))
    filled = int(round((clamped / 100) * width))
    return ("#" * filled) + ("." * (width - filled)) + f"  {clamped}%"


def render_html(status: dict[str, Any]) -> str:
    e = html.escape
    running = status.get("running")
    gpu_state = "Busy" if running else "Available"
    badge_cls = "busy" if running else "avail"

    gpu_util = status.get("gpu", {}).get("gpu_util_pct")
    gpu_temp = status.get("gpu", {}).get("temp_c")
    mem = status.get("memory", {})
    disk = status.get("disk", {})
    queue = status.get("queue", [])
    storage = status.get("storage", [])
    unscheduled = status.get("unscheduled_gpu", [])

    warnings_html = ""
    if disk.get("warning"):
        warnings_html += (
            f'<div class="warn">Disk usage high: {e(str(disk["used_gb"]))} / '
            f'{e(str(disk["total_gb"]))} GB ({e(str(disk["used_pct"]))}% &ge; {DISK_WARNING_PERCENT}%)</div>'
        )
    if unscheduled:
        procs = ", ".join(f'{e(p["name"])} (PID {e(p["pid"])})' for p in unscheduled)
        warnings_html += f'<div class="warn">Unscheduled GPU process outside Slurm: {procs}</div>'

    if running:
        active_rows = (
            f'<tr><th>Current user</th><td>{e(running["user"])} ({e(running["qos"])})</td></tr>'
            f'<tr><th>Elapsed</th><td>{e(running["elapsed"])}</td></tr>'
            f'<tr><th>Time remaining</th><td>{e(running["remaining"])}</td></tr>'
        )
    else:
        active_rows = '<tr><th>Current user</th><td>None — ready for `spark-interactive` or `sbatch`</td></tr>'

    if queue:
        queue_rows = "\n".join(
            f'<tr><td>{idx}. {e(q["user"])}</td><td>{e(q["qos"])}</td><td>{e(q["time_limit"])}</td></tr>'
            for idx, q in enumerate(queue, start=1)
        )
    else:
        queue_rows = '<tr><td colspan="3" class="muted">Queue is empty</td></tr>'

    if storage:
        storage_rows = "\n".join(
            f'<tr><td>{e(s["user"])}</td><td>{e(str(s["used_gb"]))} / {e(str(s["limit_gb"]))} GB</td></tr>'
            for s in storage
        )
    else:
        storage_rows = '<tr><td colspan="2" class="muted">Per-user quota info unavailable</td></tr>'

    temp_str = f"{gpu_temp}°C" if gpu_temp is not None else "n/a"
    mem_str = f'{render_bar(mem.get("used_pct"))} ({mem.get("used_gb", 0)} / {mem.get("total_gb", 0)} GB)'
    disk_str = f'{render_bar(disk.get("used_pct"))} ({disk.get("used_gb", 0)} / {disk.get("total_gb", 0)} GB)'

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta http-equiv="refresh" content="15">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{e(status.get("lab_name", LAB_NAME))} — DGX Spark</title>
  <style>
    body {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; max-width: 720px; margin: 2rem auto; padding: 0 1rem; background: #0f172a; color: #e2e8f0; }}
    h1 {{ font-size: 1.25rem; margin-bottom: 0.25rem; }}
    h2 {{ font-size: 1rem; margin-top: 1.75rem; border-bottom: 1px solid #334155; padding-bottom: 0.25rem; color: #94a3b8; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 0.5rem; }}
    th, td {{ text-align: left; padding: 0.35rem 0.25rem; vertical-align: top; }}
    th {{ width: 180px; color: #94a3b8; font-weight: normal; }}
    .badge {{ display: inline-block; padding: 0.15rem 0.5rem; border-radius: 4px; font-weight: bold; }}
    .avail {{ background: #14532d; color: #86efac; }}
    .busy {{ background: #7c2d12; color: #fdba74; }}
    .warn {{ background: #7f1d1d; color: #fecaca; padding: 0.6rem 0.75rem; border-radius: 6px; margin: 1rem 0; }}
    .muted {{ color: #64748b; }}
    .footer {{ margin-top: 2rem; font-size: 0.8rem; color: #64748b; }}
  </style>
</head>
<body>
  <h1>{e(status.get("lab_name", LAB_NAME))} — DGX Spark</h1>
  <div class="muted">Read-only status (refreshes every 15s)</div>
  {warnings_html}
  <table>
    <tr><th>GPU</th><td><span class="badge {badge_cls}">{gpu_state}</span></td></tr>
    {active_rows}
    <tr><th>GPU utilization</th><td>{e(render_bar(gpu_util))}</td></tr>
    <tr><th>Unified memory</th><td>{e(mem_str)}</td></tr>
    <tr><th>Temperature</th><td>{e(temp_str)}</td></tr>
    <tr><th>Total disk (/home)</th><td>{e(disk_str)}</td></tr>
  </table>

  <h2>Queue</h2>
  <table>
    {queue_rows}
  </table>

  <h2>Storage</h2>
  <table>
    {storage_rows}
  </table>

  <div class="footer">Updated: {e(status.get("updated_at", ""))}</div>
</body>
</html>
"""


class StatusCache:
    """Thread-safe TTL cache for DGX Spark status."""

    def __init__(self, ttl_seconds: int = CACHE_SECONDS) -> None:
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._cached_at = 0.0
        self._data: dict[str, Any] | None = None

    def get(self, collector=collect_status) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if self._data is not None and (now - self._cached_at) < self._ttl:
                return self._data
            self._data = collector()
            self._cached_at = now
            return self._data


CACHE = StatusCache(ttl_seconds=CACHE_SECONDS)


class StatusHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/status":
            body = json.dumps(CACHE.get(), indent=2).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path in {"/", "/index.html"}:
            body = render_html(CACHE.get()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def main() -> None:
    server = ThreadingHTTPServer((BIND_HOST, BIND_PORT), StatusHandler)
    print(f"Serving Gerych Lab DGX Spark status on http://{BIND_HOST}:{BIND_PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()

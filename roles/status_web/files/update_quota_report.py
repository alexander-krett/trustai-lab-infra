#!/usr/bin/env python3
"""Generate a sanitized, read-only per-user quota JSON snapshot for the web dashboard.

Intended to run as root via spark-quota-report.timer so the web service needs zero sudoers rules.
"""

from __future__ import annotations

import grp
import json
import os
import pwd
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

LAB_STUDENT_GROUP = os.environ.get("LAB_STUDENT_GROUP", "lab-students")
HOME_PATH = os.environ.get("HOME_PATH", "/home")
USER_QUOTA_HARD_GB = int(os.environ.get("USER_QUOTA_HARD_GB", "300"))
OUTPUT_PATH = Path(os.environ.get("QUOTA_REPORT_PATH", "/run/spark-status/quotas.json"))


def get_lab_student_usernames(group_name: str = LAB_STUDENT_GROUP) -> set[str]:
    """Return usernames belonging to the lab group via primary GID or supplementary membership."""
    try:
        group = grp.getgrnam(group_name)
    except KeyError:
        return set()
    members = set(group.gr_mem)
    for entry in pwd.getpwall():
        if entry.pw_gid == group.gr_gid:
            members.add(entry.pw_name)
    return members


def parse_repquota_output(raw: str, allowed_users: set[str], default_limit_gb: int = USER_QUOTA_HARD_GB) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if not allowed_users:
        return entries
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("***", "Block", "User", "-", "#")):
            continue
        parts = stripped.split()
        if len(parts) < 5:
            continue
        user = parts[0]
        if user not in allowed_users:
            continue
        if parts[1] in {"--", "+-", "-+", "++"} and parts[2].isdigit():
            used_kb = int(parts[2])
            hard_kb = int(parts[4]) if parts[4].isdigit() else 0
        else:
            continue
        used_gb = round(used_kb / (1024 * 1024), 1)
        limit_gb = round(hard_kb / (1024 * 1024)) if hard_kb > 0 else default_limit_gb
        entries.append({"user": user, "used_gb": used_gb, "limit_gb": limit_gb})
    entries.sort(key=lambda e: e["used_gb"], reverse=True)
    return entries


def parse_xfs_report_output(raw: str, allowed_users: set[str], default_limit_gb: int = USER_QUOTA_HARD_GB) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if not allowed_users:
        return entries
    for line in raw.splitlines():
        parts = line.split()
        # xfs_quota report -u -b -N: <user> <used_kb> <soft_kb> <hard_kb> ...
        if len(parts) < 4 or not parts[1].isdigit():
            continue
        user = parts[0]
        if user not in allowed_users:
            continue
        used_kb = int(parts[1])
        hard_kb = int(parts[3]) if parts[3].isdigit() else 0
        used_gb = round(used_kb / (1024 * 1024), 1)
        limit_gb = round(hard_kb / (1024 * 1024)) if hard_kb > 0 else default_limit_gb
        entries.append({"user": user, "used_gb": used_gb, "limit_gb": limit_gb})
    entries.sort(key=lambda e: e["used_gb"], reverse=True)
    return entries


def collect_quotas() -> dict[str, Any]:
    students = get_lab_student_usernames()
    findmnt = subprocess.run(
        ["findmnt", "-n", "-o", "FSTYPE,TARGET", "-T", HOME_PATH],
        capture_output=True,
        text=True,
        check=False,
    )
    fstype, target = ("ext4", "/")
    if findmnt.returncode == 0 and len(findmnt.stdout.split()) >= 2:
        fstype, target = findmnt.stdout.split()[:2]

    entries: list[dict[str, Any]] = []
    if fstype == "ext4":
        proc = subprocess.run(["/usr/sbin/repquota", "-u", target], capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            entries = parse_repquota_output(proc.stdout, students)
    elif fstype == "xfs":
        proc = subprocess.run(
            ["/usr/sbin/xfs_quota", "-c", "report -u -b -N", target],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            entries = parse_xfs_report_output(proc.stdout, students)

    return {
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "entries": entries,
    }


def write_atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".quotas.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def main() -> int:
    write_atomic_json(OUTPUT_PATH, collect_quotas())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

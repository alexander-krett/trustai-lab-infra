"""Unit tests for roles/status_web/files/spark_status_web.py."""

from __future__ import annotations

import time

import spark_status_web as sw


def test_parsers() -> None:
    running = sw.parse_squeue_running("jdoe|02:14:32|03:45:28|normal\n")
    assert running == {
        "user": "jdoe",
        "elapsed": "02:14:32",
        "remaining": "03:45:28",
        "qos": "normal",
    }
    assert sw.parse_squeue_running("") is None

    queue = sw.parse_squeue_pending("jsmith|interactive|02:00:00\nakrett|normal|06:00:00\n")
    assert len(queue) == 2
    assert queue[0]["user"] == "jsmith"
    assert queue[1]["qos"] == "normal"

    gpu = sw.parse_nvidia_smi("91, 68\n")
    assert gpu == {"gpu_util_pct": 91, "temp_c": 68}

    mem = sw.parse_meminfo("MemTotal:       131072000 kB\nMemAvailable:    34078720 kB\n")
    assert mem["total_gb"] == 125.0
    assert mem["used_pct"] == 74


def test_parse_repquota_filters_and_parses() -> None:
    sample = """
*** Report for user quotas on device /dev/nvme0n1p2
Block grace time: 7days; Inode grace time: 7days
                        Block limits                File limits
User            used    soft    hard  grace    used  soft  hard  grace
----------------------------------------------------------------------
root      -- 12000000       0       0           12000     0     0
jdoe      -- 192937984 283115520 314572800        5432     0     0
jsmith    --  96468992 283115520 314572800        2100     0     0
"""
    entries = sw.parse_repquota_output(sample, allowed_users={"jdoe", "jsmith"})
    assert len(entries) == 2
    assert entries[0] == {"user": "jdoe", "used_gb": 184.0, "limit_gb": 300}
    assert entries[1] == {"user": "jsmith", "used_gb": 92.0, "limit_gb": 300}


def test_render_html_escapes_and_shows_warnings() -> None:
    status = {
        "lab_name": "Gerych Lab",
        "updated_at": "2026-12-15 15:00:00 EST",
        "running": {
            "user": "<script>alert(1)</script>",
            "elapsed": "00:10:00",
            "remaining": "05:50:00",
            "qos": "normal",
        },
        "queue": [{"user": "jsmith", "qos": "interactive", "time_limit": "02:00:00"}],
        "gpu": {"gpu_util_pct": 91, "temp_c": 68},
        "memory": {"used_gb": 95.0, "total_gb": 128.0, "used_pct": 74},
        "disk": {"used_gb": 3200.0, "total_gb": 3670.0, "used_pct": 87, "warning": True},
        "storage": [{"user": "jdoe", "used_gb": 184.0, "limit_gb": 300}],
        "unscheduled_gpu": [{"pid": "12345", "name": "python3"}],
    }
    page = sw.render_html(status)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "Disk usage high" in page
    assert "Unscheduled GPU process outside Slurm: python3 (PID 12345)" in page


def test_status_cache_ttl() -> None:
    calls = 0

    def fake_collector() -> dict[str, int]:
        nonlocal calls
        calls += 1
        return {"calls": calls}

    cache = sw.StatusCache(ttl_seconds=1)
    assert cache.get(fake_collector)["calls"] == 1
    assert cache.get(fake_collector)["calls"] == 1
    time.sleep(1.05)
    assert cache.get(fake_collector)["calls"] == 2

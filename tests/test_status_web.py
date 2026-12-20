"""Unit tests for roles/status_web/files/spark_status_web.py and update_quota_report.py."""

from __future__ import annotations

import time
from pathlib import Path

import spark_status_web as sw
import update_quota_report as uqr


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


def test_parse_repquota_and_xfs_filters_and_parses() -> None:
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
    entries = uqr.parse_repquota_output(sample, allowed_users={"jdoe", "jsmith"})
    assert len(entries) == 2
    assert entries[0] == {"user": "jdoe", "used_gb": 184.0, "limit_gb": 300}
    assert entries[1] == {"user": "jsmith", "used_gb": 92.0, "limit_gb": 300}

    # Empty allowed_users must return empty rather than leaking system users
    assert uqr.parse_repquota_output(sample, allowed_users=set()) == []

    xfs_sample = """
root          12000000          0          0
jdoe         192937984  283115520  314572800
"""
    xfs_entries = uqr.parse_xfs_report_output(xfs_sample, allowed_users={"jdoe"})
    assert xfs_entries == [{"user": "jdoe", "used_gb": 184.0, "limit_gb": 300}]


def test_read_quota_report_atomic(tmp_path: Path) -> None:
    report_path = tmp_path / "quotas.json"
    uqr.write_atomic_json(report_path, {"entries": [{"user": "jdoe", "used_gb": 10.5, "limit_gb": 300}]})
    assert sw.read_quota_report(report_path) == [{"user": "jdoe", "used_gb": 10.5, "limit_gb": 300}]
    assert sw.read_quota_report(tmp_path / "missing.json") == []


def test_render_html_escapes_and_shows_warnings() -> None:
    status = {
        "lab_name": "Trustworthy AI Lab",
        "updated_at": "2026-12-15 15:00:00 EST",
        "slurm_ok": True,
        "running": {
            "user": "<script>alert(1)</script>",
            "elapsed": "00:10:00",
            "remaining": "05:50:00",
            "qos": "normal",
        },
        "queue": [{"user": "jsmith", "qos": "interactive", "time_limit": "02:00:00"}],
        "gpu": {"gpu_util_pct": 91, "temp_c": 68},
        "memory": {"used_gb": 95.0, "total_gb": 128.0, "used_pct": 74},
        "disk": {"used_gb": 3200.0, "total_gb": 3670.0, "used_pct": 87, "warning": True, "critical": True},
        "storage": [{"user": "jdoe", "used_gb": 184.0, "limit_gb": 300}],
        "unscheduled_gpu": [{"pid": "12345", "name": "python3"}],
    }
    page = sw.render_html(status)
    assert "<h1>Trustworthy AI Lab — DGX Spark</h1>" in page
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "CRITICAL: Disk usage at" in page
    assert "Unscheduled GPU process outside Slurm: python3 (PID 12345)" in page


def test_render_html_unknown_on_slurm_failure_and_75pct_warning() -> None:
    status = {
        "lab_name": "Trustworthy AI Lab",
        "updated_at": "2026-12-15 15:00:00 EST",
        "slurm_ok": False,
        "running": None,
        "queue": [],
        "gpu": {"gpu_util_pct": None, "temp_c": None},
        "memory": {"used_gb": 10.0, "total_gb": 128.0, "used_pct": 8},
        "disk": {"used_gb": 2800.0, "total_gb": 3670.0, "used_pct": 76, "warning": True, "critical": False},
        "storage": [],
        "unscheduled_gpu": [],
    }
    page = sw.render_html(status)
    assert ">Unknown<" in page
    assert ">Available<" not in page
    assert "Storage warning: Disk usage at" in page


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


def test_disk_summary_uses_root_and_matches_df(monkeypatch) -> None:
    from types import SimpleNamespace

    def disk_usage(path):
        assert path == "/"
        return SimpleNamespace(total=3789 << 30, used=44 << 30, free=3584 << 30)

    monkeypatch.setattr(sw.shutil, "disk_usage", disk_usage)
    disk = sw.get_disk_summary()
    assert disk["used_pct"] == 2
    page = sw.render_html({"disk": disk})
    assert "Total disk (/)" in page
    assert "2% (44 GiB / 3.7 TiB)" in page


def test_disk_alerts_and_unavailable(monkeypatch) -> None:
    from types import SimpleNamespace

    for used, warning, critical in [(74, False, False), (75, True, False), (85, True, True)]:
        usage = SimpleNamespace(total=110, used=used, free=100 - used)
        monkeypatch.setattr(sw.shutil, "disk_usage", lambda path: usage)
        disk = sw.get_disk_summary()
        assert disk["warning"] is warning
        assert disk["critical"] is critical

    def inaccessible(path):
        raise OSError

    monkeypatch.setattr(sw.shutil, "disk_usage", inaccessible)
    assert "Total disk (/)</th><td>Unavailable" in sw.render_html({"disk": sw.get_disk_summary()})


def test_status_subnet_access(monkeypatch):
    # Test the admission hook without opening a listener.
    def record_address(self, addr, handler):
        self.server_address = addr

    monkeypatch.setattr(sw.ThreadingHTTPServer, "__init__", record_address)
    server = sw.StatusServer("192.0.2.128/255.255.255.128", 8080)
    assert server.server_address == ("0.0.0.0", 8080)
    assert server.verify_request(None, ("127.0.0.1", 1234))
    assert server.verify_request(None, ("192.0.2.130", 1234))
    assert not server.verify_request(None, ("192.0.2.126", 1234))
    assert not server.verify_request(None, ("198.51.100.1", 1234))

    local = sw.StatusServer("", 8080)
    assert local.server_address == ("127.0.0.1", 8080)
    assert local.verify_request(None, ("127.0.0.1", 1234))
    assert not local.verify_request(None, ("192.0.2.130", 1234))


def test_status_rejects_invalid_or_unrestricted_subnets():
    import pytest

    for subnet in ("0.0.0.0/0", "not-a-network", "192.0.2.42/24", "::/0"):
        with pytest.raises(ValueError):
            sw.StatusServer(subnet, 0)

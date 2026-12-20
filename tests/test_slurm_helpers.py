"""Exercise the rendered Spark helpers without a Slurm installation."""

import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

TEMPLATES = Path(__file__).resolve().parents[1] / "roles/slurm/templates"


@pytest.fixture
def helpers(tmp_path, monkeypatch):
    env = Environment(loader=FileSystemLoader(TEMPLATES), undefined=StrictUndefined)
    config = yaml.safe_load((TEMPLATES.parents[2] / "inventory/group_vars/all/main.yml").read_text())
    for target, suffix, alias in [
        ("spark-interactive", "sh", "sinteractive"),
        ("spark-status", "py", "idle_gpus"),
    ]:
        script = tmp_path / target
        script.write_text(env.get_template(f"{target}.{suffix}.j2").render(
            lab_name=config["lab_name"],
            slurm_cluster_name="gerych-spark",
            slurm_interactive_default_time=config["slurm_interactive_default_time"],
            slurm_interactive_max_time=config["slurm_interactive_max_time"],
            slurm_allocatable_memory_mb=96000,
            ansible_facts={"processor_vcpus": 20},
        ))
        script.chmod(0o755)
        (tmp_path / alias).symlink_to(script)
    srun = tmp_path / "srun"
    srun.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    srun.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    return tmp_path


@pytest.mark.parametrize("command", ["sinteractive", "spark-interactive"])
def test_interactive(helpers, command):
    script = helpers / command
    for args, duration in [([], "02:00:00"), (["-t", "01:00:00"], "01:00:00"),
                           (["--time", "24:00:00"], "24:00:00")]:
        lines = subprocess.check_output([script, *args], text=True).splitlines()
        assert lines[1:] == [
            "--qos=interactive", "--gres=gpu:1", "--cpus-per-task=20",
            "--mem=96000M", f"--time={duration}", "--job-name=interactive",
            "--pty", "bash", "-l",
        ]
    for args in [["--help"], ["--bad"], ["-t"], ["--time", "--help"]]:
        result = subprocess.run([script, *args], capture_output=True, text=True)
        assert result.returncode == (0 if args == ["--help"] else 1)
        assert f"Usage: {command} " in result.stdout + result.stderr
        if args == ["--help"]:
            assert "default 02:00:00, max 24:00:00" in result.stdout
        assert "--pty" not in result.stdout


@pytest.mark.parametrize(("node", "running", "free", "state"), [
    ("up|idle", "", "1", "AVAILABLE"),
    ("up|idle", "alex|00:10|01:50|interactive", "0", "BUSY"),
    ("up|allocated", "", "0", "UNAVAILABLE"),
    ("up|drained", "", "0", "UNAVAILABLE"),
    ("up|idle*", "", "0", "UNAVAILABLE"),
    ("down|idle", "", "0", "UNAVAILABLE"),
    ("up|unknown", "", "UNKNOWN", "UNKNOWN"),
    ("", "", "UNKNOWN", "UNKNOWN"),
    (None, "", "UNKNOWN", "UNKNOWN"),
    ("up|idle", None, "UNKNOWN", "UNKNOWN"),
])
def test_status(helpers, monkeypatch, capsys, node, running, free, state):
    def mock_run(cmd, **kwargs):
        if cmd[0] == "squeue":
            output = running if "R" in cmd else "12|pat|normal|06:00|Priority"
        elif cmd[0] == "sinfo":
            output = node
        elif cmd[0] == "nvidia-smi":
            output = "0, 45" if cmd[1].startswith("--query-gpu=") else ""
        else:
            assert cmd[0] == "quota"
            output = "quota report"
        return subprocess.CompletedProcess(cmd, int(output is None), stdout=output or "")

    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setenv("USER", "student")
    for command in ["idle_gpus", "spark-status"]:
        script = helpers / command
        monkeypatch.setattr(sys, "argv", [str(script)])
        main = runpy.run_path(str(script))["main"]
        main.__globals__["read_mem_summary"] = lambda: "12 GB"
        assert main() == 0
        report = capsys.readouterr().out
        assert "pat" in report and "quota report" in report and "12 GB" in report
        if command == "idle_gpus":
            assert report.splitlines()[3].split() == ["Blackwell", "GB10", "1", free]
            assert f"GPU State      : {state}" in report
            if running:
                assert "alex" in report and "01:50" in report
        else:
            assert "Blackwell" not in report
            if running:
                assert "BUSY (alex, qos=interactive)" in report
                assert "Elapsed / Left : 00:10 elapsed, 01:50 remaining" in report

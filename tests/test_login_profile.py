"""Check the lab login message without connecting to the Spark."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml
from jinja2 import Template, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def profile(tmp_path):
    source = ROOT / "roles/base/templates/profile-gerych-lab.sh.j2"
    config = yaml.safe_load((ROOT / "inventory/group_vars/all/main.yml").read_text())
    script = tmp_path / "profile.sh"
    script.write_text(Template(source.read_text(), undefined=StrictUndefined).render(config))
    return script


def run_profile(profile, interactive=True, job_id="", user="student", sessions=""):
    command = """
        who() { printf '%s' "$SESSIONS"; }
        . "$1"
        printf 'GPU=%s' "$CUDA_VISIBLE_DEVICES"
    """
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-ic" if interactive else "-c", command, "bash", str(profile)],
        env=dict(os.environ, USER=user, SLURM_JOB_ID=job_id, SESSIONS=sessions, CUDA_VISIBLE_DEVICES="0"),
        capture_output=True, text=True, check=True,
    ).stdout


def test_login_message(profile):
    output = run_profile(profile, sessions="alex pts/0\nalex pts/1\nsam pts/2\n")
    assert "Logged-in users: 2" in output
    assert "Trustworthy AI Lab" in output
    assert "sinteractive -t 00:15:00" in output
    assert max(map(len, output.splitlines())) < 80
    assert output.endswith("GPU=")


def test_quiet_shells(profile):
    assert run_profile(profile, interactive=False) == "GPU="
    assert run_profile(profile, job_id="123") == "GPU=0"
    assert run_profile(profile, user="root") == "GPU=0"

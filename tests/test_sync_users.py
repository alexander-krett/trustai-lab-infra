"""Unit tests for scripts/sync_users.py."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import sync_users


@pytest.fixture(scope="module")
def valid_ed25519_key(tmp_path_factory: pytest.TempPathFactory) -> str:
    key_dir = tmp_path_factory.mktemp("ssh_keys")
    key_file = key_dir / "id_ed25519"
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key_file), "-C", "test@wpi.edu"],
        check=True,
        capture_output=True,
    )
    return key_file.with_suffix(".pub").read_text(encoding="utf-8").strip()


@pytest.fixture(scope="module")
def second_ed25519_key(tmp_path_factory: pytest.TempPathFactory) -> str:
    key_dir = tmp_path_factory.mktemp("ssh_keys_2")
    key_file = key_dir / "id_ed25519"
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key_file), "-C", "other@wpi.edu"],
        check=True,
        capture_output=True,
    )
    return key_file.with_suffix(".pub").read_text(encoding="utf-8").strip()


def test_normalize_sheet_url_preserves_gid() -> None:
    url = "https://docs.google.com/spreadsheets/d/abc123_XYZ/edit?usp=sharing#gid=42"
    assert (
        sync_users.normalize_sheet_url(url)
        == "https://docs.google.com/spreadsheets/d/abc123_XYZ/export?format=csv&gid=42"
    )


def test_validate_username_rejects_reserved() -> None:
    for bad in ["root", "ubuntu", "slurm", "systemd-journal", "BadCaps", "a"]:
        with pytest.raises(sync_users.SyncError):
            sync_users.validate_username(bad)
    assert sync_users.validate_username("jdoe_1") == "jdoe_1"


def test_validate_ssh_key_rejects_invalid_and_accepts_valid(valid_ed25519_key: str) -> None:
    assert sync_users.validate_ssh_key(valid_ed25519_key) == valid_ed25519_key

    with pytest.raises(sync_users.SyncError):
        sync_users.validate_ssh_key("ssh-ed25519 NOT_VALID_BASE64")

    with pytest.raises(sync_users.SyncError):
        sync_users.validate_ssh_key(f'command="id" {valid_ed25519_key}')

    with pytest.raises(sync_users.SyncError):
        sync_users.validate_ssh_key(f"{valid_ed25519_key}\n{valid_ed25519_key}")


def test_parse_sheet_rows_rejects_empty_and_missing_headers(valid_ed25519_key: str) -> None:
    with pytest.raises(sync_users.SyncError):
        sync_users.parse_sheet_rows("username,full_name,ssh_public_key,approved\n")

    with pytest.raises(sync_users.SyncError):
        sync_users.parse_sheet_rows("username,ssh_public_key\njdoe," + valid_ed25519_key + "\n")


def test_reconcile_users_deactivates_and_preserves_missing(
    valid_ed25519_key: str, second_ed25519_key: str
) -> None:
    existing = [
        {
            "username": "jdoe",
            "full_name": "Jane Doe",
            "ssh_keys": [valid_ed25519_key],
            "state": "present",
        },
        {
            "username": "alumni",
            "full_name": "Old Student",
            "ssh_keys": [valid_ed25519_key],
            "state": "present",
        },
    ]

    csv_text = (
        "username,full_name,ssh_public_key,approved\n"
        f"jdoe,Jane Doe,{second_ed25519_key},FALSE\n"
        f"newuser,New Student,{valid_ed25519_key},TRUE\n"
        f"pending,Pending Student,{valid_ed25519_key},FALSE\n"
    )
    sheet_rows = sync_users.parse_sheet_rows(csv_text)

    # Without --remove-missing, 'alumni' is preserved while 'jdoe' is deactivated (approved=FALSE)
    merged, changes = sync_users.reconcile_users(existing, sheet_rows, remove_missing=False)
    by_name = {u["username"]: u for u in merged}

    assert by_name["jdoe"]["state"] == "absent"
    assert by_name["jdoe"]["ssh_keys"] == []
    assert by_name["newuser"]["state"] == "present"
    assert by_name["alumni"]["state"] == "present"
    assert "pending" not in by_name
    assert any("[DEACTIVATE] jdoe" in c for c in changes)
    assert any("[ADD]        newuser" in c for c in changes)
    assert any("[PENDING]    pending" in c for c in changes)

    # With --remove-missing, 'alumni' becomes state=absent
    merged_rm, _ = sync_users.reconcile_users(existing, sheet_rows, remove_missing=True)
    by_name_rm = {u["username"]: u for u in merged_rm}
    assert by_name_rm["alumni"]["state"] == "absent"


def test_write_and_reload_users_yaml(tmp_path: Path, valid_ed25519_key: str) -> None:
    out = tmp_path / "users.yml"
    users = [
        {
            "username": "jdoe",
            "full_name": "Jane Doe",
            "ssh_keys": [valid_ed25519_key],
            "state": "present",
        }
    ]
    sync_users.write_users_yaml(out, users)
    reloaded = sync_users.load_existing_users(out)
    assert reloaded == users

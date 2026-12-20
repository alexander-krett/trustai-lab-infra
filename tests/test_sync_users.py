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


def test_parse_wpi_email_derives_username_and_rejects_bad() -> None:
    assert sync_users.parse_wpi_email("AKrett@WPI.EDU") == ("akrett@wpi.edu", "akrett")

    for bad in ["jdoe@gmail.com", "notanemail", "root@wpi.edu", "ubuntu@wpi.edu", "a@wpi.edu"]:
        with pytest.raises(sync_users.SyncError):
            sync_users.parse_wpi_email(bad)


def test_validate_ssh_key_rejects_invalid_and_accepts_valid(valid_ed25519_key: str) -> None:
    assert sync_users.validate_ssh_key(valid_ed25519_key) == valid_ed25519_key

    with pytest.raises(sync_users.SyncError):
        sync_users.validate_ssh_key("ssh-ed25519 NOT_VALID_BASE64")

    with pytest.raises(sync_users.SyncError):
        sync_users.validate_ssh_key(f'command="id" {valid_ed25519_key}')

    with pytest.raises(sync_users.SyncError):
        sync_users.validate_ssh_key(f"{valid_ed25519_key}\n{valid_ed25519_key}")


def test_parse_google_form_headers(valid_ed25519_key: str) -> None:
    rows = sync_users.parse_sheet_rows(
        "Timestamp,Name,WPI Email,SSH Public Key,Approved (True/False),Admin (True/False)\n"
        f"12/17/2026 12:28:19,John Smith,testing@wpi.edu,{valid_ed25519_key},TRUE,FALSE\n"
    )
    assert len(rows) == 1
    assert rows[0]["username"] == "testing"
    assert rows[0]["approved"] is True
    assert rows[0]["admin"] is False


@pytest.mark.parametrize(("flags", "approved", "admin"), [
    (",", True, False),
    ("  ,  ", True, False),
    (",FALSE", False, False),
    ("TRUE,", True, True),
    ("TRUE,FALSE", False, False),
])
def test_form_flag_defaults(valid_ed25519_key, flags, approved, admin):
    row, = sync_users.parse_sheet_rows(
        "Timestamp,Name,WPI Email,SSH Public Key,Admin (True/False),Approved (True/False)\n"
        f"12/17/2026,Jane Doe,jdoe@wpi.edu,{valid_ed25519_key},{flags}\n"
    )
    assert row["approved"] is approved
    assert row["admin"] is admin


def test_truncated_row_cannot_grant_access(valid_ed25519_key):
    with pytest.raises(sync_users.SyncError, match="missing approval"):
        sync_users.parse_sheet_rows(
            "name,wpi_email,ssh_key,admin,approved\n"
            f"Jane,jdoe@wpi.edu,{valid_ed25519_key},FALSE\n"
        )


def test_parse_sheet_rows_rejects_empty_missing_headers_and_bad_rows(valid_ed25519_key: str) -> None:
    # Header-only sheet
    with pytest.raises(sync_users.SyncError):
        sync_users.parse_sheet_rows("name,wpi_email,ssh_key,approved,admin\n")

    # Missing admin column
    with pytest.raises(sync_users.SyncError):
        sync_users.parse_sheet_rows(f"name,wpi_email,ssh_key,approved\nJane,jdoe@wpi.edu,{valid_ed25519_key},TRUE\n")

    # Empty name
    with pytest.raises(sync_users.SyncError):
        sync_users.parse_sheet_rows(
            f"name,wpi_email,ssh_key,approved,admin\n,jdoe@wpi.edu,{valid_ed25519_key},TRUE,FALSE\n"
        )

    # Non-WPI email
    with pytest.raises(sync_users.SyncError):
        sync_users.parse_sheet_rows(
            f"name,wpi_email,ssh_key,approved,admin\nJane,jdoe@mit.edu,{valid_ed25519_key},TRUE,FALSE\n"
        )


def test_reconcile_users_admin_grant_revoke_and_deactivation(
    valid_ed25519_key: str, second_ed25519_key: str
) -> None:
    existing = [
        {
            "username": "jdoe",
            "full_name": "Jane Doe",
            "email": "jdoe@wpi.edu",
            "ssh_keys": [valid_ed25519_key],
            "admin": True,
            "state": "present",
        },
        {
            "username": "alumni",
            "full_name": "Old Student",
            "email": "alumni@wpi.edu",
            "ssh_keys": [valid_ed25519_key],
            "admin": False,
            "state": "present",
        },
    ]

    csv_text = (
        "name,wpi_email,ssh_key,approved,admin\n"
        f"Jane Doe,jdoe@wpi.edu,{second_ed25519_key},FALSE,TRUE\n"
        f"Alex Krett,akrett@wpi.edu,{valid_ed25519_key},TRUE,TRUE\n"
        f"New Student,newuser@wpi.edu,{valid_ed25519_key},TRUE,FALSE\n"
        f"Pending Student,pending@wpi.edu,{valid_ed25519_key},FALSE,FALSE\n"
    )
    sheet_rows = sync_users.parse_sheet_rows(csv_text)

    merged, changes = sync_users.reconcile_users(existing, sheet_rows, remove_missing=False)
    by_name = {u["username"]: u for u in merged}

    # Deactivating jdoe forces admin=False and clears keys
    assert by_name["jdoe"]["state"] == "absent"
    assert by_name["jdoe"]["admin"] is False
    assert by_name["jdoe"]["ssh_keys"] == []

    # Admin and normal student
    assert by_name["akrett"]["state"] == "present"
    assert by_name["akrett"]["admin"] is True
    assert by_name["newuser"]["state"] == "present"
    assert by_name["newuser"]["admin"] is False

    # Missing user preserved unless --remove-missing
    assert by_name["alumni"]["state"] == "present"
    assert "pending" not in by_name
    assert any("[ADD ADMIN] akrett" in c for c in changes)
    assert any("[DEACTIVATE]  jdoe" in c for c in changes)

    merged_rm, _ = sync_users.reconcile_users(existing, sheet_rows, remove_missing=True)
    by_name_rm = {u["username"]: u for u in merged_rm}
    assert by_name_rm["alumni"]["state"] == "absent"
    assert by_name_rm["alumni"]["admin"] is False


def test_write_and_reload_users_yaml(tmp_path: Path, valid_ed25519_key: str) -> None:
    out = tmp_path / "users.yml"
    users = [
        {
            "username": "akrett",
            "full_name": "Alex Krett",
            "email": "akrett@wpi.edu",
            "ssh_keys": [valid_ed25519_key],
            "admin": True,
            "state": "present",
        }
    ]
    sync_users.write_users_yaml(out, users)
    output = out.read_text(encoding="utf-8")
    assert "\nlab_users:\n  - username:" in output
    assert "\n    ssh_keys:\n      - " in output
    reloaded = sync_users.load_existing_users(out)
    assert reloaded == users


def test_roster_includes_all_access_states(capsys):
    users = [
        {"username": "zoe", "state": "absent", "admin": False},
        {"username": "alex", "full_name": "Alex Lee", "admin": True},
        {"username": "sam", "full_name": "Sam Smith", "admin": False},
    ]
    sheet = [users[0], users[1], {"username": "pat", "full_name": "Pat Jones"}]
    sync_users.print_roster(users, sheet)
    output = " ".join(capsys.readouterr().out.split())
    assert "alex Admin Alex Lee pat Pending Pat Jones sam Student Sam Smith (missing from sheet) zoe Disabled" in output
    assert "Total: 4 | Admin: 1 | Student: 1 | Disabled: 1 | Pending: 1" in output


def test_sync_prints_unchanged_roster(tmp_path, valid_ed25519_key, monkeypatch, capsys):
    csv_text = (
        "name,wpi_email,ssh_key,approved,admin\n"
        f"Jane Doe,jdoe@wpi.edu,{valid_ed25519_key},,\n"
    )
    monkeypatch.setattr(sync_users, "fetch_csv_text", lambda url: csv_text)
    args = ["--sheet-url", "mock", "--output", str(tmp_path / "users.yml")]
    for flags in [[], ["--dry-run"], []]:
        assert sync_users.main(args + flags) == 0
        output = capsys.readouterr().out
        assert "jdoe Student Jane Doe" in " ".join(output.split())
        assert valid_ed25519_key not in output
        assert ("Dry run complete" in output) == bool(flags)
    assert "No user changes detected." in output


@pytest.mark.parametrize(("flags", "approved", "admin"), [
    ("TRUE,FALSE", True, True),
    ("FALSE,FALSE", True, False),
    (",", True, False),
    ("TRUE,", True, True),
    ("FALSE,TRUE", False, False),
    ("TRUE,TRUE", False, False),
])
def test_disable_account_form(valid_ed25519_key, flags, approved, admin):
    row, = sync_users.parse_sheet_rows(
        "Timestamp,Name,WPI Email,SSH Public Key,Admin (Default False),Disable Account (Default False)\n"
        f"12/17/2026,Jane Doe,jdoe@wpi.edu,{valid_ed25519_key},{flags}\n"
    )
    assert row["approved"] is approved
    assert row["admin"] is admin


@pytest.mark.parametrize(("columns", "flags", "error"), [
    ("admin,disable_account", "TRUE", "missing disable account"),
    ("admin,disable_account", "FALSE,maybe", "invalid disable account"),
    ("admin,disable_account,approved", "FALSE,TRUE,TRUE", "not both"),
])
def test_reject_ambiguous_access(valid_ed25519_key, columns, flags, error):
    with pytest.raises(sync_users.SyncError, match=error):
        sync_users.parse_sheet_rows(
            f"name,wpi_email,ssh_key,{columns}\n"
            f"Jane,jdoe@wpi.edu,{valid_ed25519_key},{flags}\n"
        )

#!/usr/bin/env python3
"""Sync lab user definitions from a Google Sheet CSV export into Ansible users.yml.

Expected columns (case-insensitive):
    Name, WPI Email, SSH Public Key, Admin (Default False), Disable Account (Default False)

Usage:
    python scripts/sync_users.py --sheet-url "$GSHEET_URL"
    python scripts/sync_users.py --sheet-url "$GSHEET_URL" --dry-run
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import yaml

USERNAME_RE = re.compile(r"^[a-z][a-z0-9_-]{1,20}$")
ALLOWED_KEY_TYPES = {
    "ssh-ed25519",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "ssh-rsa",
}
RESERVED_USERNAMES = {
    "root",
    "ubuntu",
    "admin",
    "administrator",
    "slurm",
    "munge",
    "mysql",
    "mariadb",
    "nobody",
    "nogroup",
    "daemon",
    "sync",
    "sys",
    "bin",
    "man",
    "mail",
    "news",
    "www-data",
    "backup",
    "sshd",
    "messagebus",
    "syslog",
    "sparkstatus",
    "nvidia",
    "dgx",
    "gdm",
    "lightdm",
}
RESERVED_PREFIXES = ("systemd-", "nvidia", "dgx", "_")
TRUTHY_VALUES = {"true", "yes", "1", "y", "approved", "admin"}
FALSY_VALUES = {"false", "no", "0", "n", "", "not approved", "not admin"}

DEFAULT_OUTPUT_PATH = Path("inventory/group_vars/all/users.yml")


class SyncError(Exception):
    """Raised when the sheet export or its contents fail validation."""


class IndentedSafeDumper(yaml.SafeDumper):
    """Indent block sequences beneath their mapping keys."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        super().increase_indent(flow, indentless=False)


def normalize_sheet_url(url: str) -> str:
    """Convert a Google Sheets /edit URL into a CSV export URL."""
    url = url.strip()
    if not url:
        raise SyncError("Google Sheet URL is empty.")

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise SyncError(f"Unsupported URL scheme: {parsed.scheme!r}")

    if "docs.google.com" in parsed.netloc and "/spreadsheets/d/" in parsed.path:
        match = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", parsed.path)
        if not match:
            raise SyncError("Could not extract Google Sheet ID from URL.")
        sheet_id = match.group(1)
        query_params = urllib.parse.parse_qs(parsed.query)
        gid = query_params.get("gid", [None])[0]
        if not gid and parsed.fragment:
            frag_params = urllib.parse.parse_qs(parsed.fragment)
            gid = frag_params.get("gid", [None])[0]

        export_url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv"
        if gid and gid.isdigit():
            export_url += f"&gid={gid}"
        return export_url

    return url


def fetch_csv_text(url: str, timeout: int = 15) -> str:
    """Download CSV text from a URL and verify it is not an HTML error/login page."""
    export_url = normalize_sheet_url(url)
    req = urllib.request.Request(
        export_url,
        headers={"User-Agent": "gerych-lab-infra-sync/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_type = resp.headers.get("Content-Type", "").lower()
            raw = resp.read()
    except urllib.error.URLError as exc:
        raise SyncError(f"Failed to download Google Sheet: {exc}") from exc

    text = raw.decode("utf-8-sig", errors="replace").strip()
    if not text:
        raise SyncError("Downloaded Google Sheet CSV is empty.")

    lowered = text[:512].lower()
    if "text/html" in content_type or lowered.startswith("<!doctype html") or "<html" in lowered:
        raise SyncError(
            "Google Sheet returned HTML instead of CSV (check that the sheet link is valid and readable)."
        )
    return text


def validate_username(username: str) -> str:
    """Validate and normalize a Linux username."""
    clean = username.strip()
    if not USERNAME_RE.match(clean):
        raise SyncError(
            f"Invalid username {username!r}: must match ^[a-z][a-z0-9_-]{{1,20}}$."
        )
    if clean in RESERVED_USERNAMES or clean.startswith(RESERVED_PREFIXES):
        raise SyncError(f"Reserved system username cannot be used: {clean!r}")
    return clean


def parse_wpi_email(raw_email: str) -> tuple[str, str]:
    """Validate a @wpi.edu email and derive its Linux username."""
    email = raw_email.strip().lower()
    if "@" not in email:
        raise SyncError(f"Invalid WPI email {raw_email!r}: missing '@'.")
    local_part, domain = email.split("@", 1)
    if domain != "wpi.edu":
        raise SyncError(f"Email {raw_email!r} must end with '@wpi.edu'.")
    username = validate_username(local_part)
    return email, username


def validate_ssh_key(raw_key: str) -> str:
    """Validate an SSH public key in format and via `ssh-keygen -lf`."""
    key = raw_key.strip()
    if not key or "\n" in key or "\r" in key:
        raise SyncError("SSH public key must be a single non-empty line.")

    parts = key.split()
    if len(parts) < 2:
        raise SyncError(f"Malformed SSH public key: {key[:40]!r}")

    key_type = parts[0]
    if key_type not in ALLOWED_KEY_TYPES:
        raise SyncError(
            f"Unsupported SSH key type {key_type!r}. Allowed: {', '.join(sorted(ALLOWED_KEY_TYPES))}"
        )

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=True) as tmp:
        tmp.write(key + "\n")
        tmp.flush()
        proc = subprocess.run(
            ["ssh-keygen", "-lf", tmp.name],
            capture_output=True,
            text=True,
            check=False,
        )

    if proc.returncode != 0:
        err = proc.stderr.strip() or proc.stdout.strip() or "unknown ssh-keygen error"
        raise SyncError(f"ssh-keygen rejected SSH key: {err}")

    if key_type == "ssh-rsa":
        try:
            bits = int(proc.stdout.strip().split()[0])
        except (ValueError, IndexError) as exc:
            raise SyncError(f"Could not parse RSA key bit length: {proc.stdout!r}") from exc
        if bits < 2048:
            raise SyncError(f"RSA key strength {bits} bits is below minimum 2048 bits.")

    return key


def parse_bool_flag(raw_value: str, field_name: str, row_num: int, username: str) -> bool:
    val = raw_value.strip().lower()
    if val in TRUTHY_VALUES:
        return True
    if val in FALSY_VALUES:
        return False
    raise SyncError(
        f"Row {row_num} ({username}): invalid {field_name} value {raw_value!r}; expected TRUE or FALSE."
    )


def _pick_col(header_map: dict[str, str], candidates: tuple[str, ...]) -> str | None:
    for c in candidates:
        if c in header_map:
            return header_map[c]
    return None


def parse_sheet_rows(csv_text: str) -> list[dict[str, Any]]:
    """Parse and validate CSV rows from the lab sign-up sheet."""
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        raise SyncError("CSV export has no header row.")

    header_map = {h.strip().lower(): h for h in reader.fieldnames if h is not None}

    name_col = _pick_col(header_map, ("name", "full_name", "full name"))
    email_col = _pick_col(header_map, ("wpi_email", "wpi email", "email"))
    key_col = _pick_col(header_map, ("ssh_key", "ssh key", "ssh_public_key", "ssh public key"))
    approved_col = _pick_col(header_map, ("approved", "approved/not approved", "approved (true/false)"))
    disable_col = _pick_col(header_map, ("disable account (default false)", "disable account", "disable_account"))
    admin_col = _pick_col(header_map, ("admin (default false)", "admin", "admin/not admin", "admin (true/false)"))
    if approved_col and disable_col:
        raise SyncError("Use either Disable Account or legacy Approved, not both.")
    access_col = disable_col or approved_col

    missing: list[str] = []
    if not name_col:
        missing.append("name")
    if not email_col:
        missing.append("wpi_email")
    if not key_col:
        missing.append("ssh_key")
    if not access_col:
        missing.append("disable account (or legacy approved)")
    if not admin_col:
        missing.append("admin")
    if missing:
        raise SyncError(
            f"CSV missing required column(s): {', '.join(missing)}. "
            f"Found: {', '.join(sorted(header_map))}"
        )

    rows: list[dict[str, Any]] = []
    seen_usernames: set[str] = set()

    for line_num, raw_row in enumerate(reader, start=2):
        if not any((v or "").strip() for v in raw_row.values()):
            continue

        full_name = (raw_row.get(name_col) or "").strip()
        email_raw = (raw_row.get(email_col) or "").strip()
        key_raw = (raw_row.get(key_col) or "").strip()
        # A truncated row must never default to an enabled account.
        if raw_row[access_col] is None or raw_row[admin_col] is None:
            field = "disable account" if disable_col else "approval"
            raise SyncError(f"Row {line_num}: missing {field} or admin cell.")
        access_raw = raw_row[access_col].strip()
        admin_raw = raw_row[admin_col].strip() or "FALSE"

        try:
            wpi_email, username = parse_wpi_email(email_raw)
        except SyncError as exc:
            raise SyncError(f"Row {line_num}: {exc}") from exc

        if not full_name:
            raise SyncError(f"Row {line_num} ({username}): name is required.")

        if username in seen_usernames:
            raise SyncError(f"Row {line_num}: duplicate user {username!r} ({wpi_email}) in sheet.")
        seen_usernames.add(username)

        if disable_col:
            approved = not parse_bool_flag(access_raw, "disable account", line_num, username)
        else:
            approved = parse_bool_flag(access_raw or "TRUE", "approved", line_num, username)
        admin = parse_bool_flag(admin_raw, "admin", line_num, username)

        try:
            ssh_key = validate_ssh_key(key_raw)
        except SyncError as exc:
            raise SyncError(f"Row {line_num} ({username}): {exc}") from exc

        rows.append(
            {
                "username": username,
                "full_name": full_name,
                "email": wpi_email,
                "ssh_keys": [ssh_key],
                "approved": approved,
                "admin": admin and approved,
            }
        )

    if not rows:
        raise SyncError("Google Sheet contained headers but zero user rows; aborting to protect inventory.")

    return rows


def load_existing_users(path: Path) -> list[dict[str, Any]]:
    """Load existing lab_users list from users.yml."""
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    users = data.get("lab_users", [])
    if not isinstance(users, list):
        raise SyncError(f"Expected 'lab_users' list in {path}.")
    return users


def reconcile_users(
    existing_users: list[dict[str, Any]],
    sheet_rows: list[dict[str, Any]],
    remove_missing: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Merge sheet rows with existing inventory, producing new state and human-readable diff lines."""
    existing_by_name = {u["username"]: u for u in existing_users if "username" in u}
    sheet_by_name = {r["username"]: r for r in sheet_rows}

    result: list[dict[str, Any]] = []
    changes: list[str] = []

    for row in sorted(sheet_rows, key=lambda r: r["username"]):
        uname = row["username"]
        prev = existing_by_name.get(uname)

        if row["approved"]:
            entry = {
                "username": uname,
                "full_name": row["full_name"],
                "email": row["email"],
                "ssh_keys": row["ssh_keys"],
                "admin": row["admin"],
                "state": "present",
            }
            result.append(entry)

            if prev is None:
                tag = "[ADD ADMIN]" if row["admin"] else "[ADD]      "
                changes.append(f"{tag} {uname} ({row['full_name']}, {row['email']})")
            else:
                if prev.get("state") == "absent":
                    changes.append(f"[REACTIVATE]  {uname} (account enabled)")
                if not prev.get("admin", False) and row["admin"]:
                    changes.append(f"[GRANT ADMIN] {uname} (passwordless sudo enabled)")
                elif prev.get("admin", False) and not row["admin"]:
                    changes.append(f"[REVOKE ADMIN]{uname} (sudo removed)")
                if prev.get("ssh_keys") != row["ssh_keys"]:
                    changes.append(f"[KEY CHANGE]  {uname} (SSH public key replaced)")
                if prev.get("full_name") != row["full_name"] and prev.get("state") == "present":
                    changes.append(f"[UPDATE]      {uname} (name updated)")
        else:
            if prev is not None:
                entry = {
                    "username": uname,
                    "full_name": row["full_name"],
                    "email": row["email"],
                    "ssh_keys": [],
                    "admin": False,
                    "state": "absent",
                }
                result.append(entry)
                if prev.get("state", "present") != "absent":
                    changes.append(f"[DEACTIVATE]  {uname} (SSH/sudo disabled, /home preserved)")
            else:
                changes.append(f"[PENDING]     {uname} (account disabled, skipped)")

    for uname, prev in sorted(existing_by_name.items()):
        if uname in sheet_by_name:
            continue
        if remove_missing:
            result.append(
                {
                    "username": uname,
                    "full_name": prev.get("full_name", uname),
                    "email": prev.get("email", f"{uname}@wpi.edu"),
                    "ssh_keys": [],
                    "admin": False,
                    "state": "absent",
                }
            )
            if prev.get("state", "present") != "absent":
                changes.append(f"[DEACTIVATE]  {uname} (missing from sheet + --remove-missing)")
        else:
            result.append(prev)
            if prev.get("state", "present") == "present":
                changes.append(
                    f"[KEEP]        {uname} (missing from sheet; pass --remove-missing to deactivate)"
                )

    result.sort(key=lambda u: u["username"])
    return result, changes


def print_roster(users: list[dict[str, Any]], sheet_rows: list[dict[str, Any]]) -> None:
    """Show intended access, including pending applicants omitted from inventory."""
    inventory = {user["username"]: user for user in users}
    sheet = {row["username"]: row for row in sheet_rows}
    names = sorted(inventory.keys() | sheet.keys())
    width = max([len("Username"), *map(len, names)])
    counts = {"Admin": 0, "Student": 0, "Disabled": 0, "Pending": 0}

    print("\nPlanned roster (after make apply)")
    print(f"  {'Username':<{width}}  {'Access':<8}  Name")
    for name in names:
        user = inventory.get(name)
        if user is None:
            user = sheet[name]
            access = "Pending"
        elif user.get("state") == "absent":
            access = "Disabled"
        else:
            access = "Admin" if user.get("admin") else "Student"
        counts[access] += 1
        full_name = " ".join(user.get("full_name", name).split())
        note = " (missing from sheet)" if name not in sheet else ""
        print(f"  {name:<{width}}  {access:<8}  {full_name}{note}")

    totals = " | ".join(f"{label}: {count}" for label, count in counts.items())
    print(f"Total: {len(names)} | {totals}")


def write_users_yaml(path: Path, users: list[dict[str, Any]]) -> None:
    """Write validated users list to Ansible group_vars YAML."""
    header = (
        "---\n"
        "# Managed by scripts/sync_users.py (run `make sync-users`).\n"
        "# Do not store raw passwords here; SSH public keys only.\n"
    )
    payload = yaml.dump(
        {"lab_users": users}, Dumper=IndentedSafeDumper, sort_keys=False, default_flow_style=False
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header + payload, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync lab users from a Google Sheet CSV export.")
    parser.add_argument("--sheet-url", required=True, help="Google Sheet URL or CSV export URL")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output Ansible YAML file (default: {DEFAULT_OUTPUT_PATH})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and print changes without writing output file",
    )
    parser.add_argument(
        "--remove-missing",
        action="store_true",
        help="Deactivate users present in users.yml but missing from the sheet",
    )
    args = parser.parse_args(argv)

    try:
        csv_text = fetch_csv_text(args.sheet_url)
        sheet_rows = parse_sheet_rows(csv_text)
        existing_users = load_existing_users(args.output)
        new_users, changes = reconcile_users(
            existing_users, sheet_rows, remove_missing=args.remove_missing
        )
    except SyncError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if changes:
        print("User sync summary:")
        for line in changes:
            print(f"  {line}")
    else:
        print("No user changes detected.")

    print_roster(new_users, sheet_rows)

    if args.dry_run:
        print(f"\nDry run complete; {args.output} was not modified.")
        return 0

    write_users_yaml(args.output, new_users)
    print(f"\nUpdated {args.output} ({len(new_users)} user record(s)).")
    print("Next steps: run `make check` then `make apply`.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

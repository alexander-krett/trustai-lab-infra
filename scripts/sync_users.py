#!/usr/bin/env python3
"""Sync lab user definitions from a Google Sheet CSV export into Ansible users.yml.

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
TRUTHY_VALUES = {"true", "yes", "1", "y"}
FALSY_VALUES = {"false", "no", "0", "n", ""}

DEFAULT_OUTPUT_PATH = Path("inventory/group_vars/all/users.yml")


class SyncError(Exception):
    """Raised when the sheet export or its contents fail validation."""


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

    # Validate key cryptographically using ssh-keygen -lf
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

    # Require >= 2048 bits for RSA keys
    if key_type == "ssh-rsa":
        try:
            bits = int(proc.stdout.strip().split()[0])
        except (ValueError, IndexError) as exc:
            raise SyncError(f"Could not parse RSA key bit length: {proc.stdout!r}") from exc
        if bits < 2048:
            raise SyncError(f"RSA key strength {bits} bits is below minimum 2048 bits.")

    return key


def parse_sheet_rows(csv_text: str) -> list[dict[str, Any]]:
    """Parse and validate CSV rows from the lab sign-up sheet."""
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        raise SyncError("CSV export has no header row.")

    header_map = {h.strip().lower(): h for h in reader.fieldnames if h is not None}
    required_cols = {"username", "ssh_public_key", "approved"}
    missing_cols = required_cols - set(header_map)
    if missing_cols:
        raise SyncError(
            f"CSV missing required column(s): {', '.join(sorted(missing_cols))}. "
            f"Found: {', '.join(sorted(header_map))}"
        )

    rows: list[dict[str, Any]] = []
    seen_usernames: set[str] = set()

    for line_num, raw_row in enumerate(reader, start=2):
        # Skip completely blank rows
        if not any((v or "").strip() for v in raw_row.values()):
            continue

        username_raw = (raw_row.get(header_map["username"]) or "").strip()
        full_name = (raw_row.get(header_map.get("full_name", ""), "") or "").strip()
        key_raw = (raw_row.get(header_map["ssh_public_key"]) or "").strip()
        approved_raw = (raw_row.get(header_map["approved"]) or "").strip().lower()

        try:
            username = validate_username(username_raw)
        except SyncError as exc:
            raise SyncError(f"Row {line_num}: {exc}") from exc

        if username in seen_usernames:
            raise SyncError(f"Row {line_num}: duplicate username {username!r} in sheet.")
        seen_usernames.add(username)

        if approved_raw in TRUTHY_VALUES:
            approved = True
        elif approved_raw in FALSY_VALUES:
            approved = False
        else:
            raise SyncError(
                f"Row {line_num} ({username}): invalid approved value {approved_raw!r}; expected TRUE or FALSE."
            )

        try:
            ssh_key = validate_ssh_key(key_raw)
        except SyncError as exc:
            raise SyncError(f"Row {line_num} ({username}): {exc}") from exc

        rows.append(
            {
                "username": username,
                "full_name": full_name or username,
                "ssh_keys": [ssh_key],
                "approved": approved,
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
                "ssh_keys": row["ssh_keys"],
                "state": "present",
            }
            result.append(entry)

            if prev is None:
                changes.append(f"[ADD]        {uname} ({row['full_name']})")
            else:
                if prev.get("state") == "absent":
                    changes.append(f"[REACTIVATE] {uname} (approved=TRUE)")
                if prev.get("ssh_keys") != row["ssh_keys"]:
                    changes.append(f"[KEY CHANGE] {uname} (SSH public key replaced)")
                if prev.get("full_name") != row["full_name"] and prev.get("state") == "present":
                    changes.append(f"[UPDATE]     {uname} (full_name updated)")
        else:
            if prev is not None:
                # Existing user whose approval was set to FALSE -> explicitly deactivate in Ansible
                entry = {
                    "username": uname,
                    "full_name": row["full_name"],
                    "ssh_keys": [],
                    "state": "absent",
                }
                result.append(entry)
                if prev.get("state", "present") != "absent":
                    changes.append(f"[DEACTIVATE] {uname} (approved=FALSE -> SSH disabled, /home preserved)")
            else:
                changes.append(f"[PENDING]    {uname} (approved=FALSE, skipped)")

    # Handle users previously in users.yml who are no longer present in the sheet
    for uname, prev in sorted(existing_by_name.items()):
        if uname in sheet_by_name:
            continue
        if remove_missing:
            result.append(
                {
                    "username": uname,
                    "full_name": prev.get("full_name", uname),
                    "ssh_keys": [],
                    "state": "absent",
                }
            )
            if prev.get("state", "present") != "absent":
                changes.append(f"[DEACTIVATE] {uname} (missing from sheet + --remove-missing)")
        else:
            result.append(prev)
            if prev.get("state", "present") == "present":
                changes.append(
                    f"[KEEP]       {uname} (missing from sheet; pass --remove-missing to deactivate)"
                )

    result.sort(key=lambda u: u["username"])
    return result, changes


def write_users_yaml(path: Path, users: list[dict[str, Any]]) -> None:
    """Write validated users list to Ansible group_vars YAML."""
    header = (
        "---\n"
        "# Managed by scripts/sync_users.py (run `make sync-users`).\n"
        "# Do not store raw passwords here; SSH public keys only.\n"
    )
    payload = yaml.safe_dump({"lab_users": users}, sort_keys=False, default_flow_style=False)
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

    if args.dry_run:
        print(f"\nDry run complete; {args.output} was not modified.")
        return 0

    write_users_yaml(args.output, new_users)
    print(f"\nUpdated {args.output} ({len(new_users)} user record(s)).")
    print("Next steps: run `make check` then `make apply`.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

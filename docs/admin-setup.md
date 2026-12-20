# Administrator Setup & Maintenance Guide

This guide is written so a new graduate student inheriting the **Trustworthy AI Lab DGX Spark** can understand and maintain the server in an afternoon.

## 1. Prerequisites on Your Laptop

Install `uv` and Ansible (`ansible-playbook`, `ansible-lint`), then install repo dependencies:

```bash
uv sync
make galaxy
```

## 2. Google Sheet Setup (Student Onboarding)

Use a private Google Sheet. Limit editing to trusted lab admins. If a Google Form collects responses, keep both access checkboxes under admin control in the sheet. The sync matches headers in any order and ignores the form timestamp.

| Name | WPI Email | SSH Public Key | Admin (Default False) | Disable Account (Default False) |
|---|---|---|---|---|
| Example Admin | example-admin@wpi.edu | ssh-ed25519 AAAA... example-admin@wpi.edu | TRUE | FALSE |
| Jane Doe | jdoe@wpi.edu | ssh-ed25519 AAAA... jdoe@wpi.edu | FALSE | FALSE |
| John Smith | jsmith@wpi.edu | ssh-ed25519 AAAA... jsmith@wpi.edu | FALSE | TRUE |

- All five columns are required. Only the two checkboxes may be blank. Both default to false, so a new response grants student access on apply. Verify each applicant and key first. The email local part becomes the Linux username.
- **Admin** grants membership in the sudo group and passwordless sudo via `/etc/sudoers.d/lab-admins` on apply.
- **Disable Account** overrides Admin. Sync skips new disabled applicants and marks existing accounts `state: absent`. Applying locks those accounts, removes sudo and SSH keys, cancels jobs and login sessions, and removes Slurm associations while preserving `/home/<user>`. Check the Admin flag before reactivating an account.
- Legacy sheets may use `Approved` instead of `Disable Account`. Blank or true means enabled. To migrate, invert the values when replacing the column. Sync rejects sheets containing both columns.
- **Safety guards:** Empty/HTML sheet exports are rejected, non-`@wpi.edu` emails are rejected, SSH keys are validated with `ssh-keygen -lf`, system/reserved usernames are blocked, and Ansible refuses to deactivate `ansible_user` or touch pre-existing unmanaged non-admin accounts.
- **Manual execution only:** There is no cron job; changes are only pulled and applied when you run `make sync-users` and `make apply`.

**Preserve the local roster when switching admin machines.** Sync uses the previous `inventory/group_vars/all/users.yml` to identify previously managed users. A fresh checkout skips disabled rows, so it can miss pending deactivations. Transfer the previous roster securely before syncing an existing deployment. Git ignores this file.

Copy `.env.example` to `.env` and set `GSHEET_URL` for `make sync-users`. Set `SPARK_HOST` to the Spark DNS hostname or IP address and `ANSIBLE_USER` to your SSH username for `make check` and `make apply`. Set `ANSIBLE_SSH_KEY` if you use a non-default SSH private key.

```bash
cp .env.example .env
```

`make check` and `make apply` automatically check whether `ANSIBLE_USER` has passwordless `sudo` on the DGX Spark and pass `--ask-become-pass` to prompt for a sudo password when needed.

## 3. Network, SSH, and Firewall Safety

1. **Use Wired Ethernet:** Plug the DGX Spark's 10GbE port into the lab jack and ask WPI IT for a static DHCP reservation or DNS name, then update `SPARK_HOST` in `.env`.
2. **Firewall (`UFW`):** `manage_firewall` defaults to `false` in `inventory/group_vars/all/main.yml`. Before setting `manage_firewall: true`, confirm exact WPI campus and VPN CIDR ranges with IT and populate `allowed_cidrs`.
3. **Avoid Lockout:** Always keep one working admin SSH session open while running `make apply` for the first time, and verify a second SSH login succeeds before closing the first.

### Dashboard access

The page and `/api/status` serve plain HTTP without a login. Anyone on the allowed network can see usernames, queue activity and per-user storage. The API also includes unscheduled GPU process names and IDs. Before applying, check the default interface with `ip -4 route` on the Spark. A campus subnet may include people outside the lab.

Ansible sets `status_web_subnet` from the default IPv4 network and netmask at deployment. Override it in `inventory/group_vars/all/main.yml` with a narrower network such as `192.0.2.128/25` (example only), or set it to `""` for loopback only. Reapply after a network change. With a subnet configured, the server listens on all IPv4 interfaces and drops clients outside loopback and the configured subnet before reading HTTP requests. Any active firewall must also allow TCP 8080 from the intended clients. The dashboard setting does not grant SSH access.

## 4. Initial Deployment & Quota Initialization

```bash
make sync-users
make check
make apply
```

### Root Filesystem Quotas (First-Run Reboot)

If `/home` shares `/` on `ext4` without `usrquota` already mounted, Ansible safely adds `usrquota` to `/etc/fstab` **without forcing `quotacheck` on a live root filesystem**. Reboot the DGX Spark once, then re-run `make apply` so `300 GB` hard (`270 GB` soft) quotas are activated and applied cleanly.

### Running Live Acceptance Tests

After deploying (and rebooting once if quotas were newly enabled):

1. **Idempotency:** Run `make apply` a second time and verify `changed=0` (or minimal/no unexpected changes).
2. **GPU & Cgroup Check:** Verify `slurmd -C` and `slurmd -G` (`Name=gpu ... Count=1`), run the `examples/pytorch/train.sbatch` smoke test, and verify GPU memory allocations are reflected cleanly under unified-memory pressure (`sacct -j <id> --format=MaxRSS,AllocTRES`).
3. **Exclusive Queue:** Have two users submit `sbatch --wrap="sleep 60"`; verify `squeue` shows only one running and the second `PD (Resources)`.
4. **Status dashboard** — Check `http://<spark-ip>:8080/` and `/api/status` from the allowed subnet. Verify neither returns data from another network without a tunnel. For SSH access, forward `ssh -L 8080:127.0.0.1:8080 <user>@<spark-ip>` and open `http://127.0.0.1:8080` to verify GPU, queue, memory, and per-user/total disk usage (`75%` warning / `85%` critical) display cleanly without `sudo`.
5. **Reboot Recovery:** `sudo reboot` the Spark and verify `slurmctld`, `slurmd`, `slurmdbd`, `mariadb`, quotas, `spark-quota-report.timer`, and `spark-status-web` recover automatically.

See also [recovery.md](recovery.md), [maintenance.md](maintenance.md), and [handoff.md](handoff.md).

## 5. Design Notes for Future Maintainers

- **Why soft GPU guardrails on login shells instead of `systemd` `DeviceAllow`?**
  `systemd`'s `DevicePolicy=strict` is allowlist-only (no `DeviceDeny`) and fragile across kernel updates, while `NVreg_DeviceFileMode` alters vendor driver module parameters. Instead, `/etc/profile.d/99-gerych-lab.sh` sets `CUDA_VISIBLE_DEVICES=""` in non-Slurm login shells, `user.slice` caps all logged-in users combined (`14G` high / `16G` max), `user-.slice` caps each individual user (`2G` high / `3G` max RAM, `200%` CPU), and `idle_gpus` and the web dashboard highlight any unscheduled GPU processes running outside Slurm.
- **Vendor OS services:** The playbook inspects running `nvidia*` / `dgx*` units during preflight and leaves them alone unless `disable_dgx_dashboard_services: true` is explicitly set.
- **Backups & Restricted Data:** The DGX Spark is a compute server, not archival storage. Local `/home` directories are not backed up automatically, and private `0700` directories do not by themselves satisfy WPI IRB/HIPAA/DUA storage approvals—follow WPI protocol requirements for clinical or restricted datasets.

## Verify student commands after deployment

In a fresh student SSH session, check that the login banner mentions `idle_gpus` and `sinteractive`. Run:

```bash
command -v idle_gpus sinteractive spark-status spark-interactive
sinteractive --help
spark-interactive --help
idle_gpus
spark-status
```

All four commands should resolve under `/usr/local/bin`. Check that each help message uses its invoked name. Compare the free count with `sinfo -p spark` and `squeue`. Only `idle_gpus` includes the GPU table. When no job is running, verify the dashboard points students to `idle_gpus`, `sinteractive` and `sbatch`.

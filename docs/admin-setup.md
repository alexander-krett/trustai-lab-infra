# Administrator Setup & Maintenance Guide

This guide is written so a new graduate student inheriting the **Gerych Lab DGX Spark** can understand and maintain the server in an afternoon.

## 1. Prerequisites on Your Laptop

Install `uv` and Ansible (`ansible-playbook`, `ansible-lint`), then install repo dependencies:

```bash
uv sync
make galaxy
```

## 2. Google Sheet Setup (Student Onboarding)

Create a private Google Sheet (shared only with authorized lab admins, or fed by a WPI-authenticated Google Form) with these exact header columns:

| username | full_name | ssh_public_key | approved |
|---|---|---|---|
| jdoe | Jane Doe | ssh-ed25519 AAAA... jdoe@wpi.edu | TRUE |
| jsmith | John Smith | ssh-ed25519 AAAA... jsmith@wpi.edu | FALSE |

Rules enforced by `scripts/sync_users.py`:
- **Approval is mandatory:** Only `approved = TRUE` creates/enables accounts. Flipping an existing student to `approved = FALSE` sets `state: absent`, locking their SSH access and Slurm association **without deleting `/home/<user>`**.
- **Safety guards:** Empty/HTML sheet exports are rejected, SSH keys are validated with `ssh-keygen -lf`, system/reserved usernames are blocked, and Ansible refuses to touch pre-existing unmanaged Linux accounts.
- **Manual execution only:** There is no cron job; changes are only pulled and applied when you run `make sync-users` and `make apply`.

Copy `.env.example` to `.env` and set `GSHEET_URL`:

```bash
cp .env.example .env
```

## 3. Network, SSH, and Firewall Safety

1. **Use Wired Ethernet:** Plug the DGX Spark's 10GbE port into the lab jack and ask WPI IT for a static DHCP reservation / DNS name, then update `inventory/hosts.yml`.
2. **Firewall (`UFW`):** `manage_firewall` defaults to `false` in `inventory/group_vars/all/main.yml`. Before setting `manage_firewall: true`, confirm exact WPI campus and VPN CIDR ranges with IT and populate `allowed_cidrs`.
3. **Avoid Lockout:** Always keep one working admin SSH session open while running `make apply` for the first time, and verify a second SSH login succeeds before closing the first.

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
2. **GPU & Slurm Check:** On the Spark, run `sudo slurmd -G` and `scontrol show node` to verify `Gres=gpu:1` and `RealMemory`.
3. **Exclusive Queue:** Have two users submit `sbatch --wrap="sleep 60"`; verify `squeue` shows only one running and the second `PD (Resources)`.
4. **Status Dashboard:** Open `http://<spark-ip>:8080` (or via SSH tunnel `ssh -L 8080:127.0.0.1:8080 <user>@<spark-ip>`) and verify GPU, queue, memory, and per-user/total disk usage display cleanly.
5. **Reboot Recovery:** `sudo reboot` the Spark and verify `slurmctld`, `slurmd`, `slurmdbd`, `mariadb`, quotas, and `spark-status-web` recover automatically.

## 5. Design Notes for Future Maintainers

- **Why soft GPU guardrails on login shells instead of `systemd` `DeviceAllow`?**
  `systemd`'s `DevicePolicy=strict` is allowlist-only (no `DeviceDeny`) and fragile across kernel updates, while `NVreg_DeviceFileMode` alters vendor driver module parameters. Instead, `/etc/profile.d/99-gerych-lab.sh` sets `CUDA_VISIBLE_DEVICES=""` in non-Slurm login shells, `user-.slice` caps SSH login sessions (`3G` high / `4G` max RAM, `200%` CPU), and `spark-status` / the web dashboard highlight any unscheduled GPU processes running outside Slurm.
- **Vendor OS services:** The playbook inspects running `nvidia*` / `dgx*` units during preflight and leaves them alone unless `disable_dgx_dashboard_services: true` is explicitly set.
- **Backups & Restricted Data:** The DGX Spark is a compute server, not archival storage. Local `/home` directories are not backed up automatically, and private `0700` directories do not by themselves satisfy WPI IRB/HIPAA/DUA storage approvals—follow WPI protocol requirements for clinical or restricted datasets.

# Disaster Recovery Guide

Keep at least **two independent administrators** (e.g., Dr. Gerych and the lead grad student) with local `sudo` + SSH keys on the DGX Spark so one graduation or lost laptop never locks out the lab.

## 1. Recovering from a Broken SSH or Firewall Config

If a change to `/etc/ssh/sshd_config.d/` or `ufw` locks out remote SSH:

1. Plug a monitor and USB keyboard directly into the DGX Spark (or use physical console access).
2. Log in locally with an admin account.
3. Inspect SSH syntax and logs:
   ```bash
   sudo sshd -t
   sudo journalctl -u ssh -n 50 --no-pager
   ```
4. If UFW blocked your subnet, temporarily check/disable it (`sudo ufw status`, `sudo ufw disable`) until the exact WPI CIDRs are verified, then re-run `make apply`.

## 2. Backing Up & Restoring Slurm Accounting (`slurm_acct_db`)
Slurm job history and fair-share live in MariaDB (`slurm_acct_db`). Periodically dump it to another machine (or before major OS upgrades):

```bash
# Backup on Spark
sudo mysqldump --single-transaction slurm_acct_db > slurm_acct_db-$(date +%F).sql

# Restore on Spark
sudo mysql slurm_acct_db < slurm_acct_db-YYYY-MM-DD.sql
sudo systemctl restart slurmdbd slurmctld
```

Also back up `/etc/slurm/.slurmdbd_pw` and `/etc/munge/munge.key` securely if migrating hardware.

## 3. Restoring After a Full OS Reinstall
1. Reinstall NVIDIA DGX OS 7.x (`aarch64` Ubuntu) on the Spark and ensure one admin user has SSH + `sudo` access.
2. Restore any archived `/home/<user>` directories if desired (keeping `0700` ownership).
3. Update `SPARK_HOST` in `.env` with the Spark hostname or IP address.
4. From your laptop, run:
   ```bash
   make sync-users
   make check
   make apply
   ```
5. Reboot once if `usrquota` was newly added to `/etc/fstab`, then re-run `make apply` and restore `slurm_acct_db` if you saved a dump.

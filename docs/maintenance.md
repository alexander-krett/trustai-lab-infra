# Routine Maintenance Guide

## 1. Onboarding & Offboarding Students

1. Update the lab Google Sheet (`Name`, `WPI Email`, `SSH Public Key`, `Admin (Default False)`, `Disable Account (Default False)`).
    - Blank or unchecked boxes enable student access. Verify the applicant and SSH key before syncing. Check **Disable Account** for pending applicants and **Admin** only for trusted maintainers. Disabling overrides admin access.
    - Check **Disable Account** when a student graduates or leaves (revokes SSH and `sudo`, cancels jobs/sessions, removes Slurm association, **preserves `/home/<user>`**).
2. From your laptop:
   ```bash
   make sync-users   # Inspect diff carefully
   make check        # Dry-run Ansible
   make apply        # Apply to DGX Spark
   ```

Review the planned roster printed by `make sync-users`, including unchanged accounts. **Pending** applicants are excluded from inventory. **Disabled** accounts are marked for deactivation. Users missing from the sheet retain their previous access by default. The totals include all four categories, including pending applicants. Live access changes only after `make apply`.

## 2. Storage Warnings (75% / 85%)
The dashboard measures the root filesystem because it also holds `/home` on this Spark. Check with `df -h / /home`. The web service keeps `ProtectHome=yes`, so it cannot measure `/home` directly. If student homes move to a separate filesystem, update the storage monitor before relying on these alerts. Per-user quotas come from the separate quota report.

The dashboard warns at **75%** (`/home` disk used) and flags **85%** as critical. Because local `/home` is **not automatically backed up**, remind students to clean old Hugging Face caches (`~/.cache/huggingface`) and checkpoints—and when an alumnus no longer needs local files, archive or remove their `/home/<user>` directory manually after confirming they have copied out any thesis artifacts.

## 3. Safe NVIDIA OS & Driver Updates
1. Check `squeue` first and wait until the GPU is idle (or drain Slurm cleanly):
   ```bash
   sudo scontrol update nodename=$(hostname) state=DRAIN reason="OS/driver maintenance"
   ```
2. Apply OS/driver updates and reboot if a new kernel/driver was installed:
   ```bash
   sudo apt update && sudo apt upgrade -y
   sudo reboot
   ```
3. After reboot, verify Slurm + GPU access + dashboard recovered:
   ```bash
   sudo slurmd -G
   sudo scontrol update nodename=$(hostname) state=RESUME
   idle_gpus
   ```

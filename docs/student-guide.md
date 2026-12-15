# Gerych Lab DGX Spark — Student Guide

Welcome to the lab's **NVIDIA DGX Spark** (ARM64, 128 GB unified CPU+GPU memory, 1x Blackwell GB10 GPU).

Because all 128 GB of memory and the GPU are shared across the lab, **only one Slurm job runs at a time**. Follow these five commands and you'll be productive in minutes.

## The 5 Commands You Need

```bash
spark-status          # Check if the GPU is free, who is using it, queue, and your disk quota
spark-interactive     # Start an interactive GPU shell (2h default, 4h max, higher priority)
sbatch train.sbatch   # Submit an unattended batch job (6h default, 24h max)
squeue                # View the current running job and pending queue
scancel <job_id>      # Cancel one of your jobs
```

## 1. Getting Access

1. Generate an Ed25519 SSH key on your laptop (if you don't already have one):
   ```bash
   ssh-keygen -t ed25519 -C "your_username@wpi.edu"
   cat ~/.ssh/id_ed25519.pub
   ```
2. Submit your desired `username`, `full_name`, and public key in the lab sign-up Google Sheet and ask the lab admin to approve and apply it.
3. Connect from campus Wi-Fi or the WPI VPN:
   ```bash
   ssh <username>@<spark-ip-or-hostname>
   ```
4. Check availability in your browser at `http://<spark-ip-or-hostname>:8080` (or via `ssh -L 8080:127.0.0.1:8080 <username>@<spark-ip-or-hostname>`).

## 2. Setting Up Python & PyTorch (`uv`)

Do **not** install packages globally. Every student uses `uv` inside their own private `/home/<username>` directory (`0700` permissions; your code, Hugging Face tokens/caches, and datasets are private to you).

Copy the starter template from this repo (`examples/pytorch/`) or run:

```bash
cd ~/my-project
uv sync
spark-interactive
uv run test_gpu.py
```

When running `spark-interactive`, you get an exclusive GPU shell for 2 hours (pass `--time 04:00:00` for up to 4 hours). Remember to `exit` when done so the next student in the queue can start!

## 3. Submitting Batch Experiments (`sbatch`)

Edit files freely over SSH or **VS Code Remote-SSH** (even while someone else is using the GPU—login shells are capped at 4 GB RAM and hide the GPU so you don't accidentally crash their run). When ready to run:

```bash
sbatch train.sbatch
```

See `examples/pytorch/train.sbatch` for a working template.
- **Default walltime:** 6 hours (`--time=06:00:00`)
- **Maximum walltime:** 24 hours (`--time=24:00:00`)
- **Fair-share:** Heavy recent usage lowers your queue priority temporarily so everyone gets fair GPU access; interactive sessions never preempt running experiments.

## 4. Storage, Backups, and Sensitive Data

- **300 GB Disk Quota:** You have a `270 GB` soft / `300 GB` hard quota in `/home/<username>`. Clean up old Hugging Face model caches (`~/.cache/huggingface`) and checkpoints periodically.
- **No Automatic Backups:** Treat the DGX Spark as a **compute server**, not archival storage. Push code to Git and copy important results/checkpoints to persistent storage.
- **Clinical / IRB Datasets:** Private `0700` home directories prevent accidental access by other students, but do **not** by themselves satisfy IRB/HIPAA/DUA storage rules. Always verify approved storage locations with Dr. Gerych and WPI compliance before placing restricted data on the machine.

# AGENTS.md — Trustworthy AI Lab DGX Spark (WPI)

These rules apply when working on the lab Spark or preparing jobs for it.
Local development on a separate workstation does not require Slurm.

The Spark is one shared ARM64 machine with one Blackwell GB10 GPU and
128 GB of unified CPU/GPU memory. **Only one Slurm job runs at a time.**
An idle allocation blocks the whole lab. The account holder is responsible
for every action you take.

## Before you run anything

Read the [student guide](docs/student-guide.md) and check the
[batch example](examples/pytorch/train.sbatch) for Spark-specific settings.
Use the lab's configuration when adapting Turing scripts. Omit Turing
accounts, partitions, module commands and GPU model names.

1. Check `SLURM_JOB_ID` in the current shell. SSH and Slurm use the same
   host, so the hostname cannot tell you whether you have an allocation.
   If already in a job, verify it with `squeue --me` and use that allocation
   if suitable. Never wait for a second allocation while holding the first.
2. From a login shell, run `idle_gpus` (alias `spark-status`) and
   `squeue --me` to check availability, quota and existing jobs. A free
   GPU is a snapshot, not permission to use it. If status is `UNKNOWN`,
   recheck before proceeding.
3. Use SSH or VS Code login shells for editing, lightweight setup, submission
   and monitoring. Login memory is capped at 3 GB per user and 16 GB total.
   **Run all GPU work and heavy CPU or memory tasks through Slurm**, including
   smoke tests, preprocessing and large builds. Never override
   `CUDA_VISIBLE_DEVICES`, fake a job ID or bypass resource limits.

## Choose one way to run

**Interactive debugging** — Request a short shell with `sinteractive -t 00:15:00`
(`spark-interactive` also works). The helper requests the GPU automatically.
Wait for the allocated shell prompt, then run commands in that shell.
Type `exit` promptly when done. The default is 2 hours and the maximum is
24 hours. If your tool cannot maintain an interactive terminal, use batch.

**Batch training and unattended tests** — Submit from the project directory
with `sbatch train.sbatch`. The default partition is `spark`. Use normal QoS
and request one GPU for GPU work. For example, from a prepared copy of
[`examples/pytorch/`](examples/pytorch/), the following runs the CUDA test.

```bash
#!/bin/bash
#SBATCH --job-name=gpu-check
#SBATCH --qos=normal
#SBATCH --gres=gpu:1
#SBATCH --time=00:05:00
#SBATCH --output=gpu-check-%j.out

set -euo pipefail
uv run test_gpu.py
```

Always set a realistic time limit. Batch defaults to 12 hours and allows up
to 72 hours. Coordinate multi-day runs with the lab first. Request only the
CPUs you need. CPU and GPU allocations draw on the same physical memory,
and some memory is reserved for the system.

## Monitor and release resources

- Record the job ID returned by `sbatch`. Report submission separately from
  completion. Check `squeue --me` for pending or running jobs. Interactive
  priority affects queue order without interrupting a running job.
  Never use `--qos=interactive` for batch work.
- Check `sacct -j JOB_ID --format=JobID,State,ExitCode,Elapsed` and the
  job's output log before claiming success or retrying. Replace `JOB_ID`
  with the recorded ID. Diagnose failures before changing requests.
  Avoid rapid polling, duplicate submissions and large bursts of jobs.
- Use `scancel JOB_ID` only for a verified job you started that is no longer
  needed or a specific job the user asked you to cancel on their account.
  Leave intended batch runs active and give the user their IDs and log paths.

## Protect the shared machine and research data

- Work in the user's private home directory. Use project-local `uv`
  environments and ARM64-compatible packages. No `sudo`, global installs,
  shared configuration changes or privileged containers for research jobs.
- Use the shared queue for scheduling only. Never inspect another user's
  private files, logs or processes, or interfere with their jobs. Report
  suspected unscheduled GPU use to the lab admin.
- Respect the 270 GB soft and 300 GB hard home quotas. Check space before
  downloads. Clean up only temporary files you created. Never broadly delete
  caches, datasets or checkpoints. Local storage has no automatic backups.
- Keep tokens, keys and private data out of logs and commits. Verify storage
  approval with Dr. Gerych and WPI compliance before placing restricted data
  on the Spark. Private home permissions alone are insufficient.

If ownership, authorization or the impact on other users is unclear, stop
and ask the user before taking the affected action.

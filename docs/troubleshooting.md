# Troubleshooting

## SSH fails

Connect from campus Wi-Fi or the WPI VPN. Confirm that the lab admin has activated your account, that you are using the username from your WPI email address, and that your SSH client is using the key you registered. See [getting access](student-guide.md#1-getting-access).

## My job is pending

Check `squeue --me` for the pending reason and `idle_gpus` for the current queue. The Spark runs one job at a time. A pending job with reason `Resources` can be waiting for the current job to finish. If you already hold an interactive allocation, exit it before waiting for another job. If the same job stays pending while the Spark appears idle, send the lab admin the job ID and pending reason.

## PyTorch cannot see CUDA

Check `printenv SLURM_JOB_ID` in the shell running Python. For interactive work, wait for `sinteractive` to give you an allocated shell. For batch work, verify that the script requests `#SBATCH --gres=gpu:1`. If you have an allocation and CUDA still fails, compare the output with the [PyTorch GPU check](pytorch.md).

## A download or checkpoint write fails

Check your usage with `idle_gpus`. Your home directory has a 270 GB soft quota and a 300 GB hard quota. The shared filesystem can also fill up. See [storage and backups](student-guide.md#4-storage-backups-and-sensitive-data).

## I need help from the lab

Contact the lab admin with the command you ran, the job ID if Slurm assigned one, and the relevant error from your terminal or job log. Remove tokens, private keys and restricted data before sharing logs.

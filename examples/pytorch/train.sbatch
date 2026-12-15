#!/bin/bash
#SBATCH --job-name=pytorch-test
#SBATCH --qos=normal
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=20
#SBATCH --time=00:15:00
#SBATCH --output=logs/%x-%j.out

set -euo pipefail
mkdir -p logs

echo "Running on $(hostname) (SLURM_JOB_ID=${SLURM_JOB_ID})"
uv run test_gpu.py

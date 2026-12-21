# Run a PyTorch GPU check

The [PyTorch starter files](https://github.com/alexander-krett/trustai-lab-infra/tree/main/examples/pytorch) include an ARM64 Linux Python environment, a CUDA smoke test and a Slurm batch script. The smoke test multiplies two matrices on the GPU to check that PyTorch can run CUDA code.

## Copy the example

After [connecting over SSH](student-guide.md#1-getting-access), clone the repo into your home directory and copy the example into a new project. If you already have a clone, reuse it and choose an unused project directory.

```bash
cd ~
git clone https://github.com/alexander-krett/trustai-lab-infra.git
cp -R trustai-lab-infra/examples/pytorch ~/pytorch-smoke-test
cd ~/pytorch-smoke-test
idle_gpus
squeue --me
```

## Run interactively

Request a short GPU allocation. Wait for the allocated shell before running Python. The first run creates the project environment and downloads PyTorch. It may take longer than a run with cached packages.

```bash
sinteractive -t 00:15:00
```

In the allocated shell, run the test and exit when finished to release the GPU.

```bash
uv run test_gpu.py
exit
```

The test should print `CUDA available  : True`, the GPU name and `BF16 matmul ok`.

## Run as a batch job

From the project directory in your SSH login shell, submit the script. It requests one GPU and a 15-minute time limit. If the first run needs extra time to download dependencies, set a longer limit with `sbatch --time=00:30:00 train.sbatch`.

```bash
sbatch train.sbatch
squeue --me
```

Save the job ID printed by `sbatch`. Replace `JOB_ID` in both commands to check the final state and read the job log.

```bash
sacct -j JOB_ID --format=JobID,State,ExitCode,Elapsed
cat pytorch-test-JOB_ID.out
```

A successful run reports `COMPLETED` with exit code `0:0` and prints the same CUDA and matrix multiplication results in the log. If the job fails, see [troubleshooting](troubleshooting.md).

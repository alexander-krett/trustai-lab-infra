# Trustworthy AI Lab DGX Spark

The Trustworthy AI Lab uses a shared NVIDIA DGX Spark at WPI for GPU experiments. It has one Blackwell GB10 GPU, an ARM64 CPU and 128 GB of unified CPU and GPU memory. Slurm runs one job at a time, so GPU work and other compute-heavy tasks go through the queue.

## Use the Spark

- [Get started](student-guide.md) to request an account, connect over SSH and learn the Spark's Slurm commands.
- [Run a PyTorch GPU check](pytorch.md) to try the same example in an interactive shell or as a batch job.
- [Troubleshoot common issues](troubleshooting.md) with SSH, pending jobs, CUDA and storage.

Already use Turing? See [what changes on the Spark](student-guide.md#coming-from-turing).

## Maintain the Spark

- [Set up the server](admin-setup.md) with Ansible and configure student onboarding.
- [Perform routine maintenance](maintenance.md), including account changes, storage monitoring and OS updates.
- [Recover the server](recovery.md) after an SSH lockout or OS reinstall.
- [Hand off administration](handoff.md) to the next maintainer.

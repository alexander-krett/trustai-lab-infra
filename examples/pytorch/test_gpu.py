"""Minimal PyTorch CUDA smoke test for the NVIDIA DGX Spark."""

import sys
import torch


def main() -> int:
    print(f"PyTorch version : {torch.__version__}")
    print(f"CUDA build      : {torch.version.cuda}")
    print(f"CUDA available  : {torch.cuda.is_available()}")

    if not torch.cuda.is_available():
        print(
            "ERROR: No CUDA device visible. Are you inside `spark-interactive` or `sbatch`?",
            file=sys.stderr,
        )
        return 1

    device_name = torch.cuda.get_device_name(0)
    print(f"Device 0        : {device_name}")

    a = torch.randn((1024, 1024), device="cuda", dtype=torch.bfloat16)
    b = torch.randn((1024, 1024), device="cuda", dtype=torch.bfloat16)
    c = a @ b
    torch.cuda.synchronize()
    print(f"BF16 matmul ok  : shape={tuple(c.shape)}, norm={c.norm().item():.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

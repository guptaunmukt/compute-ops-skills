#!/usr/bin/env python3
"""Tiny checked CUDA computation; not simulator, rendering or workload qualification."""

import argparse
import json
import math
import platform
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", required=True, help="new JSON file in an existing directory")
    args = parser.parse_args()

    try:
        # Claim output before importing torch or initializing CUDA; never overwrite.
        with open(args.output, "x", encoding="utf-8") as output:
            report = {
                "check": "gpu-arithmetic",
                "scope": "cuda-compute-only",
                "python_version": platform.python_version(),
                "expected": 30.0,
                "status": "fail",
            }
            try:
                import torch

                report["torch_version"] = str(torch.__version__)
                # This is the CUDA version PyTorch was built with, not the host driver.
                report["torch_cuda_build_version"] = torch.version.cuda
                if not torch.version.cuda or not torch.cuda.is_available():
                    raise RuntimeError("CUDA-enabled PyTorch and an available CUDA device are required")
                index = torch.cuda.current_device()
                device = f"cuda:{index}"
                report.update(
                    device=device,
                    device_name=torch.cuda.get_device_name(index),
                    device_capability=list(torch.cuda.get_device_capability(index)),
                )
                values = torch.tensor([1.0, 2.0, 3.0, 4.0], dtype=torch.float32, device=device)
                if values.device.type != "cuda" or values.device.index != index:
                    raise RuntimeError("input tensor is not on the selected CUDA device")
                result = torch.sum(values * values)
                if result.device.type != "cuda" or result.device.index != index:
                    raise RuntimeError("result tensor is not on the selected CUDA device")
                torch.cuda.synchronize(index)
                actual = float(result.item())
                if not math.isfinite(actual):
                    raise RuntimeError("CUDA arithmetic returned a nonfinite result")
                report["result"] = actual
                if actual != report["expected"]:
                    raise RuntimeError("CUDA arithmetic result mismatch")
                report["status"] = "pass"
            except Exception as error:
                report["error"] = f"{type(error).__name__}: {error}"
            evidence = json.dumps(report, sort_keys=True, allow_nan=False) + "\n"
            output.write(evidence)
    except OSError as error:
        print(f"output error: {error}", file=sys.stderr)
        return 2

    sys.stdout.write(evidence)
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())

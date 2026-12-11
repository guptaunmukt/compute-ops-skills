#!/usr/bin/env python3
"""Bounded stdlib CPU arithmetic and create-only output, not application qualification."""

import argparse
import json
import platform
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", required=True, help="new JSON file in an existing directory")
    parser.add_argument("--fail", action="store_true", help="deliberately fail to test exit propagation")
    args = parser.parse_args()

    try:
        # Exclusive creation refuses files, directories and even dangling symlinks.
        with open(args.output, "x", encoding="utf-8") as output:
            result = sum(value * value for value in range(1, 1025))
            report = {
                "check": "cpu-arithmetic",
                "scope": "compute-only",
                "python_version": platform.python_version(),
                "terms": 1024,
                "expected": 358438400,
                "result": result,
                "status": "pass",
            }
            if result != report["expected"]:
                report.update(status="fail", error="CPU arithmetic result mismatch")
            elif args.fail:
                report.update(status="fail", error="intentional failure requested by --fail")
            evidence = json.dumps(report, sort_keys=True, allow_nan=False) + "\n"
            output.write(evidence)
    except OSError as error:
        print(f"output error: {error}", file=sys.stderr)
        return 2

    # A successful stdout report also means the output file closed successfully.
    sys.stdout.write(evidence)
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())

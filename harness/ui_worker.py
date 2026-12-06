"""A fresh CLI process for one local UI job; cancellation is cooperative."""

import argparse
from pathlib import Path
import subprocess

from .cli import main


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cancel-file", type=Path, required=True)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    arguments = args.arguments[1:] if args.arguments[:1] == ["--"] else args.arguments
    if args.cancel_file.exists():
        return 130
    if arguments[:1] == ["agent"]:
        print("Checking Docker engine before model inference…", flush=True)
        try:
            result = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                                    capture_output=True, timeout=8, check=False)
        except (OSError, subprocess.TimeoutExpired):
            result = None
        if result is None or result.returncode:
            print("Error: start Docker Desktop before an agent run. No model request was made.", flush=True)
            return 1
        if args.cancel_file.exists():
            return 130
    return main(arguments, cancel_requested=args.cancel_file.exists)


if __name__ == "__main__":
    raise SystemExit(run())

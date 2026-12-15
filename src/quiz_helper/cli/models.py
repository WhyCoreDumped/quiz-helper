"""Show available models and subscription quota via agy CLI."""

from __future__ import annotations

import subprocess
import sys

from quiz_helper.cli.ask import ENV_PATH, load_env_file, resolve_agy_bin


def main() -> int:
    load_env_file(ENV_PATH)
    agy_bin = resolve_agy_bin()
    print("=== Modele (agy models) ===")
    subprocess.run([agy_bin, "models"], check=False)
    print("\n=== Zużycie subskrypcji (agy usage) ===")
    subprocess.run([agy_bin, "usage"], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())

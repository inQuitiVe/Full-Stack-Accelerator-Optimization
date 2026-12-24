"""Create the Accelergy config file if it is missing, and repair it if it holds duplicate blocks.

Accelergy writes ~/.config/accelergy/accelergy_config.yaml the first time it runs. Path 1 starts one
Timeloop/Accelergy process per layer at the same time; in a fresh container they all find the file
missing and all write it, which leaves several copies of the same content in one file. This script
lets a single Accelergy process create the file first, then keeps only the first block if the file
holds more than one.

Usage (setup.sh calls it; it is safe to run again at any time):
    python3 fix_accelergy_config.py
Exit status: 0 if the config exists with a single block afterwards, 1 otherwise.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "accelergy" / "accelergy_config.yaml"


def create_config(path: Path) -> bool:
    """Run Accelergy once, with no input, so that it writes its default config."""
    if shutil.which("accelergy") is None:
        print("accelergy is not on PATH: install it first (setup.sh does).")
        return False
    # An empty working directory: Accelergy looks for ./accelergy_config.yaml before the one in ~/.config,
    # and it writes its outputs to the current directory.
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            ["accelergy"], cwd=tmp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
        )
    return path.exists()


def fix_duplicate_blocks(path: Path) -> bool:
    text = path.read_text()
    parts = text.split("version:")
    if len(parts) <= 2:
        print(f"Config has a single block: {path}")
        return True

    print(f"Duplicate config detected ({len(parts) - 1} blocks). Keeping the first.")
    backup_path = path.with_suffix(".yaml.bak")
    shutil.copy(path, backup_path)
    print(f"Backup saved to {backup_path}")
    path.write_text("version:" + parts[1])
    print("Config cleaned successfully.")
    return True


def main() -> int:
    if not CONFIG_PATH.exists():
        print(f"Config file not found at {CONFIG_PATH}. Creating it with one Accelergy run...")
        if not create_config(CONFIG_PATH):
            print("Could not create the Accelergy config.")
            return 1
        print("Config created.")
    return 0 if fix_duplicate_blocks(CONFIG_PATH) else 1


if __name__ == "__main__":
    sys.exit(main())

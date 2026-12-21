#!/usr/bin/env python3
"""Set the passphrase that gates the /login page of the remote (streamable-HTTP) mode.

Usage:
    python scripts/set_passphrase.py
    python scripts/set_passphrase.py --env-path /path/to/runtime/.env

Prompts for the passphrase interactively via getpass. Only the scrypt hash
is written to .env as LECTERN_PASS_HASH — the passphrase itself is never
printed, logged, or written to disk.

--env-path defaults to the repo root's .env (matches local dev, where the
repo checkout and its .env are the same directory). When the server
runs elsewhere, its runtime .env may live outside the repo checkout, so pass its
path explicitly there.
"""
import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT / "src"))
from lectern.auth import hash_passphrase  # noqa: E402


def upsert_env(env_path: Path, key: str, value: str) -> None:
    lines = []
    if env_path.exists():
        lines = env_path.read_text().splitlines()

    new_line = f"{key}={value}"
    for i, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[i] = new_line
            break
    else:
        lines.append(new_line)

    env_path.touch(mode=0o600, exist_ok=True)
    env_path.chmod(0o600)  # before writing, so the hash is never world-readable
    env_path.write_text("\n".join(lines) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-path", type=Path, default=ROOT / ".env", help="path to the .env file to update")
    args = parser.parse_args()

    passphrase = getpass.getpass("New lectern passphrase: ")
    if len(passphrase) < 12:
        print("Passphrase must be at least 12 characters.", file=sys.stderr)
        sys.exit(1)
    confirm = getpass.getpass("Confirm passphrase: ")
    if passphrase != confirm:
        print("Passphrases did not match; nothing was written.", file=sys.stderr)
        sys.exit(1)

    upsert_env(args.env_path, "LECTERN_PASS_HASH", hash_passphrase(passphrase))
    print(f"\nSaved passphrase hash to {args.env_path} (passphrase not printed).")


if __name__ == "__main__":
    main()

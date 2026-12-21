#!/usr/bin/env python3
"""Interactively fetch a Moodle web service token and save it to .env.

Usage:
    python scripts/get_token.py school --base-url https://moodle.example.edu

Your username/password are entered interactively (via getpass) and are
never printed or written to disk — only the resulting token is saved.

This only works if the instance has web services + a mobile-compatible
service enabled for your account, and you can log in with a native
Moodle username/password (not just SSO). If it fails with an
"invalidlogin" or "servicenotavailable" error, native token issuance
isn't available for your account on that instance.
"""
import argparse
import getpass
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"



def fetch_token(base_url: str, username: str, password: str, service: str) -> tuple[str, str | None]:
    resp = httpx.post(
        f"{base_url}/login/token.php",
        data={"username": username, "password": password, "service": service},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if "token" not in data:
        error = data.get("error", "unknown error")
        errorcode = data.get("errorcode", "")
        raise RuntimeError(f"Token request failed [{errorcode}]: {error}")
    return data["token"], data.get("privatetoken")


def upsert_env(instance: str, base_url: str, token: str, private_token: str | None = None) -> None:
    prefix = instance.upper()
    lines = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text().splitlines()

    def set_line(lines, key, value):
        new_line = f"{key}={value}"
        for i, line in enumerate(lines):
            if line.startswith(f"{key}="):
                lines[i] = new_line
                return
        lines.append(new_line)

    set_line(lines, f"{prefix}_BASE_URL", base_url)
    set_line(lines, f"{prefix}_TOKEN", token)
    if private_token:
        set_line(lines, f"{prefix}_PRIVATE_TOKEN", private_token)
    ENV_PATH.touch(mode=0o600, exist_ok=True)
    ENV_PATH.chmod(0o600)  # before writing, so the token is never world-readable
    ENV_PATH.write_text("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("instance", help="short name for this instance, e.g. school, college")
    parser.add_argument("--base-url", required=True, help="your Moodle site's HTTPS address, e.g. https://moodle.example.edu")
    parser.add_argument("--service", default="moodle_mobile_app", help="Moodle web service shortname (default: moodle_mobile_app)")
    args = parser.parse_args()

    instance = args.instance.lower()
    base_url = args.base_url.rstrip("/")
    if not base_url.startswith("https://"):
        print("--base-url must start with https://", file=sys.stderr)
        sys.exit(1)

    print(f"Fetching a web service token from {base_url} (service={args.service})")
    username = input("Moodle username: ").strip()
    password = getpass.getpass("Password: ")

    try:
        token, private_token = fetch_token(base_url, username, password, args.service)
    except RuntimeError as e:
        print(f"\n{e}", file=sys.stderr)
        print(
            "\nIf this says the service is not available, native login may be "
            "disabled for your account and you may need SSO-based session auth instead.",
            file=sys.stderr,
        )
        sys.exit(1)

    upsert_env(instance, base_url, token, private_token)
    print(f"\nSaved token for '{instance}' to {ENV_PATH} (token not printed).")
    if private_token:
        print("Also saved a private token (used by get_autologin_key for browser auto-login links).")


if __name__ == "__main__":
    main()

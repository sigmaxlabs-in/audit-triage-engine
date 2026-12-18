#!/usr/bin/env python3
"""Generate a secure signing key for AUDIT_SIGNING_KEY."""

import secrets
import sys


def main():
    key = secrets.token_hex(32)
    print(f"AUDIT_SIGNING_KEY={key}")
    print("# Add this to your .env file")
    return 0


if __name__ == "__main__":
    sys.exit(main())
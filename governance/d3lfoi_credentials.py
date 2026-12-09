"""Provision, rotate, and revoke D3lfoi users without exposing passphrases.

Run locally as the service administrator. Passphrases are read only through
``getpass`` and are never accepted as command-line or environment values.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from services.d3lfoi_security import D3lfoiAuthError, D3lfoiSecurityStore


def _password_twice(label: str) -> str:
    first = getpass.getpass(label)
    second = getpass.getpass("Repeat passphrase: ")
    if first != second:
        raise D3lfoiAuthError("passphrase_confirmation_mismatch", 2)
    return first


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("add", "rotate", "revoke"))
    parser.add_argument("username")
    parser.add_argument("--role", choices=("viewer", "operator", "governance_admin", "security_admin"))
    args = parser.parse_args(argv)
    path = os.getenv("THRONOS_D3LFOI_AUTH_DB", "data/d3lfoi_security.sqlite3")
    store = D3lfoiSecurityStore(path)
    try:
        if args.action == "add":
            if not args.role:
                parser.error("--role is required with add")
            revision = store.provision(args.username, _password_twice("New passphrase: "), args.role)
            print(f"Added {args.username} at credential revision {revision}.")
        elif args.action == "rotate":
            if not store.credential_exists(args.username):
                raise D3lfoiAuthError("credential_not_active", 2)
            if not args.role:
                parser.error("--role is required with rotate; it must match the existing role")
            revision = store.provision(args.username, _password_twice("Replacement passphrase: "), args.role, replace_existing=True)
            print(f"Rotated {args.username}; prior sessions were revoked (revision {revision}).")
        else:
            store.revoke(args.username, actor=getpass.getuser())
            print(f"Revoked {args.username}; active sessions were invalidated.")
        return 0
    except D3lfoiAuthError as exc:
        print(f"Credential operation failed: {exc.code}", file=sys.stderr)
        return exc.status if 1 <= exc.status <= 125 else 1


if __name__ == "__main__":
    raise SystemExit(main())

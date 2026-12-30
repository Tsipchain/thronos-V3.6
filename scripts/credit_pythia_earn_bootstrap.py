"""Local operator command for the one-time Pythia Earn bootstrap credit.

This command records internal THC only. It never signs, sends, or locks THR.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.earn_internal_credit import apply_bootstrap_credit, preview_bootstrap_credit


def _json(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _config():
    treasury_id = os.getenv("EARN_PYTHIA_TREASURY_EARN_ID", "").strip()
    treasury_wallet = os.getenv(
        "PYTHIA_SYSTEM_THR_ADDRESS",
        os.getenv("THR_AI_AGENT_WALLET", ""),
    ).strip().strip("\"'")
    service_wallet = os.getenv("EARN_PYTHIA_SERVICE_WALLET_THR_ADDRESS", "").strip().strip("\"'")
    # The verified service wallet is also the one-time THR reserve destination.
    reserve_wallet = service_wallet
    if not treasury_id or not treasury_wallet or not service_wallet:
        raise ValueError("pythia_bootstrap_identity_config_required")
    return treasury_id, treasury_wallet.upper(), service_wallet.upper(), reserve_wallet.upper()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path,
                        help="existing protected Earn SQLite database")
    parser.add_argument("--authorization", required=True, type=Path,
                        help="signed manual THR reserve and bootstrap authorization")
    parser.add_argument("--show-plan", action="store_true",
                        help="print service IDs and wallet addresses on a protected terminal")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("review", help="read-only preflight")
    credit = sub.add_parser("credit", help="record the one-time internal THC credit")
    credit.add_argument("--expected-sha256", required=True)
    credit.add_argument("--operator", required=True)
    credit.add_argument("--confirm-internal-credit", action="store_true")
    args = parser.parse_args()

    con = None
    try:
        if os.getenv("NODE_ROLE", "master").strip("\"'").lower() != "master":
            raise ValueError("master_node_required")
        db = args.db.resolve(strict=True)
        if not db.is_file():
            raise ValueError("invalid_storage")
        auth_path = args.authorization.resolve(strict=True)
        authorization = _json(auth_path)
        treasury_id, treasury_wallet, service_wallet, reserve_wallet = _config()
        write = args.action == "credit"
        con = sqlite3.connect(
            db.as_uri() + ("?mode=rw" if write else "?mode=ro"),
            uri=True, timeout=15, isolation_level=None,
        )
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        now = int(time.time())
        if write:
            result = apply_bootstrap_credit(
                con, now=now, earn_user_id=treasury_id,
                treasury_wallet=treasury_wallet, service_wallet=service_wallet,
                reserve_wallet=reserve_wallet,
                authorization=authorization, expected_sha256=args.expected_sha256,
                operator=args.operator,
                confirm_internal_credit=args.confirm_internal_credit,
            )
        else:
            result = preview_bootstrap_credit(
                con, now=now, earn_user_id=treasury_id,
                treasury_wallet=treasury_wallet, service_wallet=service_wallet,
                reserve_wallet=reserve_wallet,
                authorization=authorization,
            )
        con.execute("COMMIT")
        if not args.show_plan and "plan" in result:
            result = {
                "status": result["status"],
                "blockers": result["blockers"],
                "sha256": result["sha256"],
                "internal_credit_authorized": False,
                "side_effects": False,
            }
        print(json.dumps(result, indent=2, sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
        if con is not None and con.in_transaction:
            con.execute("ROLLBACK")
        code = str(exc) if isinstance(exc, ValueError) and str(exc).replace("_", "").isalnum() else "bootstrap_credit_failed"
        raise SystemExit(code) from None
    finally:
        if con is not None:
            con.close()


if __name__ == "__main__":
    main()

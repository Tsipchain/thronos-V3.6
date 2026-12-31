"""Local, operator-controlled Earn contest settlement. Never signs or sends."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.earn_funded_awards import (
    preview, settle_thc, thr_claim_preview, claim_thr, thr_receipt_preview, record_thr, is_settled,
    sponsored_unlock_preview, reserve_sponsored_unlock, sponsored_unlock_status,
)


def _json(path):
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def _config():
    # Match the server's system wallet configuration. Never accept a wallet
    # or funding balance from an award request.
    wallet = os.getenv("PYTHIA_SYSTEM_THR_ADDRESS",
                       os.getenv("THR_AI_AGENT_WALLET", "THR_AI_AGENT_WALLET_V1"))
    if len(wallet) >= 2 and wallet[0] == wallet[-1] and wallet[0] in "\"'":
        wallet = wallet[1:-1]
    return os.getenv("EARN_PYTHIA_TREASURY_EARN_ID", ""), wallet


def _gross_thr(data, wallet):
    # Match server.py's master ledger selection. ledger.json may be stale
    # when USE_SQLITE_LEDGER is enabled; never fall back to it in that case.
    role = os.getenv("NODE_ROLE", "master").strip("\"'").lower()
    if role != "master":
        raise ValueError("master_node_required")
    enabled = os.getenv("USE_SQLITE_LEDGER", "1").strip("\"'").lower() in ("1", "true", "yes")
    if enabled:
        db = (data / "ledger.sqlite3").resolve(strict=True)
        with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as ledger:
            row = ledger.execute("SELECT balance FROM balances WHERE ledger_type='thr' AND address=?",
                                 (wallet,)).fetchone()
            return row[0] if row else 0
    return _json(data / "ledger.json").get(wallet, 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--data-dir", required=True, type=Path,
                        help="existing protected server data directory")
    parser.add_argument("--funding-attestation", type=Path,
                        help="independently signed treasury allocation envelope")
    parser.add_argument("--show-plan", action="store_true",
                        help="show private recipient details on a protected local terminal")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("review")
    sub.add_parser("status")
    settle = sub.add_parser("settle-thc")
    settle.add_argument("--expected-sha256", required=True)
    settle.add_argument("--operator", required=True)
    settle.add_argument("--confirm-unencumbered-thr", action="store_true")
    sub.add_parser("prepare-thr")
    sub.add_parser("review-sponsor-unlock")
    sponsor = sub.add_parser("reserve-sponsor-unlock")
    sponsor.add_argument("--expected-sha256")
    sponsor.add_argument("--operator", required=True)
    sponsor.add_argument("--confirm-sponsored-unlock", action="store_true")
    sponsor.add_argument("--interactive-confirm", action="store_true",
                         help="print the live plan and ask for one exact confirmation phrase")
    sub.add_parser("sponsor-unlock-status")
    claim = sub.add_parser("claim-thr")
    claim.add_argument("--expected-sha256", required=True)
    claim.add_argument("--operator", required=True)
    claim.add_argument("--confirm-unencumbered-thr", action="store_true")
    inspect = sub.add_parser("inspect-thr")
    inspect.add_argument("--tx-id", required=True)
    record = sub.add_parser("record-thr")
    record.add_argument("--tx-id", required=True)
    record.add_argument("--expected-sha256", required=True)
    record.add_argument("--operator", required=True)
    args = parser.parse_args()
    write = args.action in ("settle-thc", "claim-thr", "record-thr", "reserve-sponsor-unlock")
    con = None
    try:
        db = args.db.resolve(strict=True)
        data = args.data_dir.resolve(strict=True)
        if not db.is_file() or not data.is_dir():
            raise ValueError("invalid_storage")
        treasury, wallet = _config()
        funding = None
        if args.action in ("review", "settle-thc", "claim-thr",
                           "review-sponsor-unlock", "reserve-sponsor-unlock"):
            if not args.funding_attestation and args.action != "review":
                raise ValueError("treasury_attestation_required")
            if args.funding_attestation:
                funding = _json(args.funding_attestation.resolve(strict=True))
        if args.action == "reserve-sponsor-unlock" and args.interactive_confirm:
            if not sys.stdin.isatty():
                raise ValueError("interactive_terminal_required")
            review_con = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True,
                                         timeout=15, isolation_level=None)
            try:
                review_con.row_factory = sqlite3.Row
                review_con.execute("PRAGMA foreign_keys=ON")
                review_con.execute("BEGIN")
                live_plan = sponsored_unlock_preview(review_con, int(time.time()), funding)
                review_con.execute("COMMIT")
            finally:
                if review_con.in_transaction:
                    review_con.execute("ROLLBACK")
                review_con.close()
            print(json.dumps(live_plan, indent=2, sort_keys=True))
            if live_plan["blockers"]:
                raise ValueError("sponsored_unlock_blocked")
            phrase = input("Type RESERVE SPONSORED UNLOCK to continue: ")
            if phrase != "RESERVE SPONSORED UNLOCK":
                raise ValueError("sponsored_unlock_not_confirmed")
            args.expected_sha256 = live_plan["sha256"]
            args.confirm_sponsored_unlock = True

        con = sqlite3.connect(db.as_uri() + ("?mode=rw" if write else "?mode=ro"),
                              uri=True, timeout=15, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        now = int(time.time())
        if args.action in ("review", "settle-thc"):
            gross = _gross_thr(data, wallet)
            if args.action == "review":
                result = preview(con, now, treasury, wallet, gross, funding)
                if not args.show_plan:
                    result["plan"] = {"campaign_id": result["plan"]["campaign_id"],
                                      "required_thc": result["plan"]["required_thc"],
                                      "thr_transfer_cost": result["plan"]["thr_transfer_cost"]}
            else:
                result = settle_thc(con, now, treasury, wallet, gross, funding,
                                    args.expected_sha256, args.operator,
                                    confirm_unencumbered_thr=args.confirm_unencumbered_thr)
        elif args.action == "prepare-thr":
            result = thr_claim_preview(con, now)
            if not args.show_plan:
                result = {"sha256": result["sha256"], "status": "ready_for_review"}
        elif args.action == "review-sponsor-unlock":
            result = sponsored_unlock_preview(con, now, funding)
            if not args.show_plan:
                result["plan"] = {key: value for key, value in result["plan"].items()
                                  if key not in ("beneficiary_id", "treasury_wallet")}
        elif args.action == "reserve-sponsor-unlock":
            if not args.expected_sha256:
                raise ValueError("expected_sha256_required")
            result = reserve_sponsored_unlock(
                con, now, funding, args.expected_sha256, args.operator,
                confirm_sponsored_unlock=args.confirm_sponsored_unlock,
            )
        elif args.action == "sponsor-unlock-status":
            result = sponsored_unlock_status(con)
            if not args.show_plan:
                result.pop("pledge_id", None)
                result.pop("reservation_id", None)
                result.pop("beneficiary_id", None)
        elif args.action == "claim-thr":
            result = claim_thr(con, now, _gross_thr(data, wallet), funding, args.expected_sha256,
                               args.operator, confirm_unencumbered_thr=args.confirm_unencumbered_thr)
        elif args.action == "status":
            result = {"settled": is_settled(con, now)}
        else:
            chain = _json(data / "phantom_tx_chain.json")
            if not isinstance(chain, list):
                raise ValueError("invalid_chain")
            if args.action == "inspect-thr":
                result = thr_receipt_preview(con, now, chain, args.tx_id)
                if not args.show_plan:
                    result = {"sha256": result["sha256"], "status": "verified"}
            else:
                result = record_thr(con, now, chain, args.tx_id,
                                    args.expected_sha256, args.operator)
        con.execute("COMMIT")
        print(json.dumps(result, indent=2, sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
        if con is not None and con.in_transaction:
            con.execute("ROLLBACK")
        code = str(exc) if isinstance(exc, ValueError) and str(exc).replace("_", "").isalnum() else "settlement_failed"
        raise SystemExit(code) from None
    finally:
        if con is not None:
            con.close()


if __name__ == "__main__":
    main()

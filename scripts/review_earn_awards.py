"""Local operator tool; no wallet access or payout. See docs/EARN_FESTIVE_AWARDS.md."""
import argparse
from pathlib import Path
import json
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.earn_award_review import review, record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="existing local Earn SQLite database")
    parser.add_argument("--record", action="store_true", help="record review only; never pays")
    parser.add_argument("--expected-sha256")
    parser.add_argument("--operator", help="non-secret operator audit label")
    args = parser.parse_args()
    if args.record and (not args.expected_sha256 or not args.operator):
        parser.error("--record requires --expected-sha256 and --operator")
    path = args.db.resolve(strict=True)
    if not path.is_file():
        parser.error("database must be an existing file")
    uri = path.as_uri() + ("?mode=rw" if args.record else "?mode=ro")
    con = sqlite3.connect(uri, uri=True, timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE" if args.record else "BEGIN")
        now = int(time.time())
        if args.record:
            output = record(con, now, args.expected_sha256, args.operator)
        else:
            result = review(con, now)
            plan = result["plan"]
            # Keep account IDs and receipt references out of terminal logs.
            output = {"campaign_id": plan["campaign_id"], "sha256": result["sha256"],
                      "blockers": plan["blockers"],
                      "winners": [{k: v for k, v in w.items() if k != "earn_user_id"}
                                  for w in plan["winners"]],
                      "status": "review_only"}
        con.execute("COMMIT")
        print(json.dumps(output, indent=2, ensure_ascii=False))
    except (ValueError, sqlite3.Error) as exc:
        if con.in_transaction:
            con.execute("ROLLBACK")
        # Do not log paths, SQL or account data.
        code = str(exc) if isinstance(exc, ValueError) and str(exc).replace("_", "").isalnum() else "database_review_failed"
        raise SystemExit(code) from None
    finally:
        con.close()


if __name__ == "__main__":
    main()

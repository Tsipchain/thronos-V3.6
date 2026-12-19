"""Schedule a future 30-day Earn season in the existing local database."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.earn_seasons import schedule


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--campaign-id", required=True)
    parser.add_argument("--start", required=True, help="ISO 8601 timestamp with timezone")
    parser.add_argument("--operator", required=True, help="non-secret operator audit label")
    parser.add_argument("--approve-schedule", action="store_true", required=True)
    args = parser.parse_args()
    try:
        start = datetime.fromisoformat(args.start.replace("Z", "+00:00"))
        if start.utcoffset() is None or start.microsecond:
            raise ValueError
        timestamp = int(start.timestamp())
    except (ValueError, OverflowError):
        parser.error("--start must include a timezone and whole seconds")
    path = args.db.resolve(strict=True)
    if not path.is_file():
        parser.error("database must be an existing file")
    con = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE")
        # Require the existing Earn schema; never initialize a new database.
        con.execute("SELECT earn_user_id FROM earn_accounts LIMIT 0")
        result = schedule(con, args.campaign_id, timestamp, timestamp + 30 * 86400,
                          args.operator, int(time.time()))
        con.execute("COMMIT")
        print(json.dumps(result))
    except (ValueError, sqlite3.Error) as exc:
        if con.in_transaction:
            con.execute("ROLLBACK")
        code = str(exc) if isinstance(exc, ValueError) and str(exc).replace("_", "").isalnum() else "schedule_failed"
        raise SystemExit(code) from None
    finally:
        con.close()


if __name__ == "__main__":
    main()

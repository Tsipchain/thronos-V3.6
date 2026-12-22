"""Record provisional, nonspendable contest awards on an authorized local host."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.earn_contest_advance import advance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--operator", required=True, help="non-secret audit label")
    parser.add_argument("--authorize-pending-advance", action="store_true", required=True)
    parser.add_argument("--approve-provisional", action="store_true")
    args = parser.parse_args()
    path = args.db.resolve(strict=True)
    if not path.is_file():
        parser.error("existing database required")
    con = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE")
        result = advance(con, int(time.time()), args.expected_sha256, args.operator,
                         approve_provisional=args.approve_provisional)
        con.execute("COMMIT")
        print(json.dumps(result))
    except (ValueError, sqlite3.Error) as exc:
        if con.in_transaction:
            con.execute("ROLLBACK")
        code = str(exc) if isinstance(exc, ValueError) and str(exc).replace("_", "").isalnum() else "advance_failed"
        raise SystemExit(code) from None
    finally:
        con.close()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Read-only audit for historical BTC pledge credit projections.

This command never edits balances, chain files, SQLite, or pledge records.  It
reports canonical duplicate outpoints and legacy records that cannot be
reliably matched because they predate the v1 ``network/genesis_hash/vout``
identity.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from collections import defaultdict
from typing import Any


def audit_chain(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, list):
        raise ValueError("chain file must contain a JSON list")

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    legacy: list[dict[str, Any]] = []
    pledge_count = 0
    for index, item in enumerate(value):
        if not isinstance(item, dict) or item.get("type") != "btc_pledge":
            continue
        pledge_count += 1
        txid = str(item.get("btc_txid") or "").lower()
        network = str(item.get("network") or "").lower()
        genesis = str(item.get("genesis_hash") or "").lower()
        vout = item.get("vout")
        if not txid or not network or not genesis or vout is None:
            legacy.append({"index": index, "tx_id": item.get("tx_id"), "btc_txid": txid, "reason": "missing_canonical_identity"})
            # Same-tx legacy entries are ambiguous and therefore still grouped
            # for manual review; they are never automatically reversed.
            key = f"legacy|{txid or index}"
        else:
            key = f"{network}|{genesis}|{txid}|{int(vout)}"
        groups[key].append({"index": index, "tx_id": item.get("tx_id"), "thr_address": item.get("thr_address"), "thr_amount": item.get("thr_amount")})

    duplicates = [
        {"identity": key, "records": records}
        for key, records in sorted(groups.items())
        if len(records) > 1
    ]
    return {
        "chain_file": os.path.abspath(path),
        "pledge_records": pledge_count,
        "canonical_duplicate_groups": [item for item in duplicates if not item["identity"].startswith("legacy|")],
        "legacy_ambiguous_groups": [item for item in duplicates if item["identity"].startswith("legacy|")],
        "legacy_records_requiring_review": legacy,
        "automatic_reversals": 0,
        "read_only": True,
    }


def audit_sqlite(path: str) -> dict[str, Any]:
    if not path or not os.path.exists(path):
        return {"sqlite_file": os.path.abspath(path) if path else None, "events": 0, "duplicates": [], "available": False}
    conn = sqlite3.connect(path)
    try:
        try:
            rows = conn.execute(
                "SELECT identity_key, COUNT(*) FROM btc_pledge_credit_events GROUP BY identity_key HAVING COUNT(*) > 1"
            ).fetchall()
            count = conn.execute("SELECT COUNT(*) FROM btc_pledge_credit_events").fetchone()[0]
        except sqlite3.OperationalError:
            return {"sqlite_file": os.path.abspath(path), "events": 0, "duplicates": [], "available": False}
        return {
            "sqlite_file": os.path.abspath(path),
            "events": count,
            "duplicates": [{"identity": row[0], "count": row[1]} for row in rows],
            "available": True,
        }
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit BTC pledge duplicates without changing state")
    parser.add_argument("--chain", default=os.path.join(os.getenv("DATA_DIR", "data"), "phantom_tx_chain.json"))
    parser.add_argument("--sqlite", default=os.path.join(os.getenv("DATA_DIR", "data"), "ledger.sqlite3"))
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()
    report = {
        "chain": audit_chain(args.chain) if os.path.exists(args.chain) else {"chain_file": os.path.abspath(args.chain), "missing": True, "read_only": True},
        "sqlite": audit_sqlite(args.sqlite),
    }
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

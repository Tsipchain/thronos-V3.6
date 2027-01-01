"""Generate a test notary key, initialize a separate ledger, or run the loopback pilot."""
import argparse
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .app import (
    ATTESTATION_DOMAIN, NETWORK, PILOT_DB_ID, SCHEMA, canonical, create_app, digest, token_hash,
)


def private_write(path, data):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)


def initialize(path, notary_public_key):
    public_key = bytes.fromhex(notary_public_key)
    Ed25519PublicKey.from_public_bytes(public_key)
    path.mkdir(mode=0o700)
    invites = {role: secrets.token_urlsafe(32) for role in ("owner", "heir-60", "heir-40")}
    policy = {
        "network": NETWORK,
        "case_id": secrets.token_hex(16),
        "version": 1,
        "asset": "THR_TEST",
        "estate_microunits": 100_000_000,
        "shares_bps": {"heir-60": 6000, "heir-40": 4000},
        "activation_fees": {"BTC_TEST_SAT": 1000, "THR_TEST": 1_000_000},
        "wallet_pledge_microunits": 2_000_000,
        "notary_public_key": public_key.hex(),
    }
    db_path = path / "pilot.sqlite3"
    private_write(db_path, b"")
    con = sqlite3.connect(db_path)
    try:
        con.executescript(SCHEMA)
        con.execute(f"PRAGMA application_id={PILOT_DB_ID}")
        con.execute("INSERT INTO estate VALUES (?, ?, ?, 'draft', 0)",
                    (policy["case_id"], canonical(policy).decode(), token_hash(invites["owner"])))
        for heir, bps in policy["shares_bps"].items():
            con.execute("INSERT INTO heirs (id,share_bps,token) VALUES (?, ?, ?)",
                        (heir, bps, token_hash(invites[heir])))
        opening = [
            ("fixture:estate", "THR_TEST", "fixture", "escrow", policy["estate_microunits"]),
            ("fixture:activation-thr", "THR_TEST", "fixture", "owner", policy["activation_fees"]["THR_TEST"]),
            ("fixture:activation-btc", "BTC_TEST_SAT", "fixture", "owner", policy["activation_fees"]["BTC_TEST_SAT"]),
        ]
        con.executemany("INSERT INTO ledger VALUES (?, ?, ?, ?, ?)", opening)
        con.commit()
    finally:
        con.close()
    private_write(path / "policy.json", canonical(policy))
    private_write(path / "invites.json", json.dumps(invites, indent=2).encode())
    return policy, invites


def notarize(policy, key, decision, now=None):
    if (policy["network"] != NETWORK or key.public_key().public_bytes_raw().hex() != policy["notary_public_key"]
            or decision not in ("approve", "freeze")):
        raise ValueError("Unexpected pilot policy, decision, or test notary key.")
    now = int(time.time()) if now is None else now
    statement = {
        "domain": ATTESTATION_DOMAIN, "network": NETWORK, "case_id": policy["case_id"],
        "policy_sha256": digest(canonical(policy)), "decision": decision,
        "issued_at": now, "expires_at": now + 3600,
    }
    return {"statement": statement, "signature": key.sign(canonical(statement)).hex()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    key = commands.add_parser("notary-key", help="Run on the test notary node")
    key.add_argument("key_file", type=Path)
    init = commands.add_parser("init")
    init.add_argument("state_dir", type=Path)
    init.add_argument("public_key")
    sign = commands.add_parser("notarize", help="Run on the test notary node")
    sign.add_argument("policy", type=Path)
    sign.add_argument("key_file", type=Path)
    sign.add_argument("decision", choices=("approve", "freeze"))
    sign.add_argument("output", type=Path)
    run = commands.add_parser("serve")
    run.add_argument("state_dir", type=Path)
    args = parser.parse_args()
    if args.command == "notary-key":
        signer = Ed25519PrivateKey.generate()
        private_write(args.key_file, signer.private_bytes_raw())
        print(signer.public_key().public_bytes_raw().hex())
    elif args.command == "init":
        initialize(args.state_dir, args.public_key)
        print(f"Pilot initialized in {args.state_dir}. Keep invites.json private.")
    elif args.command == "notarize":
        policy = json.loads(args.policy.read_text())
        key = Ed25519PrivateKey.from_private_bytes(args.key_file.read_bytes())
        private_write(args.output, canonical(notarize(policy, key, args.decision)))
        print(f"Signed test statement: {args.output}")
    else:
        if not Path(__file__).with_name("static").joinpath("wallet.bundle.js").is_file():
            raise SystemExit("Build the browser bundle before serving (npm ci && npm run build).")
        create_app(args.state_dir / "pilot.sqlite3").run(host="127.0.0.1", port=8765, debug=False)


if __name__ == "__main__":
    main()

"""Isolated Legacy pilot. All balances are fixture balances in its own SQLite ledger."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed, encode_dss_signature
from flask import Flask, jsonify, request
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    UserVerificationRequirement,
)

NETWORK = "thronos-legacy-testnet-pilot"
PILOT_DB_ID = 0x544C4759
ATTESTATION_DOMAIN = "thronos/legacy/notary/pilot-v1"
SCHEMA = """
CREATE TABLE estate (
    id TEXT PRIMARY KEY, policy TEXT NOT NULL, owner_token TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('draft','active','frozen')),
    approved_until INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE attestations (
    digest TEXT PRIMARY KEY, statement TEXT NOT NULL, received_at INTEGER NOT NULL
);
CREATE TABLE heirs (
    id TEXT PRIMARY KEY, share_bps INTEGER NOT NULL, token TEXT NOT NULL UNIQUE,
    credential_id BLOB UNIQUE, credential_key BLOB, sign_count INTEGER
);
CREATE TABLE challenges (
    id TEXT PRIMARY KEY, heir TEXT NOT NULL REFERENCES heirs(id),
    action TEXT NOT NULL, value BLOB NOT NULL,
    expires_at INTEGER NOT NULL, wallet_digest BLOB, wallet TEXT
);
CREATE TABLE ledger (
    ref TEXT PRIMARY KEY, asset TEXT NOT NULL, source TEXT NOT NULL,
    destination TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount > 0),
    CHECK(source <> destination)
);
CREATE TABLE claims (
    heir TEXT PRIMARY KEY REFERENCES heirs(id), wallet TEXT NOT NULL UNIQUE,
    gross INTEGER NOT NULL, pledge INTEGER NOT NULL, net INTEGER NOT NULL,
    CHECK(gross = pledge + net)
);
"""


class Rejected(Exception):
    def __init__(self, code: str, status: int = 409):
        self.code, self.status = code, status


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def token_hash(token: str) -> str:
    return digest(token.encode("ascii"))


@contextmanager
def database(path: Path, *, write: bool = True):
    con = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=rw", uri=True,
                          isolation_level=None, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        if con.execute("PRAGMA application_id").fetchone()[0] != PILOT_DB_ID:
            raise Rejected("pilot_database_required", 503)
        con.execute("PRAGMA foreign_keys=ON")
        if not write:
            con.execute("PRAGMA query_only=ON")
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def balance(con, account, asset):
    return con.execute(
        """SELECT COALESCE(SUM(CASE WHEN destination=? THEN amount ELSE -amount END), 0)
           FROM ledger WHERE asset=? AND (destination=? OR source=?)""",
        (account, asset, account, account),
    ).fetchone()[0]


def transfer(con, ref, asset, source, destination, amount):
    if amount <= 0 or balance(con, source, asset) < amount:
        raise Rejected("insufficient_pilot_funds")
    con.execute("INSERT INTO ledger VALUES (?, ?, ?, ?, ?)",
                (ref, asset, source, destination, amount))


def estate(con):
    return con.execute("SELECT * FROM estate").fetchone()


def require_approved(row):
    if row["state"] != "active" or row["approved_until"] <= int(time.time()):
        raise Rejected("notary_approval_required")


def wallet_address(pub: bytes) -> str:
    if len(pub) != 33 or pub[0] not in (2, 3):
        raise ValueError("expected compressed Wallet V1 public key")
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), pub)
    return "THR" + hashlib.new("ripemd160", hashlib.sha256(pub).digest()).hexdigest().upper()


def check_wallet_proof(payload, wallet, expected_digest):
    try:
        public_key = bytes.fromhex(payload["public_key"])
        signature = bytes.fromhex(payload["wallet_signature"])
        if len(signature) != 64 or wallet_address(public_key) != wallet:
            raise ValueError("wallet mismatch")
        r = int.from_bytes(signature[:32], "big")
        s = int.from_bytes(signature[32:], "big")
        key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), public_key)
        key.verify(encode_dss_signature(r, s), expected_digest, ec.ECDSA(Prehashed(hashes.SHA256())))
    except (InvalidSignature, ValueError, TypeError, KeyError) as exc:
        raise Rejected("wallet_proof_invalid", 400) from exc


def challenge(con, heir, action, wallet=None):
    if (action == "register") != (heir["credential_id"] is None):
        raise Rejected("credential_state_changed")
    now = int(time.time())
    con.execute("DELETE FROM challenges WHERE expires_at<=?", (now,))
    if con.execute("SELECT COUNT(*) FROM challenges WHERE heir=?", (heir["id"],)).fetchone()[0] >= 12:
        raise Rejected("too_many_pending_challenges", 429)
    challenge_id, value = secrets.token_urlsafe(24), secrets.token_bytes(32)
    wallet_digest = None
    if wallet:
        row = estate(con)
        policy = json.loads(row["policy"])
        wallet_digest = hashlib.sha256(canonical({
            "network": NETWORK, "action": "receive-and-reserve",
            "policy": digest(row["policy"].encode()), "heir": heir["id"],
            "wallet": wallet, "challenge": bytes_to_base64url(value),
            "pledge": policy["wallet_pledge_microunits"],
        })).digest()
    con.execute("INSERT INTO challenges VALUES (?, ?, ?, ?, ?, ?, ?)",
                (challenge_id, heir["id"], action, value, now + 180, wallet_digest, wallet))
    return {"id": challenge_id, "value": value, "wallet_digest": wallet_digest}


def pending(con, body, heir, action):
    recorded = con.execute(
        "SELECT * FROM challenges WHERE id=? AND heir=? AND action=? AND expires_at>?",
        (body.get("challenge_id"), heir["id"], action, int(time.time())),
    ).fetchone()
    if recorded is None:
        raise Rejected("challenge_missing_or_used", 400)
    return recorded


def create_app(db_path, origin="http://localhost:8765"):
    db_path = Path(db_path)
    parsed = urlsplit(origin)
    rp_id = parsed.hostname
    if (not rp_id or parsed.username or parsed.password or parsed.path or parsed.query
            or parsed.fragment or (parsed.scheme != "https"
                                   and (parsed.scheme != "http" or rp_id != "localhost"))):
        raise ValueError("Use an HTTPS origin or the localhost pilot origin.")
    with database(db_path, write=False):
        pass
    web = Flask(__name__, static_folder="static")
    web.config.update(MAX_CONTENT_LENGTH=64_000, TRUSTED_HOSTS=[rp_id])

    def json_body():
        value = request.get_json()
        if not isinstance(value, dict):
            raise Rejected("json_object_required", 400)
        return value

    def authenticate(con, *, owner=False):
        header = request.headers.get("Authorization", "")
        scheme, _, secret = header.partition(" ")
        if scheme.lower() != "bearer" or not secret.isascii() or not 30 <= len(secret) <= 128:
            raise Rejected("invite_required", 401)
        hashed = token_hash(secret)
        if owner:
            row = estate(con)
            if hmac.compare_digest(row["owner_token"], hashed):
                return row
        else:
            row = con.execute("SELECT * FROM heirs WHERE token=?", (hashed,)).fetchone()
            if row is not None:
                return row
        raise Rejected("invite_invalid", 403)

    @web.before_request
    def origin_check():
        if request.method == "POST" and request.headers.get("Origin") != origin:
            raise Rejected("origin_mismatch", 403)

    @web.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        return response

    @web.errorhandler(Rejected)
    def rejected(error):
        return jsonify(error=error.code), error.status

    @web.errorhandler(WebAuthnException)
    def webauthn_rejected(error):
        return jsonify(error="webauthn_verification_failed"), 400

    @web.get("/")
    def index():
        return web.send_static_file("index.html")

    @web.get("/api/policy")
    def policy():
        with database(db_path, write=False) as con:
            row = estate(con)
            details = json.loads(row["policy"])
            return jsonify(policy=details, state=row["state"],
                           notary_approved=row["approved_until"] > int(time.time())
                           and row["state"] == "active")

    @web.post("/api/activate")
    def activate():
        body = json_body()
        with database(db_path) as con:
            row = authenticate(con, owner=True)
            policy = json.loads(row["policy"])
            if body.get("accept_test_fees") != policy["activation_fees"]:
                raise Rejected("fee_quote_not_accepted", 400)
            if row["state"] == "frozen":
                raise Rejected("estate_frozen")
            if row["state"] == "draft":
                for asset, amount in policy["activation_fees"].items():
                    transfer(con, f"activation:{asset}", asset, "owner", "fees", amount)
                con.execute("UPDATE estate SET state='active' WHERE id=?", (row["id"],))
            return jsonify(state="active", fees=policy["activation_fees"])

    @web.post("/api/attest")
    def attest():
        body = json_body()
        with database(db_path) as con:
            row = estate(con)
            policy = json.loads(row["policy"])
            statement = body.get("statement")
            now = int(time.time())
            try:
                required = {"domain", "network", "case_id", "policy_sha256",
                            "decision", "issued_at", "expires_at"}
                if (set(body) != {"statement", "signature"} or not isinstance(statement, dict)
                        or set(statement) != required):
                    raise ValueError("fields")
                issued, expires = statement["issued_at"], statement["expires_at"]
                if (statement["domain"] != ATTESTATION_DOMAIN or statement["network"] != NETWORK
                        or statement["case_id"] != row["id"]
                        or statement["policy_sha256"] != digest(row["policy"].encode())
                        or statement["decision"] not in ("approve", "freeze")
                        or type(issued) is not int or type(expires) is not int
                        or not issued <= now < expires or expires - issued > 3600):
                    raise ValueError("statement")
                signer = ed25519.Ed25519PublicKey.from_public_bytes(
                    bytes.fromhex(policy["notary_public_key"]))
                signer.verify(bytes.fromhex(body["signature"]), canonical(statement))
            except (InvalidSignature, ValueError, TypeError, KeyError) as exc:
                raise Rejected("notary_attestation_invalid", 400) from exc
            if row["state"] != "active":
                raise Rejected("estate_not_active")
            state = "frozen" if statement["decision"] == "freeze" else "active"
            approved_until = 0 if state == "frozen" else max(expires, row["approved_until"])
            record = canonical(body)
            con.execute("INSERT OR IGNORE INTO attestations VALUES (?, ?, ?)",
                        (digest(record), record.decode(), now))
            con.execute("UPDATE estate SET state=?,approved_until=? WHERE id=?",
                        (state, approved_until, row["id"]))
            return jsonify(state=state, notary_approved=approved_until > now)

    @web.get("/api/me")
    def identity():
        with database(db_path, write=False) as con:
            heir = authenticate(con)
            claim = con.execute("SELECT * FROM claims WHERE heir=?", (heir["id"],)).fetchone()
            return jsonify(heir=heir["id"], share_bps=heir["share_bps"],
                           registered=heir["credential_id"] is not None,
                           claim=dict(claim) if claim else None)

    @web.post("/api/register/options")
    def registration_options():
        with database(db_path) as con:
            heir = authenticate(con)
            ceremony = challenge(con, heir, "register")
            options = generate_registration_options(
                rp_id=rp_id, rp_name="THRONOS Legacy pilot",
                user_id=heir["id"].encode(), user_name=heir["id"],
                challenge=ceremony["value"],
                authenticator_selection=AuthenticatorSelectionCriteria(
                    user_verification=UserVerificationRequirement.REQUIRED),
            )
            return jsonify(challenge_id=ceremony["id"], options=json.loads(options_to_json(options)))

    @web.post("/api/register/finish")
    def register():
        body = json_body()
        with database(db_path) as con:
            heir = authenticate(con)
            if heir["credential_id"] is not None:
                raise Rejected("credential_already_enrolled")
            ceremony = pending(con, body, heir, "register")
            credential = body.get("credential")
            if not isinstance(credential, dict):
                raise Rejected("credential_required", 400)
            verified = verify_registration_response(
                credential=credential, expected_challenge=ceremony["value"],
                expected_rp_id=rp_id, expected_origin=origin, require_user_verification=True,
            )
            if con.execute("SELECT 1 FROM heirs WHERE credential_id=?",
                           (verified.credential_id,)).fetchone():
                raise Rejected("credential_bound_to_another_heir")
            con.execute("UPDATE heirs SET credential_id=?,credential_key=?,sign_count=? WHERE id=?",
                        (verified.credential_id, verified.credential_public_key,
                         verified.sign_count, heir["id"]))
            con.execute("DELETE FROM challenges WHERE heir=? AND action='register'", (heir["id"],))
            return jsonify(registered=True)

    @web.post("/api/claim/options")
    def claim_options():
        body = json_body()
        try:
            wallet = wallet_address(bytes.fromhex(body["public_key"]))
        except (ValueError, KeyError, TypeError) as exc:
            raise Rejected("wallet_public_key_invalid", 400) from exc
        with database(db_path) as con:
            heir = authenticate(con)
            row = estate(con)
            require_approved(row)
            policy = json.loads(row["policy"])
            if type(body.get("accept_pledge")) is not int or body["accept_pledge"] != policy["wallet_pledge_microunits"]:
                raise Rejected("pledge_quote_not_accepted", 400)
            previous = con.execute("SELECT * FROM claims WHERE heir=?", (heir["id"],)).fetchone()
            if previous:
                return jsonify(receipt=dict(previous), existing=True)
            ceremony = challenge(con, heir, "claim", wallet)
            options = generate_authentication_options(
                rp_id=rp_id, challenge=ceremony["value"],
                allow_credentials=[PublicKeyCredentialDescriptor(id=heir["credential_id"])],
                user_verification=UserVerificationRequirement.REQUIRED,
            )
            return jsonify(challenge_id=ceremony["id"], options=json.loads(options_to_json(options)),
                           wallet=wallet, wallet_digest=ceremony["wallet_digest"].hex())

    @web.post("/api/claim/finish")
    def claim():
        body = json_body()
        with database(db_path) as con:
            heir = authenticate(con)
            previous = con.execute("SELECT * FROM claims WHERE heir=?", (heir["id"],)).fetchone()
            if previous:
                return jsonify(receipt=dict(previous), existing=True)
            row = estate(con)
            require_approved(row)
            ceremony = pending(con, body, heir, "claim")
            credential = body.get("credential")
            try:
                if not isinstance(credential, dict):
                    raise ValueError("missing credential")
                if base64url_to_bytes(credential["id"]) != heir["credential_id"]:
                    raise ValueError("credential mismatch")
            except (ValueError, TypeError, KeyError) as exc:
                raise Rejected("wrong_heir_credential", 400) from exc
            verified = verify_authentication_response(
                credential=credential, expected_challenge=ceremony["value"],
                expected_rp_id=rp_id, expected_origin=origin,
                credential_public_key=heir["credential_key"],
                credential_current_sign_count=heir["sign_count"], require_user_verification=True,
            )
            wallet = ceremony["wallet"]
            check_wallet_proof(body, wallet, ceremony["wallet_digest"])
            if con.execute("SELECT 1 FROM claims WHERE wallet=?", (wallet,)).fetchone():
                raise Rejected("wallet_bound_to_another_heir")
            policy = json.loads(row["policy"])
            gross = policy["estate_microunits"] * heir["share_bps"] // 10_000
            pledge = policy["wallet_pledge_microunits"]
            net = gross - pledge
            if net <= 0:
                raise Rejected("share_cannot_cover_pledge")
            ref = f'{row["id"]}:{heir["id"]}'
            transfer(con, f"{ref}:net", "THR_TEST", "escrow", wallet, net)
            transfer(con, f"{ref}:pledge", "THR_TEST", "escrow", f"pledge:{wallet}", pledge)
            con.execute("INSERT INTO claims VALUES (?, ?, ?, ?, ?)", (heir["id"], wallet, gross, pledge, net))
            con.execute("UPDATE heirs SET sign_count=? WHERE id=?", (verified.new_sign_count, heir["id"]))
            con.execute("DELETE FROM challenges WHERE heir=? AND action='claim'", (heir["id"],))
            return jsonify(receipt=dict(heir=heir["id"], wallet=wallet, gross=gross,
                                        pledge=pledge, net=net), existing=False)

    return web

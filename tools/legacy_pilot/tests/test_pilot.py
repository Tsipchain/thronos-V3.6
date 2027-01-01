import hashlib
import json
import secrets
from concurrent.futures import ThreadPoolExecutor

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed, decode_dss_signature
from webauthn.helpers import bytes_to_base64url

from tools.legacy_pilot.app import balance, create_app, database
from tools.legacy_pilot.cli import initialize, notarize

ORIGIN = "http://localhost:8765"
RP_HASH = hashlib.sha256(b"localhost").digest()


@pytest.fixture
def pilot(tmp_path):
    key = ed25519.Ed25519PrivateKey.generate()
    policy, invites = initialize(tmp_path / "pilot", key.public_key().public_bytes_raw().hex())
    db = tmp_path / "pilot" / "pilot.sqlite3"
    return create_app(db), db, key, policy, invites


def post(app, path, data, invite=None, origin=ORIGIN):
    headers = {"Origin": origin}
    if invite:
        headers["Authorization"] = "Bearer " + invite
    with app.test_client() as client:
        return client.post("/api/" + path, json=data, headers=headers)


def client_data(kind, challenge):
    return json.dumps({"type": kind, "challenge": challenge, "origin": ORIGIN,
                       "crossOrigin": False}).encode()


class TestAuthenticator:
    __test__ = False

    def __init__(self):
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = secrets.token_bytes(32)

    def credential(self, response):
        return {"id": bytes_to_base64url(self.credential_id),
                "rawId": bytes_to_base64url(self.credential_id), "type": "public-key",
                "response": {key: bytes_to_base64url(value) for key, value in response.items()}}

    def register(self, options):
        point = self.private_key.public_key().public_numbers()
        cose_key = {1: 2, 3: -7, -1: 1, -2: point.x.to_bytes(32, "big"),
                    -3: point.y.to_bytes(32, "big")}
        auth_data = (RP_HASH + b"\x45" + b"\x00" * 20
                     + len(self.credential_id).to_bytes(2, "big") + self.credential_id
                     + cbor2.dumps(cose_key))
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return self.credential(dict(clientDataJSON=client_data("webauthn.create", options["challenge"]),
                                    attestationObject=attestation))

    def assert_user(self, options, counter=1):
        content = client_data("webauthn.get", options["challenge"])
        received = RP_HASH + b"\x05" + counter.to_bytes(4, "big")
        signature = self.private_key.sign(received + hashlib.sha256(content).digest(), ec.ECDSA(hashes.SHA256()))
        return self.credential(dict(clientDataJSON=content, authenticatorData=received, signature=signature))


class Wallet:
    def __init__(self):
        self.private_key = ec.generate_private_key(ec.SECP256K1())
        self.public_key = self.private_key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint).hex()

    def sign(self, value):
        r, s = decode_dss_signature(self.private_key.sign(bytes.fromhex(value), ec.ECDSA(Prehashed(hashes.SHA256()))))
        return (r.to_bytes(32, "big") + s.to_bytes(32, "big")).hex()


def enroll(app, invite):
    token = TestAuthenticator()
    response = post(app, "register/options", {}, invite)
    assert response.status_code == 200
    options = response.json
    response = post(app, "register/finish", {
        "challenge_id": options["challenge_id"], "credential": token.register(options["options"]),
    }, invite)
    assert response.status_code == 200, response.json
    return token


def claim_data(app, policy, invite, authenticator, wallet):
    response = post(app, "claim/options", {"public_key": wallet.public_key,
                                          "accept_pledge": policy["wallet_pledge_microunits"]}, invite)
    assert response.status_code == 200, response.json
    session = response.json
    return dict(challenge_id=session["challenge_id"], credential=authenticator.assert_user(session["options"]),
                public_key=wallet.public_key, wallet_signature=wallet.sign(session["wallet_digest"]))


def activate(app, policy, owner):
    return post(app, "activate", {"accept_test_fees": policy["activation_fees"]}, owner)


def test_fee_activation_and_two_heirs_concurrent_retry(pilot):
    app, db, key, policy, invites = pilot
    assert activate(app, policy, invites["owner"]).status_code == 200
    assert activate(app, policy, invites["owner"]).status_code == 200
    assert post(app, "attest", notarize(policy, key, "approve")).json["notary_approved"]
    tokens = {heir: enroll(app, invites[heir]) for heir in ("heir-60", "heir-40")}
    proofs = {heir: claim_data(app, policy, invites[heir], tokens[heir], Wallet())
              for heir in tokens}

    def submit(heir):
        response = post(app, "claim/finish", proofs[heir], invites[heir])
        assert response.status_code == 200, response.json
        return response.json

    with ThreadPoolExecutor(max_workers=12) as executor:
        results = list(executor.map(submit, ["heir-60", "heir-40"] * 8))
    assert sum(not reply["existing"] for reply in results) == 2
    receipts = {reply["receipt"]["heir"]: reply["receipt"] for reply in results}
    assert [receipts[h]["net"] for h in ("heir-60", "heir-40")] == [58_000_000, 38_000_000]
    assert len({receipt["wallet"] for receipt in receipts.values()}) == 2
    with database(db, write=False) as con:
        assert con.execute("SELECT COUNT(*) FROM ledger WHERE ref LIKE 'activation:%'").fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM ledger WHERE source='escrow'").fetchone()[0] == 4
        assert balance(con, "escrow", "THR_TEST") == 0
        assert all(balance(con, f"pledge:{r['wallet']}", "THR_TEST") == 2_000_000 for r in receipts.values())


def test_authentication_custody_and_notary_guards(pilot):
    app, db, key, policy, invites = pilot
    assert post(app, "attest", notarize(policy, key, "approve")).json["error"] == "estate_not_active"
    assert post(app, "activate", {"accept_test_fees": {}}, invites["owner"]).status_code == 400
    assert post(app, "register/options", {}, invites["heir-60"], "http://localhost:8766").status_code == 403
    assert activate(app, policy, invites["owner"]).status_code == 200
    expired = notarize(policy, key, "approve", now=10)
    assert post(app, "attest", expired).json["error"] == "notary_attestation_invalid"
    wrong_case = notarize({**policy, "case_id": "other"}, key, "approve")
    assert post(app, "attest", wrong_case).json["error"] == "notary_attestation_invalid"
    assert post(app, "attest", notarize(policy, key, "approve")).status_code == 200
    invite = invites["heir-60"]
    authenticator = enroll(app, invite)
    wallet = Wallet()
    proof = claim_data(app, policy, invite, authenticator, wallet)
    bad_wallet_proof = {**proof, "wallet_signature": "00" * 64}
    assert post(app, "claim/finish", bad_wallet_proof, invite).json["error"] == "wallet_proof_invalid"
    assert post(app, "claim/finish", proof, invites["heir-40"]).json["error"] == "challenge_missing_or_used"
    assert post(app, "attest", notarize(policy, key, "freeze")).json["state"] == "frozen"
    assert post(app, "claim/finish", proof, invite).json["error"] == "notary_approval_required"
    with database(db, write=False) as con:
        assert balance(con, "escrow", "THR_TEST") == 100_000_000


def test_fee_failure_rolls_back_first_asset(pilot):
    app, db, _, policy, invites = pilot
    with database(db) as con:
        con.execute("DELETE FROM ledger WHERE ref='fixture:activation-thr'")
    failed = activate(app, policy, invites["owner"])
    assert failed.json["error"] == "insufficient_pilot_funds"
    with database(db, write=False) as con:
        assert balance(con, "fees", "BTC_TEST_SAT") == 0
        assert con.execute("SELECT state FROM estate").fetchone()[0] == "draft"

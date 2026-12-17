"""Existing signer contract regression: real synthetic Ed25519 signatures, no RPC."""
import copy
from datetime import datetime, timedelta, timezone
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from thronos_regtest_settlement.protocol import (
    approve_intent, issue_grant, verify_bundle, FRESH_APPROVAL_DOMAIN, FRESH_GRANT_DOMAIN,
)
from thronos_regtest_settlement.security import (
    ContractError, DOMAINS, b64u, digest_object, iso, public_key_bytes,
)
from thronos_regtest_settlement.rotation import registry_sha256

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
FRESH = "thronos-earn-regtest-v0550-fresh"


def make_case(fresh=True):
    registry = {"profile": "thronos-regtest-public-key-registry-v0.5.5.0" if fresh
                else "thronos-regtest-public-key-registry-v0.5.4.8",
                "network": "regtest", "keys": []}
    keys = {role: Ed25519PrivateKey.generate() for role in ("operator", "authority", "receipt")}
    records = {}
    for role, key in keys.items():
        records[role] = {"role": role, "key_id": "test-" + role,
                         "identity": "test-" + role,
                         "public_key": b64u(public_key_bytes(key.public_key())),
                         "status": "active", "not_before": iso(NOW - timedelta(days=1)),
                         "not_after": iso(NOW + timedelta(days=1))}
        registry["keys"].append(records[role])
    intent = {
        "authorization_ref": "m2:" + "a"*64, "cashout_id": "test-only",
        "network": "regtest", "tip_height": 131, "tip_hash": "1"*64,
        "input_outpoint": {"txid": "2"*64, "vout": 0}, "input_amount_sat": 1_000_000,
        "input_confirmations": 6, "destination_address": "test-destination",
        "destination_script_hex": "0014" + "aa"*20, "payout_sat": 125_000,
        "change_address": "test-change", "change_script_hex": "0014" + "bb"*20,
        "change_amount_sat": 874_500, "fee_sat": 500, "max_fee_sat": 500,
        "fee_policy_id": "test", "prepared_psbt_sha256": "sha256:" + "3"*64,
        "unsigned_transaction_sha256": "sha256:" + "4"*64, "unsigned_txid": "5"*64,
        "reserve_domain": "test-reserve", "reserve_sat": 1_000_000,
        "protected_earn_reserve_sat": 999_599_154, "protected_earn_delta_sat": 0,
        "signer_identity": "test-receipt", "signer_key_id": "test-receipt",
        "operator_identity": "test-operator", "operator_key_id": "test-operator",
        "authority_key_id": "test-authority", "receipt_key_id": "test-receipt",
        "lease_id": "test-lease", "lease_expires_at": iso(NOW + timedelta(minutes=10)),
        "fence_token": 1, "single_executor_id": "test-executor",
    }
    scope = {"authority_domain_id": FRESH, "registry_sha256": registry_sha256(registry)} if fresh else {}
    approval = approve_intent(intent, keys["operator"], records["operator"],
                              now=NOW, expires_at=NOW + timedelta(minutes=8), **scope)
    issued = issue_grant(intent, approval, keys["authority"], records["authority"],
                         now=NOW, grant_seconds=120, **scope)
    bundle = {"profile": "thronos-regtest-integrated-settlement-bundle-v0.5.5.0-fresh" if fresh
              else "thronos-regtest-integrated-settlement-bundle-v0.5.4.8",
              "schema_version": 1, "network": "regtest", "intent": intent,
              "operator_approval": approval, "grant": issued["grant"]}
    return registry, keys, bundle


def resign(record, key, domain, hash_field):
    fields = {k: v for k, v in record.items() if k not in (hash_field, "signature")}
    h = digest_object(domain, fields)
    record[hash_field] = h
    record["signature"] = b64u(key.sign(domain + h.encode("ascii")))


class GrantContractTest(unittest.TestCase):
    def verify(self, registry, bundle, *, fresh=True, **kwargs):
        return verify_bundle(bundle, registry,
                             now=kwargs.pop("now", NOW + timedelta(seconds=1)),
                             expected_executor_id="test-executor", expected_fence=1,
                             expected_authority_domain_id=FRESH if fresh else None, **kwargs)

    def rejected(self, registry, bundle, code, **kwargs):
        with self.assertRaises(ContractError) as err:
            self.verify(registry, bundle, **kwargs)
        self.assertEqual(err.exception.code, code)

    def test_exact_fresh_and_legacy_contracts_remain_valid(self):
        for fresh in (True, False):
            with self.subTest(fresh=fresh):
                r, _, b = make_case(fresh)
                self.assertEqual(self.verify(r, b, fresh=fresh), b["intent"])

    def test_120_second_limit_checked_by_verifier_not_just_issuer(self):
        for fresh in (True, False):
            r, k, b = make_case(fresh)
            b["grant"]["expires_at"] = iso(NOW + timedelta(seconds=121))
            resign(b["grant"], k["authority"], FRESH_GRANT_DOMAIN if fresh else DOMAINS["grant"], "grant_hash")
            for historical in (False, True):
                with self.subTest(fresh=fresh, historical=historical):
                    self.rejected(r, b, "GRANT_LIFETIME_INVALID", fresh=fresh,
                                  allow_expired=historical,
                                  now=NOW + timedelta(seconds=240 if historical else 1))

    def test_validly_signed_contradictory_grant_fields_rejected(self):
        r, k, original = make_case()
        for field, value in {
            "lease_expires_at": iso(NOW + timedelta(minutes=9)),
            "lease_id": "other-lease", "fence_token": True,
            "single_executor_id": "other-executor", "reserve_domain": "other-reserve",
            "signer_identity": "other-signer", "signer_key_id": "other-signer-key",
            "receipt_key_id": "other-receipt-key", "binding_hash": "sha256:" + "0"*64,
        }.items():
            with self.subTest(field=field):
                b = copy.deepcopy(original)
                b["grant"][field] = value
                resign(b["grant"], k["authority"], FRESH_GRANT_DOMAIN, "grant_hash")
                self.rejected(r, b, "GRANT_BINDING_MISMATCH")

    def test_validly_signed_contradictory_operator_binding_rejected(self):
        r, k, original = make_case()
        for field, value in {"binding": {**original["intent"], "payout_sat": 125001},
                             "operator_identity": "other-operator", "network": "mainnet"}.items():
            with self.subTest(field=field):
                b = copy.deepcopy(original)
                b["operator_approval"][field] = value
                resign(b["operator_approval"], k["operator"], FRESH_APPROVAL_DOMAIN, "approval_hash")
                b["grant"]["operator_approval_hash"] = b["operator_approval"]["approval_hash"]
                resign(b["grant"], k["authority"], FRESH_GRANT_DOMAIN, "grant_hash")
                self.rejected(r, b, "OPERATOR_APPROVAL_BINDING_MISMATCH")

    def test_signed_grant_cannot_predate_operator_approval(self):
        r, k, b = make_case()
        b["grant"]["issued_at"] = iso(NOW - timedelta(seconds=1))
        b["grant"]["expires_at"] = iso(NOW + timedelta(seconds=119))
        resign(b["grant"], k["authority"], FRESH_GRANT_DOMAIN, "grant_hash")
        self.rejected(r, b, "OPERATOR_APPROVAL_EXPIRED")

    def test_expired_exact_bundle_history_only(self):
        r, _, b = make_case()
        late = NOW + timedelta(seconds=120)
        self.rejected(r, b, "GRANT_EXPIRED", now=late)
        self.assertEqual(self.verify(r, b, now=late, allow_expired=True), b["intent"])

    def test_unsigned_approval_extension_and_wrong_bundle_schema(self):
        r, _, original = make_case()
        b = copy.deepcopy(original)
        b["operator_approval"]["unverified_extension"] = "not signed"
        self.rejected(r, b, "APPROVAL_FIELDS_INVALID")
        b = copy.deepcopy(original)
        b["schema_version"] = True
        self.rejected(r, b, "BUNDLE_SCHEMA_INVALID")

    def test_role_key_reuse_even_with_distinct_aliases(self):
        r, k, b = make_case()
        # Synthetic registry only: deliberately duplicate public bytes while
        # retaining distinct role aliases, then sign updated registry binding.
        next(row for row in r["keys"] if row["role"] == "receipt")["public_key"] = (
            next(row for row in r["keys"] if row["role"] == "operator")["public_key"])
        b["operator_approval"]["registry_sha256"] = registry_sha256(r)
        resign(b["operator_approval"], k["operator"], FRESH_APPROVAL_DOMAIN, "approval_hash")
        b["grant"]["registry_sha256"] = registry_sha256(r)
        b["grant"]["operator_approval_hash"] = b["operator_approval"]["approval_hash"]
        resign(b["grant"], k["authority"], FRESH_GRANT_DOMAIN, "grant_hash")
        self.rejected(r, b, "KEY_ROLE_REUSE")


if __name__ == "__main__":
    unittest.main(verbosity=2)

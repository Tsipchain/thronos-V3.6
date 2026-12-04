"""P0-B Wallet V1 authorization regressions.

These tests use fixture secp256k1 keys only.  They never create or export a
production wallet key and never mutate a ledger balance.
"""

from __future__ import annotations

import sys
import threading
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed
from flask import Flask

import wallet_v1_handlers as handlers
from wallet_v1_authorization import (
    AUTH_DOMAIN,
    WalletV1AuthorizationError,
    WalletV1AuthorizationStore,
    canonical_json_v1,
    challenge_bytes,
    derived_address,
    verify_compact_signature,
    validate_challenge_proof,
)
from wallet_v1_blueprint import register_wallet_v1_routes
from wallet_v1_address_derivation import derive_thronos_address
import wallet_v1_production_final as wallet_v1_prod


class DummyRedis:
    def exists(self, _key):
        return False

    def setex(self, _key, _ttl, _value):
        return True


def keypair():
    private = ec.generate_private_key(ec.SECP256K1())
    public = private.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.CompressedPoint,
    ).hex()
    return private, public, derive_thronos_address(public)


def sign_challenge(private, challenge):
    digest = __import__('hashlib').sha256(challenge_bytes(challenge)).digest()
    return private.sign(digest, ec.ECDSA(Prehashed(hashes.SHA256()))).hex()


def sign_compact(private, payload):
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    digest = hashlib.sha256(payload).digest()
    der = private.sign(digest, ec.ECDSA(Prehashed(hashes.SHA256())))
    r, s = decode_dss_signature(der)
    return f'{r:064x}{s:064x}'


def make_app(monkeypatch, tmp_path):
    bind_file = tmp_path / 'bindings.json'
    monkeypatch.setattr(handlers, 'WALLET_V1_PUBLIC_KEY_BINDINGS_FILE', bind_file)
    monkeypatch.setattr(wallet_v1_prod, 'init_wallet_v1', lambda *args, **kwargs: None)
    monkeypatch.setitem(
        sys.modules,
        'server',
        SimpleNamespace(validate_effective_auth=lambda address, secret, _pass: (secret == 'owner-secret', {}, None if secret == 'owner-secret' else 'invalid_auth')),
    )
    app = Flask(__name__)
    register_wallet_v1_routes(app, redis_client=DummyRedis(), sqlite_path=str(tmp_path / 'ledger.sqlite3'))
    return app


def test_missing_or_empty_repair_token_is_fail_closed(monkeypatch, tmp_path):
    app = make_app(monkeypatch, tmp_path)
    monkeypatch.delenv('WALLET_V1_REPAIR_TOKEN', raising=False)
    response = app.test_client().post('/api/v1/wallet/migration/repair', json={'old_address': 'OLD', 'new_v1_address': 'NEW'})
    assert response.status_code == 503
    assert response.get_json()['error'] == 'repair_token_not_configured'

    monkeypatch.setenv('WALLET_V1_REPAIR_TOKEN', '   ')
    response = app.test_client().post('/api/v1/wallet/migration/repair', json={'old_address': 'OLD', 'new_v1_address': 'NEW'})
    assert response.status_code == 503
    assert response.get_json()['error'] == 'repair_token_not_configured'


def test_invalid_pop_and_address_mismatch_are_rejected(monkeypatch, tmp_path):
    app = make_app(monkeypatch, tmp_path)
    client = app.test_client()
    _, public, key_address = keypair()
    canonical = 'THR' + 'A' * 40

    challenge = client.post('/api/v1/wallet/authorization/challenge', json={
        'canonical_v1_address': canonical,
        'purpose': 'wallet_v1_key_binding',
    }).get_json()['challenge']

    bad = client.post('/api/v1/wallet/bind_public_key', json={
        'address': canonical,
        'credential_lookup_address': canonical,
        'public_key': public,
        'auth_secret': 'owner-secret',
        'new_key_address': key_address,
        'pop_challenge_id': challenge['challenge_id'],
        'pop_signature': '00',
    })
    assert bad.status_code == 403
    assert bad.get_json()['error'] == 'invalid_proof_of_possession'

    private2, public2, key_address2 = keypair()
    challenge2 = client.post('/api/v1/wallet/authorization/challenge', json={
        'canonical_v1_address': canonical,
        'purpose': 'wallet_v1_key_binding',
    }).get_json()['challenge']
    mismatch = client.post('/api/v1/wallet/bind_public_key', json={
        'address': canonical,
        'credential_lookup_address': canonical,
        'public_key': public2,
        'auth_secret': 'owner-secret',
        'new_key_address': key_address,
        'pop_challenge_id': challenge2['challenge_id'],
        'pop_signature': sign_challenge(private2, challenge2),
    })
    assert mismatch.status_code == 400
    assert mismatch.get_json()['error'] == 'new_key_address_mismatch'


def test_pop_binding_is_persistent_and_conflicting_rekey_is_rejected(monkeypatch, tmp_path):
    app = make_app(monkeypatch, tmp_path)
    monkeypatch.setenv('WALLET_V1_REPAIR_TOKEN', 'repair-secret')
    client = app.test_client()
    private, public, key_address = keypair()
    canonical = 'THR' + 'B' * 40

    ownership = WalletV1AuthorizationStore.from_environment(tmp_path / 'bindings.json')
    challenge = client.post('/api/v1/wallet/authorization/challenge', json={
        'canonical_v1_address': canonical,
        'purpose': 'wallet_v1_key_binding',
    }).get_json()['challenge']
    first = client.post('/api/v1/wallet/bind_public_key', json={
        'address': canonical,
        'credential_lookup_address': canonical,
        'public_key': public,
        'new_key_address': key_address,
        'auth_secret': 'owner-secret',
        'pop_challenge_id': challenge['challenge_id'],
        'pop_signature': sign_challenge(private, challenge),
    })
    assert first.status_code == 200, first.get_json()
    assert first.get_json()['ok'] is True

    restarted = WalletV1AuthorizationStore.from_environment(tmp_path / 'bindings.json')
    assert restarted.get_binding(canonical)['public_key'] == public

    private2, public2, key_address2 = keypair()
    challenge2 = client.post('/api/v1/wallet/authorization/challenge', json={
        'canonical_v1_address': canonical,
        'purpose': 'wallet_v1_key_binding',
    }).get_json()['challenge']
    conflict = client.post('/api/v1/wallet/bind_public_key', json={
        'address': canonical,
        'credential_lookup_address': canonical,
        'public_key': public2,
        'new_key_address': key_address2,
        'auth_secret': 'owner-secret',
        'pop_challenge_id': challenge2['challenge_id'],
        'pop_signature': sign_challenge(private2, challenge2),
    })
    assert conflict.status_code == 409
    assert conflict.get_json()['error'] == 'binding_already_exists'
    assert restarted.get_binding(canonical)['public_key'] == public


def test_challenge_replay_and_expiry_are_durable(monkeypatch, tmp_path):
    now = [datetime(2026, 12, 4, 9, 0, tzinfo=UTC)]
    store = WalletV1AuthorizationStore(tmp_path / 'auth.sqlite3', clock=lambda: now[0])
    private, public, key_address = keypair()
    canonical = 'THR' + 'C' * 40
    challenge = store.create_challenge(canonical, 'wallet_v1_key_binding', ttl_seconds=1)
    assert validate_challenge_proof(store, challenge['challenge_id'], canonical, public, sign_challenge(private, challenge), key_address)[0]['challenge_id'] == challenge['challenge_id']
    with pytest.raises(WalletV1AuthorizationError, match='challenge_replayed'):
        validate_challenge_proof(store, challenge['challenge_id'], canonical, public, sign_challenge(private, challenge), key_address)

    expired = store.create_challenge(canonical, 'wallet_v1_key_binding', ttl_seconds=1)
    now[0] += timedelta(seconds=1)
    with pytest.raises(WalletV1AuthorizationError, match='challenge_expired'):
        validate_challenge_proof(store, expired['challenge_id'], canonical, public, sign_challenge(private, expired), key_address)


def test_concurrent_first_binding_has_one_winner(tmp_path):
    private1, public1, address1 = keypair()
    private2, public2, address2 = keypair()
    del private1, private2
    canonical = 'THR' + 'D' * 40
    barrier = threading.Barrier(2)
    results = []

    def worker(public, address):
        store = WalletV1AuthorizationStore(tmp_path / 'concurrent.sqlite3')
        barrier.wait()
        try:
            results.append(store.register_binding(canonical, {
                'public_key': public,
                'public_key_address': address,
                'credential_lookup_address': canonical,
                'bound_at': '2026-12-04T09:00:00Z',
                'proof_hash': 'sha256:' + public[-64:],
            }))
        except WalletV1AuthorizationError as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=worker, args=(public1, address1)), threading.Thread(target=worker, args=(public2, address2))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert sum(isinstance(item, tuple) and item[1] is False for item in results) == 1
    assert results.count('binding_already_exists') == 1
    winner = WalletV1AuthorizationStore(tmp_path / 'concurrent.sqlite3').get_binding(canonical)
    assert winner['public_key'] in {public1, public2}


def test_compact_financial_signature_is_real_cryptography():
    private, public, _address = keypair()
    payload = b'{"action":"send","nonce":"n-1"}'
    digest = __import__('hashlib').sha256(payload).digest()
    der = private.sign(digest, ec.ECDSA(Prehashed(hashes.SHA256())))
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    r, s = decode_dss_signature(der)
    compact = f'{r:064x}{s:064x}'
    assert verify_compact_signature(public, compact, payload, domain=b'')
    assert not verify_compact_signature(public, '00' * 64, payload, domain=b'')


def test_financial_verifier_binds_crypto_key_not_caller_branch(monkeypatch, tmp_path):
    """A caller cannot turn a bound signer into a direct signer by editing metadata."""
    import server

    owner_private, _owner_public, canonical = keypair()
    del owner_private
    signer_private, signer_public, signer_address = keypair()
    binding_file = tmp_path / 'bindings.json'
    monkeypatch.setattr(server, 'WALLET_V1_PUBLIC_KEY_BINDINGS_FILE', binding_file)
    monkeypatch.setenv('WALLET_V1_AUTH_DB', str(tmp_path / 'authority.sqlite3'))
    WalletV1AuthorizationStore.from_environment(binding_file).register_binding(canonical, {
        'public_key': signer_public,
        'public_key_address': signer_address,
        'credential_lookup_address': canonical,
        'bound_at': '2026-12-04T09:00:00Z',
        'proof_hash': 'sha256:' + '1' * 64,
    })

    signing_payload = {
        'action': 'send',
        'canonical_v1_address': canonical,
        'payload': {'amount': '1.0', 'to': canonical},
        'timestamp': '2026-12-04T09:00:00Z',
        'nonce': 'n-1',
    }
    signing_bytes = json.dumps(signing_payload, ensure_ascii=False, separators=(',', ':')).encode()
    request = {
        **signing_payload,
        'public_key': signer_public,
        'signature': sign_compact(signer_private, signing_bytes),
        'signature_format': 'compact_secp256k1_hex',
        'bound_key_address': signer_address,
        'signing_payload_hash': hashlib.sha256(signing_bytes).hexdigest(),
    }

    ok, details = server.verify_wallet_v1_signed_request(request, 'send')
    assert ok is True, details
    assert details['is_bound_signer'] is True

    tampered = dict(request, signature='00' * 64)
    ok, details = server.verify_wallet_v1_signed_request(tampered, 'send')
    assert ok is False
    assert details['error'] == 'invalid_wallet_v1_signature'

    forged_branch = dict(request, bound_key_address=canonical)
    ok, details = server.verify_wallet_v1_signed_request(forged_branch, 'send')
    assert ok is False
    assert details['error'] == 'bound_key_address_mismatch'

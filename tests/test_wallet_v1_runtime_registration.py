import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask
import wallet_v1_blueprint
import wallet_v1_handlers
import wallet_v1_production_final as wallet_v1_prod
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed
from wallet_v1_authorization import challenge_bytes
from wallet_v1_address_derivation import derive_thronos_address


def _app(monkeypatch):
    app = Flask(__name__)
    monkeypatch.setattr(wallet_v1_prod, 'init_wallet_v1', lambda *a, **k: None)
    wallet_v1_blueprint.register_wallet_v1_routes(app, redis_client=object(), node_role='master', read_only=False, sqlite_path='/tmp/db.sqlite')
    return app


def test_tx_send_still_executes(monkeypatch):
    app = _app(monkeypatch)
    monkeypatch.setattr(wallet_v1_prod, 'NODE_ROLE', 'master')
    monkeypatch.setattr(wallet_v1_prod, 'READ_ONLY', False)
    monkeypatch.setattr(wallet_v1_prod, 'verify_signed_transaction_core', lambda _tx: (True, ''))
    monkeypatch.setattr(wallet_v1_handlers, 'require_active_thr_address', lambda _a: True)
    called = {}
    monkeypatch.setattr(wallet_v1_handlers, 'execute_verified_signed_transfer', lambda tx: (called.setdefault('n', tx.get('nonce')) and ({'ok': True}, 200, {'Content-Type': 'application/json'})))
    r = app.test_client().post('/api/v1/tx/send', json={'tx': {'from':'A','to':'B','amount':1,'token':'THR','nonce':'n','timestamp':1}})
    assert r.status_code == 200
    assert called['n'] == 'n'


def test_repair_requires_token(monkeypatch):
    app = _app(monkeypatch)
    monkeypatch.setenv('WALLET_V1_REPAIR_TOKEN', 'secret')
    r = app.test_client().post('/api/v1/wallet/migration/repair', json={'old_address':'A','new_v1_address':'B'})
    assert r.status_code == 401


def test_status_requires_token(monkeypatch):
    app = _app(monkeypatch)
    monkeypatch.setenv('WALLET_V1_REPAIR_TOKEN', 'secret')
    r = app.test_client().post('/api/v1/wallet/migration/status', json={'old_address':'A'})
    assert r.status_code == 401


def test_status_returns_record_and_no_mutation(monkeypatch):
    app = _app(monkeypatch)
    monkeypatch.setenv('WALLET_V1_REPAIR_TOKEN', 'secret')
    rec = {
        'old_address': 'OLD',
        'new_v1_address': 'NEW',
        'status': 'completed',
        'admission_only': False,
        'assets_migrated': True,
        'migration_tx': {'tx_id': 'm1', 'legacy_secret': 'x', 'privateKey': 'y'}
    }
    monkeypatch.setattr(wallet_v1_handlers, 'resolve_migration', lambda old: rec if old == 'OLD' else None)
    c = app.test_client()
    r = c.post('/api/v1/wallet/migration/status', json={'old_address':'OLD'}, headers={'X-Repair-Token':'secret'})
    assert r.status_code == 200
    body = r.get_json()
    assert body['new_v1_address'] == 'NEW'
    assert body['migration_tx'] == 'm1'
    assert 'repair_tx_id' in body
    assert 'moved_token_count' in body
    assert 'remaining_old_token_count' in body
    assert 'ecosystem_bindings_repaired' in body
    assert 'music_bindings_repaired' in body
    dumped = str(body)
    assert 'legacy_secret' not in dumped
    assert 'privateKey' not in dumped


def test_status_not_found(monkeypatch):
    app = _app(monkeypatch)
    monkeypatch.setenv('WALLET_V1_REPAIR_TOKEN', 'secret')
    monkeypatch.setattr(wallet_v1_handlers, 'resolve_migration', lambda _old: None)
    r = app.test_client().post('/api/v1/wallet/migration/status', json={'old_address':'MISS'}, headers={'X-Repair-Token':'secret'})
    assert r.status_code == 404
    assert r.get_json().get('error') == 'migration_record_not_found'


def test_public_key_binding_requires_legacy_auth_proof(monkeypatch, tmp_path):
    app = _app(monkeypatch)
    monkeypatch.setattr(wallet_v1_handlers, 'WALLET_V1_PUBLIC_KEY_BINDINGS_FILE', tmp_path / 'bindings.json')
    monkeypatch.setattr(wallet_v1_handlers, 'resolve_migration', lambda old: {'old_address': old, 'new_v1_address': 'THR' + 'A' * 40})
    import types
    monkeypatch.setitem(sys.modules, 'server', types.SimpleNamespace(validate_effective_auth=lambda *_args: (False, {}, 'missing_auth_secret')))
    res = app.test_client().post('/api/v1/wallet/bind_public_key', json={
        'address': 'THR' + 'A' * 40,
        'credential_lookup_address': 'THR' + 'B' * 40,
        'public_key': '02' + '1' * 64,
    })
    assert res.status_code == 400
    assert res.get_json()['error'] == 'missing_auth_secret'


def test_public_key_binding_rejects_arbitrary_takeover(monkeypatch, tmp_path):
    app = _app(monkeypatch)
    monkeypatch.setattr(wallet_v1_handlers, 'WALLET_V1_PUBLIC_KEY_BINDINGS_FILE', tmp_path / 'bindings.json')
    monkeypatch.setattr(wallet_v1_handlers, 'resolve_migration', lambda _old: None)
    import types
    monkeypatch.setitem(sys.modules, 'server', types.SimpleNamespace(validate_effective_auth=lambda *_args: (True, {}, None)))
    res = app.test_client().post('/api/v1/wallet/bind_public_key', json={
        'address': 'THR' + 'A' * 40,
        'credential_lookup_address': 'THR' + 'B' * 40,
        'public_key': '02' + '1' * 64,
        'auth_secret': 'legacy-secret',
    })
    assert res.status_code == 403
    assert res.get_json()['error'] == 'credential_lookup_address_mismatch'


def test_public_key_binding_persists_for_migrated_wallet(monkeypatch, tmp_path):
    app = _app(monkeypatch)
    bind_file = tmp_path / 'bindings.json'
    monkeypatch.setattr(wallet_v1_handlers, 'WALLET_V1_PUBLIC_KEY_BINDINGS_FILE', bind_file)
    old = 'THR' + 'B' * 40
    private = ec.derive_private_key(1, ec.SECP256K1())
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint).hex()
    new = derive_thronos_address(public)
    monkeypatch.setattr(wallet_v1_handlers, 'resolve_migration', lambda candidate: {'old_address': old, 'new_v1_address': new} if candidate == old else None)
    import types
    monkeypatch.setitem(sys.modules, 'server', types.SimpleNamespace(validate_effective_auth=lambda addr, secret, _passphrase: (addr == old and secret == 'legacy-secret', {}, None if secret == 'legacy-secret' else 'invalid_auth')))
    client = app.test_client()
    challenge = client.post('/api/v1/wallet/authorization/challenge', json={
        'canonical_v1_address': new,
        'purpose': 'wallet_v1_key_binding',
    }).get_json()['challenge']
    digest = __import__('hashlib').sha256(challenge_bytes(challenge)).digest()
    signature = private.sign(digest, ec.ECDSA(Prehashed(hashes.SHA256()))).hex()
    res = client.post('/api/v1/wallet/bind_public_key', json={
        'address': new,
        'credential_lookup_address': old,
        'public_key': public,
        'new_key_address': new,
        'auth_secret': 'legacy-secret',
        'pop_challenge_id': challenge['challenge_id'],
        'pop_signature': signature,
    })
    assert res.status_code == 200
    body = res.get_json()
    assert body['ok'] is True
    assert body['binding']['address'] == new
    assert body['binding']['credential_lookup_address'] == old
    assert bind_file.exists()

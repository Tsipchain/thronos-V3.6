from __future__ import annotations

import json
import sqlite3

import pytest
from flask import Flask

import services.d3lfoi_security as security
from services.d3lfoi_security import D3lfoiAuthError, D3lfoiSecurityStore


class Clock:
    value = 1_800_000_000

    def __call__(self):
        return self.value


@pytest.fixture
def auth(tmp_path, monkeypatch):
    monkeypatch.setattr(security, "PBKDF2_ROUNDS", 10_000)
    clock = Clock()
    store = D3lfoiSecurityStore(tmp_path / "d3lfoi-auth.db", clock=clock)
    store.provision("operator-one", "correct horse battery staple 47", "operator")
    return store, clock


def login(store, clock, username="operator-one", password="correct horse battery staple 47", nonce="login-nonce-abcdefghijkl"):
    return store.login(username, password, timestamp=str(clock.value), nonce=nonce, route="/api/admin/login")


def authorize_read(store, token, *, nonce="fresh-read-nonce-abcdefghijkl", timestamp=None):
    return store.authorize("d3lfoi:read", token=token, csrf="",
        timestamp=str(timestamp if timestamp is not None else store.clock()), nonce=nonce,
        method="GET", route="/api/admin/ai/health")


def test_role_scope_blocks_governance_escalation(auth):
    store, clock = auth
    token, csrf, _ = login(store, clock)
    principal = authorize_read(store, token)
    assert principal.role == "operator"
    with pytest.raises(D3lfoiAuthError, match="role_forbidden"):
        store.authorize("d3lfoi:governance", token=token, csrf="", timestamp="", nonce="", method="POST", route="/api/admin/pytheia/control")


def test_mutating_request_requires_fresh_nonce_csrf_and_rejects_replay(auth):
    store, clock = auth
    token, csrf, _ = login(store, clock)
    args = dict(token=token, csrf=csrf, timestamp=str(clock.value), nonce="one-write-nonce-abcdefghijkl", method="POST", route="/api/admin/ai/chat")
    store.authorize("d3lfoi:chat", **args)
    with pytest.raises(D3lfoiAuthError, match="request_replayed"):
        store.authorize("d3lfoi:chat", **args)
    with pytest.raises(D3lfoiAuthError, match="csrf_rejected"):
        store.authorize("d3lfoi:chat", token=token, csrf="wrong", timestamp=str(clock.value), nonce="another-write-nonce-abcdefghijk", method="POST", route="/api/admin/ai/chat")


def test_read_requests_require_fresh_nonce_and_reject_replay_or_expiry(auth):
    store, clock = auth
    token, _, _ = login(store, clock)
    args = dict(token=token, csrf="", timestamp=str(clock.value), nonce="read-once-nonce-abcdefghijkl",
                method="GET", route="/api/admin/ai/health")
    store.authorize("d3lfoi:read", **args)
    with pytest.raises(D3lfoiAuthError, match="request_replayed"):
        store.authorize("d3lfoi:read", **args)
    with pytest.raises(D3lfoiAuthError, match="request_expired"):
        store.authorize("d3lfoi:read", token=token, csrf="", timestamp=str(clock.value - 61),
                        nonce="expired-read-nonce-abcdefghijkl", method="GET", route="/api/admin/ai/health")
    with pytest.raises(D3lfoiAuthError, match="request_nonce_required"):
        store.authorize("d3lfoi:read", token=token, csrf="", timestamp="", nonce="",
                        method="GET", route="/api/admin/ai/health")
    results = [event["result"] for event in store.audit_events()]
    assert results.count("request_replayed") == 1
    assert results.count("request_expired") == 1
    assert results.count("request_nonce_required") == 1


def test_expired_login_request_and_expired_session_fail_closed(auth):
    store, clock = auth
    with pytest.raises(D3lfoiAuthError, match="request_expired"):
        store.login("operator-one", "correct horse battery staple 47", timestamp=str(clock.value - 61), nonce="expired-login-nonce-abcdefgh", route="/api/admin/login")
    token, csrf, expires = login(store, clock)
    clock.value = expires
    with pytest.raises(D3lfoiAuthError, match="session_expired_or_revoked"):
        store.authorize("d3lfoi:read", token=token, csrf=csrf, timestamp="", nonce="", method="GET", route="/api/admin/ai/health")


def test_login_replay_rotation_and_revocation_invalidate_sessions(auth):
    store, clock = auth
    token, csrf, _ = login(store, clock)
    with pytest.raises(D3lfoiAuthError, match="request_replayed"):
        login(store, clock)
    store.provision("operator-one", "replacement passphrase with enough length", "operator", replace_existing=True)
    with pytest.raises(D3lfoiAuthError, match="session_expired_or_revoked"):
        store.authorize("d3lfoi:read", token=token, csrf=csrf, timestamp="", nonce="", method="GET", route="/api/admin/ai/health")
    token2, csrf2, _ = store.login("operator-one", "replacement passphrase with enough length", timestamp=str(clock.value), nonce="fresh-login-nonce-abcdefghijk", route="/api/admin/login")
    store.revoke("operator-one", actor="local-admin")
    with pytest.raises(D3lfoiAuthError, match="session_expired_or_revoked"):
        store.authorize("d3lfoi:read", token=token2, csrf=csrf2, timestamp="", nonce="", method="GET", route="/api/admin/ai/health")


def test_bad_password_short_password_and_unauthorized_role_are_rejected(auth):
    store, clock = auth
    with pytest.raises(D3lfoiAuthError, match="invalid_credentials"):
        login(store, clock, password="incorrect passphrase value 123")
    with pytest.raises(D3lfoiAuthError, match="credential_policy_rejected"):
        store.provision("new-user", "too short", "security_admin")
    with pytest.raises(D3lfoiAuthError, match="role_change_requires_separate_approval"):
        store.provision("operator-one", "replacement passphrase with enough length", "security_admin", replace_existing=True)


def test_audit_has_no_raw_credentials_and_tamper_fails_on_restart(auth, tmp_path):
    store, clock = auth
    login(store, clock)
    events = store.audit_events()
    serialized = json.dumps(events)
    assert "correct horse battery staple" not in serialized
    assert "operator-one" not in serialized
    with sqlite3.connect(store.db_path) as con:
        con.execute("DROP TRIGGER d3lfoi_audit_no_update")
        con.execute("UPDATE d3lfoi_audit SET event_json='{}' WHERE seq=1")
    with pytest.raises(D3lfoiAuthError, match="audit_chain_broken"):
        D3lfoiSecurityStore(store.db_path, clock=clock)


def test_registry_state_detects_substitution_on_restart(auth):
    store, clock = auth
    with sqlite3.connect(store.db_path) as con:
        con.execute("UPDATE d3lfoi_credentials SET role='security_admin' WHERE username='operator-one'")
    with pytest.raises(D3lfoiAuthError, match="credential_registry_rollback_or_tamper"):
        D3lfoiSecurityStore(store.db_path, clock=clock)


def test_d3lfoi_blueprint_rejects_secret_query_and_unauthenticated_access(tmp_path, monkeypatch):
    from delphi_admin import delphi_bp

    monkeypatch.setenv("THRONOS_D3LFOI_AUTH_DB", str(tmp_path / "routes.db"))
    app = Flask("d3lfoi-security-test")
    app.register_blueprint(delphi_bp, url_prefix="/api/delphi")
    client = app.test_client()
    assert client.get("/api/delphi/health").status_code == 401
    response = client.get("/api/delphi/health?secret=must-not-be-accepted")
    assert response.status_code == 400
    assert response.get_json()["error"] == "credential_query_parameter_rejected"
    for query in ("password=credential", "token=bearer", "api_key=credential"):
        response = client.get("/api/delphi/health?" + query)
        assert response.status_code == 400
        assert response.get_json()["error"] == "credential_query_parameter_rejected"


def test_monolith_rejects_legacy_admin_secret_query_globally():
    app = Flask("admin-secret-query-guard-test")
    app.before_request(security.reject_admin_secret_query_parameter)
    app.add_url_rule("/legacy", view_func=lambda: "route should not see the credential")
    client = app.test_client()
    for query in ("secret=value", "adminSecret=value", "admin_secret=value", "x-admin-secret=value"):
        response = client.get("/legacy?" + query)
        assert response.status_code == 400
        assert response.get_json()["error"] == "credential_query_parameter_rejected"


def test_d3lfoi_source_no_longer_accepts_admin_secret_query_or_logs():
    from pathlib import Path

    source = Path("delphi_admin.py").read_text(encoding="utf-8")
    template = Path("templates/d3lfoi_admin.html").read_text(encoding="utf-8")
    assert "request.args.get(\"secret\")" not in source
    assert "adminSecret" not in template
    assert "X-Admin-Secret" not in template
    assert "ADMIN_SECRET" not in template
    assert "X-D3lfoi-Timestamp" in template
    assert "X-D3lfoi-Nonce" in template

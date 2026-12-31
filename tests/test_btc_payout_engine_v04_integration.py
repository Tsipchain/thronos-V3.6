"""Executable loopback client/server tests for the isolated v0.4 boundary."""

from __future__ import annotations

import pytest

from tests.fixtures.btc_payout_engine_v04_reference import (
    BASE_PATH,
    EVIDENCE_HASH,
    ReferenceClient,
    ReferenceHttpError,
    ReferenceServer,
    ReferenceSigner,
    TERMS_HASH,
    TXID,
    VERSION,
)


@pytest.fixture()
def reference_server():
    server = ReferenceServer()
    server.start()
    try:
        yield server
    finally:
        server.close()


def test_loopback_server_isolated_and_poll_claim_renew(reference_server):
    assert reference_server.httpd.server_address[0] == "127.0.0.1"
    client = ReferenceClient(reference_server.base_url)
    poll = client.poll()
    assert poll["contract_version"] == VERSION
    assert poll["jobs"][0]["network"] == "regtest"
    claim = client.claim()
    assert claim["fence_token"] == 1
    renewed = client.renew(claim)
    assert renewed["fence_token"] == claim["fence_token"]
    detail = client.detail()
    assert detail["state"] == "signing_pending"
    with pytest.raises(ReferenceHttpError) as rpc_route:
        client.request("POST", f"{BASE_PATH}/rpc", body={})
    assert rpc_route.value.status == 404


def test_retry_reuses_idempotency_but_generates_a_new_nonce(reference_server):
    client = ReferenceClient(reference_server.base_url)
    first = client.claim("same-claim-idempotency")
    second = client.claim("same-claim-idempotency")
    assert first == second
    assert len(reference_server.state.used_nonces) == 2


def test_accepted_event_replay_survives_lease_expiry_but_stale_worker_cannot_mutate(reference_server):
    client = ReferenceClient(reference_server.base_url)
    first_claim = client.claim("claim-for-replay")
    accepted = client.event(first_claim, "event-replay-safe")
    reference_server.state.expire_lease()
    second_claim = client.claim("claim-after-expiry")
    assert second_claim["fence_token"] == first_claim["fence_token"] + 1

    replay = client.event(first_claim, "event-replay-safe")
    assert replay["duplicate"] is True
    assert replay["server_event_id"] == accepted["server_event_id"]

    with pytest.raises(ReferenceHttpError) as stale:
        client.event(first_claim, "new-event-from-stale-worker")
    assert stale.value.status == 409
    assert stale.value.body["error"]["code"] == "stale_fence_token"


def test_signer_boundary_rejects_obsolete_grant_and_duplicate_broadcast(reference_server):
    client = ReferenceClient(reference_server.base_url)
    signer = ReferenceSigner(reference_server.state)
    first_claim = client.claim("claim-for-signer")
    reference_server.state.expire_lease()
    second_claim = client.claim("claim-for-signer-after-expiry")

    with pytest.raises(PermissionError):
        signer.broadcast(first_claim["execution_grant"], "sha256:d47f31f28a5aff252f8e3558e09f70bdfd5077852f38fe0d37ce16008ebf85df")

    assert signer.broadcast(second_claim["execution_grant"], "sha256:d47f31f28a5aff252f8e3558e09f70bdfd5077852f38fe0d37ce16008ebf85df") == TXID
    with pytest.raises(PermissionError):
        signer.broadcast(second_claim["execution_grant"], "sha256:d47f31f28a5aff252f8e3558e09f70bdfd5077852f38fe0d37ce16008ebf85df")


def test_completed_job_remains_observable_and_reorg_does_not_need_a_lease(reference_server):
    client = ReferenceClient(reference_server.base_url)
    claim = client.claim("claim-for-reorg")
    confirming = {
        "contract_version": VERSION,
        "event_id": "event-six-confirmations",
        "event_type": "confirming",
        "cashout_id": "cashout_regtest_0001",
        "authorization_ref": "auth_regtest_0001",
        "lease_id": claim["lease_id"],
        "fence_token": claim["fence_token"],
        "terms_hash": TERMS_HASH,
        "observed_at": "2026-12-01T16:00:00Z",
        "payload": {
            "txid": TXID,
            "confirmations": 6,
            "block_height": 126,
            "block_hash": "33" * 32,
            "canonical": True,
            "evidence_hash": EVIDENCE_HASH,
        },
    }
    receipt = client.request("POST", f"{BASE_PATH}/jobs/cashout_regtest_0001/events", body=confirming)
    assert receipt["job_state"] == "completed"
    reference_server.state.expire_lease()
    observation = client.observe_reorg("observation-after-completion")
    assert observation["job_state"] == "reconciliation_required"
    assert client.detail()["state"] == "reconciliation_required"

    with pytest.raises(ReferenceHttpError) as no_local_approval:
        client.receipt("case-regtest-reorg-0001")
    assert no_local_approval.value.status == 404
    reference_server.state.approve_case("case-regtest-reorg-0001")
    backend_receipt = client.receipt("case-regtest-reorg-0001")
    assert backend_receipt["required_signers"] == 2
    assert backend_receipt["received_signers"] >= backend_receipt["required_signers"]

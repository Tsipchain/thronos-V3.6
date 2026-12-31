import concurrent.futures
from datetime import datetime, timezone
import json
import sqlite3

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from services.earn_account import (EarnAccountStore, _LEADERBOARD_START,
                                  _LEADERBOARD_END, _LEADERBOARD_CAMPAIGN)
from services.earn_contest_advance import advance
from services.earn_funded_awards import (
    preview, settle_thc, claim_thr, thr_claim_preview, record_thr, thr_receipt_preview,
    is_settled, verify_funding,
)
from services.earn_seasons import schedule, current_window

NOW = _LEADERBOARD_END + 86400
WALLET = "THR" + "A" * 40
WINNER = "THR" + "B" * 40


@pytest.fixture
def store(tmp_path, monkeypatch):
    s = EarnAccountStore(str(tmp_path / "earn.db"), "synthetic-identity-key")
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setenv("EARN_TREASURY_ATTESTOR_ED25519_PUBKEY", pub.hex())
    payload = {"domain": "thronos/earn/treasury-allocation/v1", "campaign_id": _LEADERBOARD_CAMPAIGN,
               "allocation_id": "test-allocation", "treasury_id": "treasury", "treasury_wallet": WALLET,
               "thc_available": "30000", "thr_available": "20", "evidence_sha256": "a"*64,
               "issued_at": NOW-1, "expires_at": NOW+300}
    sig = key.sign(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii"))
    s.test_key = key
    s.funding = {"payload": payload, "signature": sig.hex()}
    with s._tx() as c:
        for uid in ("one", "two", "three", "treasury"):
            c.execute("""INSERT INTO earn_accounts
                (earn_user_id,email,password_hash,email_verified,cpx_ext_user_id,created_at,updated_at)
                VALUES (?,?,?,1,?,?,?)""", (uid, uid+"@example.test", "unused", uid, NOW, NOW))
        c.execute("INSERT INTO earn_wallet_links VALUES (?,?,?,?)", (WALLET, "treasury", "key", NOW))
        for uid, amount, ts in (
            ("one", "300", _LEADERBOARD_START + 1),
            ("two", "200", _LEADERBOARD_START + 2),
            ("three", "100", _LEADERBOARD_START + 3),
            ("treasury", "30000", _LEADERBOARD_END + 1),
        ):
            c.execute("""INSERT INTO thc_ledger
                (entry_id,earn_user_id,source,source_ref,amount,state,created_at,updated_at)
                VALUES (?,?, 'cpx',?,?,'confirmed',?,?)""",
                ("entry_"+uid, uid, "ref_"+uid, amount, ts, ts))
            c.execute("INSERT INTO cpx_receipts VALUES (?,?,1,?,NULL,NULL,?,?,?)",
                      ("ref_"+uid, uid, amount, "entry_"+uid, ts, "{}"))
    return s


def plan(store):
    with store._tx() as c:
        return preview(c, NOW, "treasury", WALLET, "20", store.funding)


def settle(store, sha=None):
    sha = sha or plan(store)["sha256"]
    with store._tx() as c:
        return settle_thc(c, NOW, "treasury", WALLET, "20", store.funding, sha, "operator",
                          confirm_unencumbered_thr=True)


def test_funded_awards_are_separate_from_wallet_unlock(store):
    p = plan(store)
    assert not p["blockers"]
    assert p["plan"]["required_thc"] == "10000"
    assert "sponsor_unlock" not in p["plan"]
    assert "rank1_wallet" not in p["plan"]
    with store._tx() as c:
        advance(c, NOW, p["plan"]["review_sha256"], "operator")
    assert not settle(store, p["sha256"])["existing"]
    assert settle(store, p["sha256"])["existing"]
    with store._tx() as c:
        assert c.execute("SELECT COUNT(*) FROM earn_thc_debits WHERE source='funded_contest'").fetchone()[0] == 2
        assert store._available_thc_for_staking(c, "treasury") == 20000
        assert not is_settled(c, NOW)
        assert c.execute("SELECT COUNT(*) FROM earn_wallet_unlock_pledges").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM earn_thc_reservations").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM earn_contest_sponsorships").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM earn_funded_award_receipts WHERE kind='rank1_sponsorship'").fetchone()[0] == 0
    challenge = store.wallet_link_challenge("one", WINNER)
    store.complete_wallet_link(challenge_id=challenge["challenge_id"], earn_user_id="one",
                               wallet_address=WINNER, public_key="key")
    stamp = datetime.fromtimestamp(NOW, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    tx = {"type": "transfer", "status": "confirmed", "from": WALLET, "to": WINNER,
          "amount": 1, "tx_id": "tx-test", "timestamp": stamp}
    with store._tx() as c:
        claim = thr_claim_preview(c, NOW)
        assert claim_thr(c, NOW, "20", store.funding, claim["sha256"], "operator",
                         confirm_unencumbered_thr=True)["new_claim"]
        assert not claim_thr(c, NOW, "20", store.funding, claim["sha256"], "operator",
                             confirm_unencumbered_thr=True)["new_claim"]
        receipt = thr_receipt_preview(c, NOW, [tx], "tx-test")
        record_thr(c, NOW, [tx], "tx-test", receipt["sha256"], "operator")
        assert record_thr(c, NOW, [tx], "tx-test", receipt["sha256"], "operator")["existing"]
        assert is_settled(c, NOW)
        schedule(c, "festive", NOW + 10, NOW + 10 + 30*86400, "operator", NOW)
        assert current_window(c, NOW + 10)[0] == "festive"

def test_no_funding_no_clearance_or_dormant_debit(store):
    with store._tx() as c:
        c.execute("UPDATE thc_ledger SET state='pending' WHERE entry_id='entry_treasury'")
    assert "insufficient_verified_thc" in plan(store)["blockers"]
    with pytest.raises(ValueError, match="settlement_blocked"):
        settle(store)
    with store._tx() as c:
        assert c.execute("SELECT COUNT(*) FROM earn_thc_debits").fetchone()[0] == 0
        c.execute("UPDATE thc_ledger SET state='confirmed' WHERE entry_id='entry_treasury'")
        c.execute("INSERT INTO earn_dormancy_status (earn_user_id,is_dormant,updated_at) VALUES ('treasury',1,?)", (NOW,))
    assert "treasury_account_ineligible" in plan(store)["blockers"]


def test_approval_and_schedule_fail_closed(store):
    p = plan(store)
    with store._tx() as c:
        with pytest.raises(ValueError, match="unencumbered_thr_approval_required"):
            settle_thc(c, NOW, "treasury", WALLET, "20", store.funding, p["sha256"], "operator")
        with pytest.raises(ValueError, match="approval_changed"):
            settle_thc(c, NOW, "treasury", WALLET, "20", store.funding, "wrong", "operator",
                       confirm_unencumbered_thr=True)
        with pytest.raises(ValueError, match="original_awards_not_settled"):
            schedule(c, "festive", NOW+10, NOW+10+30*86400, "operator", NOW)
        assert "insufficient_gross_thr" in preview(c, NOW, "treasury", WALLET, "1", store.funding)["blockers"]


def test_funding_attestation_cannot_be_forged_or_reused_outside_scope(store):
    with pytest.raises(ValueError, match="treasury_attestation_invalid"):
        verify_funding({**store.funding, "signature": "00"*64}, NOW, "treasury", WALLET)
    with pytest.raises(ValueError, match="treasury_attestation_invalid"):
        verify_funding(store.funding, NOW+301, "treasury", WALLET)
    with pytest.raises(ValueError, match="treasury_attestation_invalid"):
        verify_funding(store.funding, NOW, "other", WALLET)


def test_concurrent_settlement_and_rollback(store):
    sha = plan(store)["sha256"]
    def run(_):
        return settle(store, sha)["existing"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run, range(4)))
    assert results.count(False) == 1 and results.count(True) == 3
    with store._tx() as c:
        assert c.execute("SELECT COUNT(*) FROM earn_thc_debits").fetchone()[0] == 2


def test_failure_rolls_back_all_legs(store):
    with store._tx() as c:
        c.execute("""CREATE TRIGGER fail_second BEFORE INSERT ON earn_thc_debits
            WHEN NEW.source_ref LIKE '%rank:3' BEGIN SELECT RAISE(ABORT,'fault'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        settle(store)
    with store._tx() as c:
        assert c.execute("SELECT COUNT(*) FROM earn_thc_debits").fetchone()[0] == 0
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='earn_funded_awards'").fetchone()


def test_chain_substitution_and_provider_reversal_block(store):
    with store._tx() as c:
        c.execute("INSERT INTO earn_wallet_links VALUES (?,?,?,?)", (WINNER, "one", "key", NOW))
    settle(store)
    stamp = datetime.fromtimestamp(NOW, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    tx = {"type": "transfer", "status": "confirmed", "from": WALLET, "to": WINNER,
          "amount": 1, "tx_id": "tx-test", "timestamp": stamp}
    with store._tx() as c:
        claim = thr_claim_preview(c, NOW)
        claim_thr(c, NOW, "20", store.funding, claim["sha256"], "operator", confirm_unencumbered_thr=True)
        for bad in ([tx, tx], [{**tx, "to": WALLET}], [{**tx, "amount": 2}],
                    [{**tx, "status": "pending"}], [{**tx, "timestamp": "bad"}]):
            with pytest.raises(ValueError):
                thr_receipt_preview(c, NOW, bad, "tx-test")
        p = thr_receipt_preview(c, NOW, [tx], "tx-test")
        record_thr(c, NOW, [tx], "tx-test", p["sha256"], "operator")
        assert is_settled(c, NOW)
        c.execute("UPDATE cpx_receipts SET status=0 WHERE trans_id='ref_one'")
        assert not is_settled(c, NOW)
        assert current_window(c, NOW)[0] != "festive"


def test_preflight_sponsor_retry_preserves_awards(store, tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    from scripts.earn_sponsor_preflight import review
    from services.earn_funded_awards import reserve_sponsored_unlock

    settle(store)
    cli = Path(__file__).resolve().parents[1] / "scripts/settle_earn_funded_awards.py"

    def status():
        return json.loads(subprocess.check_output([
            sys.executable, str(cli), "--db", str(tmp_path / "earn.db"),
            "--data-dir", str(tmp_path), "sponsor-unlock-status"]))["reserved"]

    def snapshot(c):
        return [list(map(tuple, c.execute("SELECT * FROM " + table + " ORDER BY rowid")))
                for table in ("thc_ledger", "earn_thc_debits", "earn_funded_award_receipts")]

    def signed(amount, expiry=NOW+300):
        payload = dict(store.funding["payload"], allocation_id="fresh", thc_available=amount, expires_at=expiry)
        data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return dict(payload=payload, signature=store.test_key.sign(data).hex())

    assert status() is False
    funding = signed("20025")
    with store._tx() as c:
        before = snapshot(c)
        c.execute("PRAGMA query_only=ON")
        assert review(c, NOW)["rank2_and_3_ledger_verified"]
        with pytest.raises(ValueError, match="fresh_allocation_required"):
            review(c, NOW, store.funding)
        with pytest.raises(ValueError, match="insufficient_attested_funding"):
            review(c, NOW, signed("10025"))
        with pytest.raises(ValueError, match="treasury_attestation_invalid"):
            review(c, NOW, dict(funding, signature="00"*64))
        with pytest.raises(ValueError, match="treasury_attestation_invalid"):
            review(c, NOW, signed("20025", NOW))
        sha = review(c, NOW, funding)["plan_sha256"]
        assert review(c, NOW, funding)["plan_sha256"] == sha
        assert snapshot(c) == before
    for retry in (False, True):
        with store._tx() as c:
            result = reserve_sponsored_unlock(c, NOW, funding, sha, "operator",
                                              confirm_sponsored_unlock=True)
            assert result["existing"] is retry
            assert snapshot(c) == before
            with pytest.raises(ValueError, match="already_reserved"):
                review(c, NOW)
        assert status() is True


@pytest.mark.parametrize("rank", [2, 3])
def test_preflight_missing_receipt_blocks_without_repair(store, rank):
    from scripts.earn_sponsor_preflight import review
    settle(store)
    with store._tx() as c:
        # Hide one immutable receipt in this connection only.
        c.execute(f"""CREATE TEMP VIEW earn_funded_award_receipts AS
                      SELECT * FROM main.earn_funded_award_receipts
                      WHERE kind != 'rank{rank}_thc'""")
        c.execute("PRAGMA query_only=ON")
        with pytest.raises(ValueError, match=f"check_rank{rank}_thc"):
            review(c, NOW)

"""Disposable Core 31 proposal-to-durable-ACK check. Never signs a payout."""
import argparse
import base64
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
import sys
import os
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests'), str(ROOT / 'tools/pair_a_ops1b/harness')]
import live_m2_b36 as live
import pair_a_probe as probe
import acceptance_control as diagnostics
from services.btc_observer import BtcObserverStore
from services.m1_verified_coordinator import M1V3WitnessClient, VerifiedSettlementCoordinator
from services.settlement_intent_m1 import _canonical, _sha256, load_local_pinned_settlement_policy
from thronos_regtest_settlement.witness import build_witness_server


def exercise(binary):
    with tempfile.TemporaryDirectory(prefix='thronos-m1-ack-') as tmp:
        folder = Path(tmp)
        with live.isolated_core(binary, folder) as (rpc, wallet):
            rpc.methods = rpc.methods | {'scantxoutset', 'utxoupdatepsbt'}
            chain = live.prepare_core(rpc, wallet)
            live.f.NOW = int(time.time())
            data = live.f.rig(folder)
            policy = replace(data['policy'], trusted_bootstrap_tip_height=chain['anchor_height'],
                trusted_bootstrap_tip_hash=chain['anchor_hash'],
                destination_script_allowlist=(chain['destination_script_hex'],),
                change_script_allowlist=(chain['change_script_hex'],))
            candidate = replace(data['candidate'], input_txid=chain['txid'], input_vout=chain['vout'],
                destination_script_hex=chain['destination_script_hex'], change_script_hex=chain['change_script_hex'])
            doc = _canonical(asdict(policy))
            pin = _sha256(b'thronos/m1/settlement-policy/v1\n' + doc)
            path = folder / 'policy.json'; path.write_bytes(doc)
            provider = load_local_pinned_settlement_policy(path, independently_pinned_fingerprint=pin)
            root = data['root_key'].public_key().public_bytes_raw()
            tls = probe.provision_tls(folder, '127.0.0.1')
            db = folder / 'witness.sqlite3'
            server = build_witness_server(str(db), '127.0.0.1', 0, *tls['server'][:2], tls['ca_file'],
                expected_m1_client_sha256=tls['m1'][2], expected_m2_client_sha256=tls['m2'][2],
                m1_root_public_key_b64=base64.b64encode(root).decode('ascii'),
                m1_root_fingerprint=_sha256(root), m1_policy_path=str(path), m1_policy_fingerprint=pin)
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            try:
                writer = M1V3WitnessClient(base_url='https://127.0.0.1:' + str(server.server_port),
                    ca_file=tls['ca_file'], ca_sha256=tls['ca_sha256'], server_cert_sha256=tls['server'][2],
                    client_cert=tls['m1'][0], client_key=tls['m1'][1], policy_identity=provider.policy_identity())
                coordinator = VerifiedSettlementCoordinator(provider=provider, trust_registry=data['trust_registry'],
                    store=BtcObserverStore(str(folder / 'coordinator.sqlite3')), witness=writer)
                publishers = []
                for i, (record, key) in enumerate(zip(data['registry_manifest']['keys'], data['keys'])):
                    evidence_key = live.EvidenceKey(**{**record, 'service_ids': tuple(record['service_ids'])})
                    source = live.BitcoinCoreRegtestSnapshotSource(live.ObserverRPC(rpc), service_id=live.f.SERVICE,
                        reserve_domain=live.f.RESERVE, accounting_domain=live.f.ACCOUNTING,
                        reserve_descriptor=chain['descriptor'], input_txid=chain['txid'], input_vout=chain['vout'],
                        reserve_state_source=live.SyntheticDomain(live.f.RESERVE),
                        accounting_source=live.SyntheticDomain(live.f.ACCOUNTING))
                    publisher = live.IndependentEvidencePublisher(source_id=evidence_key.source_id,
                        key_id=evidence_key.key_id, service_id=live.f.SERVICE, evidence_key=evidence_key,
                        signer=live.TestKeyHandle(key), snapshot_source=source,
                        store=BtcObserverStore(str(folder / ('publisher-' + str(i) + '.sqlite3'))), ttl_seconds=60)
                    publisher.publish(); publishers.append(publisher)
                now = int(time.time())
                breaker = live.f.make_breaker(data, changed_at=now-1, expires_at=now+90)
                proposal = coordinator.propose_from_sources(candidate, publishers, circuit_breaker=breaker, now=now)
                receipt = coordinator.durable_receipt(proposal.proposal_hash)
                if receipt['proposal_hash'] != proposal.proposal_hash or writer.read_all_checkpoints() != coordinator.store.m1_v3_snapshot()[0]:
                    raise RuntimeError('durable ACK mismatch')
            finally:
                server.shutdown(); thread.join(timeout=10); server.server_close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    binary = parser.add_mutually_exclusive_group(required=True)
    binary.add_argument('--bitcoind', type=Path)
    binary.add_argument('--core-dir', type=Path)
    args = parser.parse_args()
    path = args.bitcoind or args.core_dir / ('bitcoind.exe' if os.name == 'nt' else 'bitcoind')
    try:
        exercise(path.resolve(strict=True))
    except Exception as exc:
        diagnostics.report("ticket-proposal", exc)
        raise SystemExit(1) from None
    print('Disposable Core proposal to durable ACK: PASS')

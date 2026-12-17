"""Private live test harness, never imported from a production service."""
from __future__ import annotations

import base64
from contextlib import contextmanager, closing
from datetime import timedelta
import ipaddress
import json
from pathlib import Path
import threading
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID

from thronos_regtest_settlement import bootstrap as boot, registry as reg
from thronos_regtest_settlement.bitcoin import (
    verify_core_state, verify_core_decoded_psbt, verify_psbt,
    verify_signed_stage, verify_signed_raw,
)
from thronos_regtest_settlement.journal import DurableJournal
from thronos_regtest_settlement.protocol import (
    verify_bundle, make_receipt, verify_signed_receipt, make_settlement_event,
)
from thronos_regtest_settlement.rotation import registry_sha256
from thronos_regtest_settlement.security import ContractError, utc_now
from thronos_regtest_settlement.workflow import (
    _verify_receipt_signing_window, _verify_broadcast_witness_checkpoint,
)
from thronos_regtest_settlement.witness import SQLiteWitness, HttpsWitnessClient, build_witness_server


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def tls_for_execution(folder):
    """Dedicated execution CA and distinct certificate CN. No M1/M2 cert reuse."""
    folder.mkdir()
    now = utc_now()
    name = lambda cn: x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = name("Disposable M2 execution test CA")
    def builder(subject, public):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(ca_name)
                .public_key(public).serial_number(x509.random_serial_number())
                .not_valid_before(now-timedelta(days=1)).not_valid_after(now+timedelta(days=1)))
    ca = builder(ca_name, ca_key.public_key()).add_extension(
        x509.BasicConstraints(ca=True, path_length=0), critical=True).sign(ca_key, hashes.SHA256())
    ca_file = folder / "ca.pem"
    ca_file.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    import hashlib
    out = {"ca": str(ca_file), "pin": hashlib.sha256(ca_file.read_bytes()).hexdigest()}
    for label, cn in (("server", "localhost"), ("signer", "thronos-regtest-signer")):
        key = ec.generate_private_key(ec.SECP256R1())
        b = builder(name(cn), key.public_key()).add_extension(
            x509.BasicConstraints(ca=False, path_length=None), critical=True)
        b = b.add_extension(x509.ExtendedKeyUsage([
            ExtendedKeyUsageOID.SERVER_AUTH if label == "server" else ExtendedKeyUsageOID.CLIENT_AUTH]), False)
        if label == "server":
            b = b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
        cert = b.sign(ca_key, hashes.SHA256())
        cp, kp = folder / (label+".pem"), folder / (label+".key")
        cp.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        kp.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        kp.chmod(0o600)
        out[label] = (str(cp), str(kp))
    return out


@contextmanager
def execution_fixture(folder, registry, keys, records):
    # The release pin cannot be used with disposable test keys. Substitute
    # only fixture public pin VALUES in this subprocess, not verifier functions.
    # This never persists, and the original production sources are untouched.
    digest = registry_sha256(registry)
    require(digest != reg.PINNED_V0550_REGISTRY_SHA256, "operational registry forbidden")
    require(len({row["fingerprint"] for row in records.values()}) == 3, "fixture role key reuse")
    pins = dict(
        ROLE_IDENTITIES_V0550={role:(r["key_id"],r["identity"]) for role,r in records.items()},
        V0549_AUTHORITY_FINGERPRINT=records["authority"]["fingerprint"],
        V0550_OPERATOR_FINGERPRINT=records["operator"]["fingerprint"],
        V0550_RECEIPT_FINGERPRINT=records["receipt"]["fingerprint"],
        PINNED_V0550_REGISTRY_SHA256=digest,
        PINNED_V0550_MANIFEST_SHA256=registry["source_manifest_sha256"],
        PINNED_V0550_ARCHIVE_SHA256=registry["source_archive_sha256"],
    )
    testdir = folder / "execution"
    testdir.mkdir()
    paths = dict(path=testdir/"journal.sqlite", artifact_dir=testdir/"signed",
                 authority_id=boot.FRESH_AUTHORITY_ID, registry=registry)
    now = utc_now()
    with patch.multiple(reg, **pins), patch.object(boot,"PINNED_V0550_REGISTRY_SHA256",digest):
        genesis = boot.create_fresh_genesis_authorization(registry,keys["operator"],keys["authority"],
            now=now,expires_at=now+timedelta(minutes=5),debian_preflight={
                "state":"verified_never_initialized","candidate_for_fresh_genesis":True,
                "open_reservations":0,"witness_state":"uninitialized"})
        # The preflight above describes this empty fixture only; no Debian
        # machine or operational genesis was inspected or modified.
        db = testdir/"witness.sqlite"
        store = SQLiteWitness(db)
        try:
            store.initialize_fresh_genesis(genesis,registry,now=utc_now())
        finally:
            store.db.close()
        tls=tls_for_execution(testdir/"tls")
        server=build_witness_server(str(db),"127.0.0.1",0,*tls["server"],tls["ca"])
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            witness=HttpsWitnessClient("https://127.0.0.1:"+str(server.server_port),tls["ca"],*tls["signer"],tls["pin"])
            paths["witness"]=witness
            journal=DurableJournal(**paths,bootstrap=True,bootstrap_authorization=genesis)
            journal.close()
            print("DISPOSABLE DUAL-SIGNED GENESIS AND EXECUTION WITNESS: PASS",flush=True)
            print("SYNTHETIC RELEASE PIN VALUES ONLY; REAL PIN CHECKING ACTIVE",flush=True)
            from thronos_regtest_settlement.workflow import write_json_atomic
            registry_file=testdir/"registry.json"; pin_file=testdir/"registry-pin.json"
            write_json_atomic(registry_file,registry)
            write_json_atomic(pin_file,{"profile":"thronos-regtest-registry-pin-v0.5.5.0",
                "registry_sha256":digest,"source_manifest_sha256":registry["source_manifest_sha256"],
                "source_archive_sha256":registry["source_archive_sha256"]})
            config=dict(authority_id=boot.FRESH_AUTHORITY_ID,epoch=1,
                registry_file=str(registry_file),registry_pin_file=str(pin_file),
                journal_file=str(paths["path"]),signed_transaction_dir=str(paths["artifact_dir"]),
                witness_database=str(db),witness=dict(url=witness.base_url,ca_file=tls["ca"],
                    ca_sha256=tls["pin"],client_cert=tls["signer"][0],client_key=tls["signer"][1]),
                single_executor_id="test-executor",fence_token=1,
                bitcoin_wallet="thronos-regtest-singer",m2_regtest_execution={"signing":True,"broadcast":True})
            yield config, lambda: DurableJournal(**paths)
        finally:
            server.shutdown();thread.join(timeout=10);server.server_close()


def execute_payout(fixture, registry, keys, records, bundle, psbt, handoff,
                   verification_config, admitted, rpc, chain, rpc_type):
    from thronos_regtest_settlement import workflow as w
    from thronos_regtest_settlement.security import ContractError
    config, open_journal=fixture
    config.update(bitcoin_rpc_url="http://127.0.0.1:"+str(rpc.port),
                  bitcoin_cookie_file=str(rpc.cookie),m2_verification=verification_config)
    require(rpc.cookie.parent.name=="regtest" and rpc.cookie.parent.parent.name=="bitcoin",
            "expected isolated Core cookie")
    original=Path(config["journal_file"]).parent/"original.psbt"
    original.write_bytes(psbt)
    outbox=original.parent/"events.json"
    intent=bundle["intent"]; ref=intent["authorization_ref"]; txid=intent["unsigned_txid"]
    sign_confirm="SIGN REGTEST "+txid
    # Disabled mode cannot open a signing claim or wallet.
    disabled={**config,"m2_regtest_execution":{"signing":False,"broadcast":False}}
    try: w.sign_m2_psbt(disabled,handoff,bundle,original,keys["receipt"],explicit_confirmation=sign_confirm)
    except ContractError as exc: require(exc.code=="M2_REGTEST_EXECUTION_DISABLED","disabled gate error")
    else: raise RuntimeError("disabled signing accepted")
    # Legacy path remains blocked even when a local M2 config is present.
    try: w.sign_psbt(config,bundle,original,keys["receipt"],registry,explicit_confirmation=sign_confirm,witness=w.make_witness(config))
    except ContractError as exc: require(exc.code=="M2_EXECUTION_INTERLOCK","legacy gate error")
    else: raise RuntimeError("legacy signing accepted M2")
    # Inject a failure after the real walletprocesspsbt response has been
    # durably saved, but before finalizepsbt reaches Core. This is a controlled
    # interruption, not an OS crash. The actual workflow closes its journal.
    from thronos_regtest_settlement import cli, security
    from thronos_regtest_settlement.security import parse_time
    from hashlib import sha256
    from collections import Counter
    calls=Counter()
    fail_finalize=True
    actual_make_rpc=w.make_rpc

    class AuditedRPC:
        def __init__(self, client):
            self.client=client
        def call(self, method, *args):
            nonlocal fail_finalize
            if method == "finalizepsbt" and fail_finalize:
                fail_finalize=False
                raise ContractError("TEST_FINALIZATION_INTERRUPTED", "injected interruption before Core finalize")
            calls[method]+=1
            if method=="walletprocesspsbt" and calls[method]>1:
                raise RuntimeError("recovery attempted to sign a second time")
            return self.client.call(method,*args)

    with patch.object(w,"make_rpc",lambda *a,**kw:AuditedRPC(actual_make_rpc(*a,**kw))):
        try: w.sign_m2_psbt(config,handoff,bundle,original,keys["receipt"],explicit_confirmation=sign_confirm)
        except ContractError as exc: require(exc.code=="TEST_FINALIZATION_INTERRUPTED","unexpected signing interruption")
        else: raise RuntimeError("controlled interruption not executed")
        require(calls["walletprocesspsbt"]==1 and calls["finalizepsbt"]==0,"RPC call counts differ")
        with closing(open_journal()) as j:
            cp=j.assert_synchronized()
            require(cp["sequence"]==4 and cp["status"]=="signing_stage_saved","interruption checkpoint mismatch")
            row=j.get_reservation(ref)
            require(row["status"]=="signing_started" and not row["receipt_json"],"unexpected receipt before recovery")
            stage=j.read_signing_stage(ref)
            require(stage!=psbt and verify_signed_stage(stage,intent)["unsigned_txid"]==txid,"durable stage invalid")
        print("INTERRUPTION AFTER DURABLE CORE SIGNATURE; RECEIPT NOT YET ISSUED: PASS",flush=True)
        try:w.recover_signing(config,bundle,keys["receipt"],registry,explicit_confirmation="RECOVER SIGN REGTEST "+txid,witness=w.make_witness(config))
        except ContractError as exc:require(exc.code=="M2_EXECUTION_INTERLOCK","legacy recovery gate error")
        else:raise RuntimeError("legacy recovery accepted M2")
        # No re-sign or finalization if the original authorized PSBT changes.
        wrong=original.parent/"incorrect.psbt";wrong.write_bytes(psbt+b"\x00")
        try:w.recover_m2_signing(config,handoff,bundle,wrong,keys["receipt"],explicit_confirmation="RECOVER SIGN REGTEST "+txid)
        except ContractError as exc:require(exc.code in {"M2_INDEPENDENT_VERIFICATION_REJECTED","PSBT_DIGEST_MISMATCH"},"wrong PSBT unexpected rejection: "+exc.code)
        else:raise RuntimeError("wrong PSBT accepted for recovery")
        require(calls["walletprocesspsbt"]==1 and calls["finalizepsbt"]==0,"invalid recovery touched signer")
        result=w.recover_m2_signing(config,handoff,bundle,original,keys["receipt"],explicit_confirmation="RECOVER SIGN REGTEST "+txid)
        require(result["status"]=="recovered_without_resigning" and result["txid"]==txid,"actual recovery result mismatch")
        require(calls["walletprocesspsbt"]==1 and calls["finalizepsbt"]==1,"recovery did not finalize exactly once")
        # A second recovery cannot issue a new signature or receipt.
        try:w.recover_m2_signing(config,handoff,bundle,original,keys["receipt"],explicit_confirmation="RECOVER SIGN REGTEST "+txid)
        except ContractError as exc:require(exc.code=="RECOVERY_STATE_INVALID","unexpected replay rejection: "+exc.code)
        else:raise RuntimeError("repeated recovery was accepted")
        require(calls["walletprocesspsbt"]==1 and calls["finalizepsbt"]==1,"recovery replay touched signer")
    receipt=result["receipt"]
    print("EXISTING M2 RECOVERY FINALIZED WITHOUT RESIGNING: PASS",flush=True)
    # Simulate lost result by fetching only from the durable journal, using the
    # actual CLI command. No Core access/private role key allowed on this path.
    cfgpath=original.parent/"export-config.json";bundlepath=original.parent/"approved-bundle.json"
    w.write_json_atomic(cfgpath,config);w.write_json_atomic(bundlepath,bundle)
    outdir=original.parent/"handoff"
    command=["m2-export-signed","--enable-regtest","--config",str(cfgpath),"--bundle",str(bundlepath),"--out-dir",str(outdir)]
    with closing(open_journal()) as j: before=j.assert_synchronized()
    with patch.object(w,"make_rpc",side_effect=RuntimeError("export must not open Core RPC")), patch.object(cli,"_role_key",side_effect=RuntimeError("export must not read signing keys")):
        require(cli.main(command)==0,"CLI handoff export failed")
        first={x.name:x.read_bytes() for x in outdir.iterdir()}
        require(cli.main(command)==2,"existing handoff was not rejected")
        require(first=={x.name:x.read_bytes() for x in outdir.iterdir()},"existing handoff modified")
        # Historical retrieval remains possible after expiry; no actual clock
        # or system time is changed. The simulated time is used only here.
        expired=parse_time(bundle["grant"]["expires_at"])+timedelta(seconds=1)
        with patch.object(security,"utc_now",return_value=expired):
            archived=w.export_m2_signed(config,bundle)
        require(archived["receipt"]==receipt and archived["broadcast_authorized"] is False,"historical export mismatch")
    manifest=w.load_json(outdir/"export-manifest.json")
    require(manifest["broadcast_authorized"] is False and manifest["txid"]==txid,"export manifest mismatch")
    require(w.load_json(outdir/"receipt.json")==receipt and w.load_json(outdir/"bundle.json")==bundle,"export changed receipt or bundle")
    raw=(outdir/"signed.tx").read_bytes()
    require(raw==archived["raw_tx"],"historical export raw bytes mismatch")
    require(all(sha256((outdir/name).read_bytes()).hexdigest()==digest for name,digest in manifest["sha256"].items()),"export hash mismatch")
    with closing(open_journal()) as j:
        require(before==j.assert_synchronized(),"export modified checkpoint")
        require(raw==j.read_signed_transaction(ref),"export raw differs from durable artifact")
    print("DURABLE RECEIPT AND SIGNED TX HANDOFF EXPORT; NO NEW SIGNATURE OR RPC: PASS",flush=True)
    with closing(open_journal()) as j:
        require(raw==j.read_signed_transaction(ref),"unexpected durable artifact change")
        require(j.assert_synchronized()["status"]=="signed","signed checkpoint mismatch")
        require(j.get_reservation(ref)["status"]=="signed","signed reservation mismatch")
        try:j.claim_signing(ref,request_id="duplicate:"+bundle["grant"]["grant_id"])
        except ContractError as exc:require(exc.code=="SIGNING_CLAIM_ALREADY_CONSUMED","unexpected claim replay error")
        else:raise RuntimeError("duplicate claim accepted")
    print("EXISTING WORKFLOW M2 SIGNING AND DURABLE RECEIPT: PASS",flush=True)
    # A test fixture signer uses trusted test authorization, no CLI prompt. The
    # actual CLI requires TTY, hidden passphrase and an exact confirmation.
    try: w.broadcast_m2_transaction(disabled,handoff,bundle,original,receipt,raw,keys["authority"],
                explicit_confirmation="BROADCAST REGTEST "+txid,outbox_path=outbox)
    except ContractError as exc:require(exc.code=="M2_REGTEST_EXECUTION_DISABLED","disabled broadcast error")
    else:raise RuntimeError("disabled broadcast accepted")
    broadcast=w.broadcast_m2_transaction(config,handoff,bundle,original,receipt,raw,keys["authority"],
                explicit_confirmation="BROADCAST REGTEST "+txid,outbox_path=outbox)
    require(broadcast["status"]=="broadcast" and broadcast["txid"]==txid,"actual workflow broadcast mismatch")
    imported=w.import_events(config,outbox,registry,w.make_witness(config))
    require(imported[-1]["event_state"]=="broadcast","broadcast import mismatch")
    replay=w.broadcast_m2_transaction(config,handoff,bundle,original,receipt,raw,keys["authority"],
                explicit_confirmation="BROADCAST REGTEST "+txid,outbox_path=outbox)
    require(replay.get("replayed") is True,"duplicate broadcast replay failed")
    print("EXISTING WORKFLOW M2 BROADCAST AND REPLAY: PASS",flush=True)
    miner=rpc_type(rpc.port,rpc.cookie,wallet="thronos-regtest-singer",methods=frozenset({"generatetoaddress"}))
    blocks=miner.call("generatetoaddress",6,chain["miner"])
    require(len(blocks)==6,"six blocks not mined")
    confirmation=w.reconcile_transaction(config,bundle,receipt,raw,keys["authority"],registry,outbox_path=outbox)
    require(confirmation["status"]=="confirmed" and confirmation["confirmations"]==6,"confirmation mismatch")
    w.import_events(config,outbox,registry,w.make_witness(config))
    with closing(open_journal()) as j:
        cp=j.assert_synchronized()
        require(cp["status"]=="confirmed" and cp["sequence"]==7,"wrong final checkpoint")
        require(j.db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0]==1,"duplicate reservation")
        require(j.db.execute("SELECT COUNT(*) FROM events").fetchone()[0]==3,"duplicate execution event")
    result={"network":"regtest","txid":txid,"confirmations":6,"payout_sats":intent["payout_sat"],
        "change_sats":intent["change_amount_sat"],"fee_sats":intent["fee_sat"],
        "authorization_ref":ref,"proposal_hash":admitted["proposal_hash"],"request_digest":admitted["request_digest"],
        "receipt_hash":receipt["receipt_hash"],"final_checkpoint":cp["checkpoint_hash"],"sequence":cp["sequence"]}
    print("EXISTING WORKFLOW M2 SIX CONFIRMATIONS: PASS",flush=True)
    print(json.dumps(result,indent=2,sort_keys=True),flush=True)
    return result

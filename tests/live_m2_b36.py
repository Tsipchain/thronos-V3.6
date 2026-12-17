"""Disposable Bitcoin Core regtest -> actual M1 observer publishers -> M2 verifier.

TEST ONLY: real M2-bound payout signed and broadcast within a fresh private
Regtest node. Ephemeral role pins and execution witness. No production use.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager, closing
from dataclasses import asdict, replace
from decimal import Decimal
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote

# The runner is part of the staging source-only package, not the offline signer.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_m2_b32b_independent_signer as f
from m2_b36_execution_fixture import execution_fixture, execute_payout

from services.btc_observer import BtcObserverStore
from services.m1_s1_evidence import BitcoinCoreRegtestSnapshotSource, IndependentEvidencePublisher
from services.m1_verified_coordinator import M1V3WitnessClient, VerifiedSettlementCoordinator
from services.m2_authorization_binding import M2AuthorizationBinding
from services.m2_independent_signer_gate import M2WitnessAdmissionClient, verify_signer_handoff
from services.settlement_intent_m1 import EvidenceKey, M1Error, _canonical, _sha256, load_local_pinned_settlement_policy
from thronos_regtest_settlement.bitcoin import unsigned_tx_from_psbt, verify_core_state, verify_core_decoded_psbt, verify_psbt
from thronos_regtest_settlement.protocol import approve_intent, issue_grant, txid_from_raw
from thronos_regtest_settlement.security import digest_bytes, utc_now
from thronos_regtest_settlement.rotation import registry_sha256
from thronos_regtest_settlement.bootstrap import FRESH_AUTHORITY_ID
from thronos_regtest_settlement.witness import build_witness_server


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


READ = frozenset({"getblockchaininfo","getblockcount","getblockhash","gettxout","scantxoutset","decodepsbt"})
SETUP = frozenset({"getblockchaininfo","getblockcount","getblockhash","gettxout","getrawtransaction",
                   "createwallet","getnewaddress","getaddressinfo","generatetoaddress","sendtoaddress",
                   "createpsbt","decodepsbt","stop"})


class LocalRPC:
    def __init__(self, port, cookie, wallet=None, methods=READ):
        self.port,self.cookie,self.wallet,self.methods=port,cookie,wallet,methods
    def call(self, method, *params):
        require(method in self.methods,"RPC not allowlisted")
        credential=self.cookie.read_bytes().strip()
        require(b":" in credential and len(credential)<1024,"invalid isolated cookie")
        body=json.dumps({"jsonrpc":"2.0","id":"m2-live","method":method,"params":list(params)})
        con=http.client.HTTPConnection("127.0.0.1",self.port,timeout=60)
        try:
            path="/wallet/"+quote(self.wallet,safe="") if self.wallet else "/"
            con.request("POST",path,body,{"Authorization":"Basic "+base64.b64encode(credential).decode("ascii"),
                        "Content-Type":"application/json"})
            response=con.getresponse()
            raw=response.read(16*1024*1024+1)
            require(response.status==200 and len(raw)<=16*1024*1024,"isolated Core RPC failed: "+method)
            result=json.loads(raw,parse_float=Decimal)
            require(result.get("id")=="m2-live" and not result.get("error"),"isolated Core rejected: "+method)
            return result["result"]
        finally:
            con.close()


class ObserverRPC:
    def __init__(self, rpc):
        self.rpc=rpc
    def call(self, method, params):
        require(method in READ and method!="decodepsbt","observer RPC forbidden")
        return self.rpc.call(method,*params)


@contextmanager
def isolated_core(executable, folder):
    data=folder/"bitcoin"; data.mkdir()
    conf=data/"empty.conf"; conf.write_text("# isolated regtest only\n",encoding="ascii")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0)); port=sock.getsockname()[1]
    command=[str(executable),"-regtest","-server=1","-listen=0","-connect=0","-dnsseed=0",
             "-discover=0","-rpcbind=127.0.0.1","-rpcallowip=127.0.0.1","-fallbackfee=0.0002",
             "-persistmempool=0","-txindex=1","-printtoconsole=1",f"-datadir={data}",f"-conf={conf}",
             f"-rpcport={port}"]
    with (folder/"bitcoind.log").open("wb") as output:
        proc=subprocess.Popen(command,stdout=output,stderr=subprocess.STDOUT)
        rpc=LocalRPC(port,data/"regtest"/".cookie",methods=SETUP)
        connected=False
        try:
            deadline=time.monotonic()+60
            while time.monotonic()<deadline:
                require(proc.poll() is None,"isolated bitcoind exited during startup")
                try:
                    info=rpc.call("getblockchaininfo")
                except (OSError,ValueError,RuntimeError,http.client.HTTPException):
                    time.sleep(.25);continue
                require(info.get("chain")=="regtest" and info.get("blocks")==0,"not a new isolated regtest")
                connected=True
                break
            require(connected,"isolated Regtest RPC startup timed out")
            yield rpc,LocalRPC(port,rpc.cookie,wallet="thronos-regtest-singer",methods=SETUP)
        finally:
            if connected and proc.poll() is None:
                try: rpc.call("stop")
                except (OSError,RuntimeError,http.client.HTTPException): pass
            try: proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try: proc.wait(timeout=15)
                except subprocess.TimeoutExpired: proc.kill();proc.wait(timeout=10)


def prepare_core(rpc, wallet):
    rpc.call("createwallet","thronos-regtest-singer")
    miner=wallet.call("getnewaddress","","bech32")
    reserve=wallet.call("getnewaddress","","bech32")
    dest=wallet.call("getnewaddress","","bech32")
    change=wallet.call("getnewaddress","","bech32")
    script=lambda addr: wallet.call("getaddressinfo",addr)["scriptPubKey"]
    reserve_script,dest_script,change_script=map(script,(reserve,dest,change))
    wallet.call("generatetoaddress",101,miner)
    txid=wallet.call("sendtoaddress",reserve,0.01)
    blocks=wallet.call("generatetoaddress",6,miner)
    raw=rpc.call("getrawtransaction",txid,True,blocks[0])
    rows=[row for row in raw["vout"] if row["scriptPubKey"]["hex"]==reserve_script and
          Decimal(str(row["value"]))==Decimal("0.01")]
    require(len(rows)==1,"isolated funding output missing or ambiguous")
    vout=rows[0]["n"]
    psbt=base64.b64decode(rpc.call("createpsbt",[{"txid":txid,"vout":vout}],
                      [{dest:0.00125},{change:0.008745}],0,True),validate=True)
    tip=rpc.call("getblockchaininfo")
    height=tip["blocks"]
    require(tip["chain"]=="regtest" and height==107,"isolated chain height mismatch")
    return dict(txid=txid,vout=vout,descriptor="addr("+reserve+")",destination_address=dest,
                change_address=change,destination_script_hex=dest_script,change_script_hex=change_script,
                miner=miner,tip_height=height,tip_hash=tip["bestblockhash"],anchor_height=height-1,
                anchor_hash=rpc.call("getblockhash",height-1),psbt=psbt)


class SyntheticDomain:
    """Only explicit fixture accounting; not evidence of provider funding."""
    def __init__(self,domain): self.domain=domain
    def read(self,*,tip_height,tip_hash):
        return {"domain_id":self.domain,"observed_tip_hash":tip_hash,"reserved_sats":0,
                "payable_sats":500_000,"version":1}


class TestKeyHandle:
    def __init__(self,key): self.key=key
    def public_key_bytes(self): return self.key.public_key().public_bytes_raw()
    def sign(self,message): return self.key.sign(message)


def exercise(folder, rpc, chain):
    f.NOW=int(time.time())
    data=f.rig(folder)
    policy=replace(data["policy"],trusted_bootstrap_tip_height=chain["anchor_height"],
                   trusted_bootstrap_tip_hash=chain["anchor_hash"],
                   destination_script_allowlist=(chain["destination_script_hex"],),
                   change_script_allowlist=(chain["change_script_hex"],))
    candidate=replace(data["candidate"],input_txid=chain["txid"],input_vout=chain["vout"],
                      destination_script_hex=chain["destination_script_hex"],change_script_hex=chain["change_script_hex"])
    policy_doc=_canonical(asdict(policy)); pin=_sha256(b"thronos/m1/settlement-policy/v1\n"+policy_doc)
    policy_path=folder/"policy.json";policy_path.write_bytes(policy_doc);policy_path.chmod(0o600)
    provider=load_local_pinned_settlement_policy(policy_path,independently_pinned_fingerprint=pin)
    root_pub=data["root_key"].public_key().public_bytes_raw()
    root_b64=base64.b64encode(root_pub).decode("ascii");root_pin=_sha256(root_pub)
    tls=f.provision_tls(folder);db=folder/"witness.sqlite3"
    server=build_witness_server(str(db),"127.0.0.1",0,*tls["server"][:2],tls["ca_file"],
          expected_m1_client_sha256=tls["m1"][2],expected_m2_client_sha256=tls["m2"][2],
          m1_root_public_key_b64=root_b64,m1_root_fingerprint=root_pin,
          m1_policy_path=str(policy_path),m1_policy_fingerprint=pin)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        common=dict(base_url="https://127.0.0.1:"+str(server.server_port),ca_file=tls["ca_file"],
                    ca_sha256=tls["ca_sha256"],server_cert_sha256=tls["server"][2])
        def credentials(role):return dict(client_cert=tls[role][0],client_key=tls[role][1])
        writer=M1V3WitnessClient(**common,**credentials("m1"),policy_identity=provider.policy_identity())
        reader=M2WitnessAdmissionClient(**common,**credentials("m2"))
        coordinator=VerifiedSettlementCoordinator(provider=provider,trust_registry=data["trust_registry"],
              store=BtcObserverStore(str(folder/"coordinator.sqlite3")),witness=writer)
        publishers=[]
        for i,(record,key) in enumerate(zip(data["registry_manifest"]["keys"],data["keys"])):
            evidence_key=EvidenceKey(**{**record,"service_ids":tuple(record["service_ids"])})
            source=BitcoinCoreRegtestSnapshotSource(ObserverRPC(rpc),service_id=f.SERVICE,
                reserve_domain=f.RESERVE,accounting_domain=f.ACCOUNTING,reserve_descriptor=chain["descriptor"],
                input_txid=chain["txid"],input_vout=chain["vout"],
                reserve_state_source=SyntheticDomain(f.RESERVE),accounting_source=SyntheticDomain(f.ACCOUNTING))
            publisher=IndependentEvidencePublisher(source_id=evidence_key.source_id,key_id=evidence_key.key_id,
                service_id=f.SERVICE,evidence_key=evidence_key,signer=TestKeyHandle(key),
                snapshot_source=source,store=BtcObserverStore(str(folder/("publisher-"+str(i)+".sqlite3"))))
            envelope=publisher.publish()
            require(envelope.payload["reserve"]["confirmed_sats"]==1_000_000,"reserve amount mismatch")
            require(envelope.payload["outpoint"]["confirmations"]==6,"confirmation mismatch")
            publishers.append(publisher)
        print("TWO SEPARATE SIGNED RESERVE PUBLICATIONS: PASS",flush=True)
        breaker=f.make_breaker(data,changed_at=f.NOW-1,expires_at=f.NOW+90)
        prop=coordinator.propose_from_sources(candidate,publishers,circuit_breaker=breaker,now=int(time.time()))
        print("SOURCE TO DURABLE WITNESS COMMIT: PASS",flush=True)
        binding=M2AuthorizationBinding(coordinator=coordinator)
        registry,keys,records,intent,_=f.make_signer_case()
        from thronos_regtest_settlement.registry import key_fingerprint
        registry.update(source_manifest_sha256="sha256:"+"a"*64, source_archive_sha256="sha256:"+"b"*64)
        for record in records.values():
            record.update(fingerprint=key_fingerprint(record["public_key"]), algorithm="Ed25519", network="regtest")
        psbt=chain["psbt"];unsigned,_=unsigned_tx_from_psbt(psbt)
        intent.update({k:chain[k] for k in ("tip_height","tip_hash","destination_address","change_address",
                                           "destination_script_hex","change_script_hex")})
        intent.update(input_outpoint={"txid":chain["txid"],"vout":chain["vout"]},
            prepared_psbt_sha256=digest_bytes(psbt),unsigned_transaction_sha256=digest_bytes(unsigned),
            unsigned_txid=txid_from_raw(unsigned))
        verify_core_state(rpc,intent)
        verify_core_decoded_psbt(rpc.call("decodepsbt",base64.b64encode(psbt).decode("ascii")),
                                verify_psbt(psbt,intent),intent)
        prepared=binding.prepare_context(proposal_hash=prop.proposal_hash,candidate_intent=intent,
            psbt_bytes=psbt,registry=registry,expected_executor_id="test-executor",expected_fence=1)
        intent=prepared["candidate_intent"];now=utc_now()
        scope=dict(authority_domain_id=FRESH_AUTHORITY_ID,registry_sha256=registry_sha256(registry))
        approval=approve_intent(intent,keys["operator"],records["operator"],now=now,
                expires_at=now+f.timedelta(minutes=3),**scope)
        grant=issue_grant(intent,approval,keys["authority"],records["authority"],now=now,grant_seconds=120,**scope)["grant"]
        bundle=dict(profile="thronos-regtest-integrated-settlement-bundle-v0.5.5.0-fresh",schema_version=1,
                    network="regtest",intent=intent,operator_approval=approval,grant=grant)
        handoff=binding.export_signer_handoff(prop.proposal_hash)
        with closing(sqlite3.connect(str(db))) as con: before=list(con.iterdump())
        args=dict(handoff=handoff,bundle=bundle,psbt_bytes=psbt,provider=provider,signer_registry=registry,
                root_public_key_b64=root_b64,root_fingerprint=root_pin,witness=reader,
                expected_executor_id="test-executor",expected_fence=1)
        result=verify_signer_handoff(**args)
        require(not result["signing_enabled"] and not result["execution_enabled"] and result["reservation"] is None,
                "M2 execution flags unexpectedly enabled")
        require(result["context_hash"]==prepared["context_hash"],"context mismatch")
        with closing(sqlite3.connect(str(db))) as con: require(before==list(con.iterdump()),"witness modified by admission")
        print("INDEPENDENT SIGNER ADMISSION AND CORE PSBT BINDING: PASS",flush=True)
        print(json.dumps(result,indent=2,sort_keys=True),flush=True)
        verify_core_state(rpc,intent)
        require(not result["broadcast_enabled"], "unexpected broadcast permission")
        # No production-facing API or legacy interlock is changed. The test
        # fixture invokes existing primitives only on its own disposable node.
        with execution_fixture(folder, registry, keys, records) as fixture:
            verification_config = dict(policy_path=str(policy_path),policy_fingerprint=pin,
                root_public_key_b64=root_b64,root_fingerprint=root_pin,witness={
                    **common, **credentials("m2")})
            final = execute_payout(fixture, registry, keys, records, bundle, psbt, handoff,
                verification_config, result, rpc, chain, LocalRPC)
        with closing(sqlite3.connect(str(db))) as con:
            require(before==list(con.iterdump()),"M1 witness mutated during execution")
        print("M1 WITNESS REMAINS PROPOSAL-ONLY: PASS",flush=True)
        return final
    finally:
        server.shutdown();thread.join(timeout=10);server.server_close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bitcoind",type=Path,help="trusted local Bitcoin Core executable")
    args=parser.parse_args()
    candidates=[args.bitcoind] if args.bitcoind else [
        Path(shutil.which("bitcoind") or "nonexistent"),
        Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"Bitcoin"/"daemon"/"bitcoind.exe",
    ]
    exe=next((x.resolve() for x in candidates if x and x.is_file()),None)
    require(exe is not None,"bitcoind not found; supply --bitcoind with its full installed path")
    for flag in ("EARN_BTC_EXTERNAL_CASHOUT_ENABLED","EARN_BTC_AUTOMATIC_PAYOUT_ENABLED",
                 "BTC_DEPOSIT_DELIVERY_ENABLED","CREDIT_ENABLED"):
        require(os.getenv(flag,"0").lower().strip() in ("0","false","no",""),"production flags must remain OFF")
    with tempfile.TemporaryDirectory(prefix="thronos-m2-real-regtest-") as work:
        folder=Path(work)
        with isolated_core(exe,folder) as (rpc,wallet):
            chain=prepare_core(rpc,wallet)
            print("FRESH BITCOIN CORE REGTEST; ONE TEST-WALLET FUNDING OUTPUT MINED",flush=True)
            print("REAL UTXO:",chain["txid"],chain["vout"],"TIP",chain["tip_height"],flush=True)
            exercise(folder,LocalRPC(rpc.port,rpc.cookie),chain)

    print("M2-B3.6-A INTERRUPTED WORKFLOW REGTEST RECOVERY PASS",flush=True)
    print("NO OPERATIONAL WALLET, DATABASE OR PRODUCTION STATE TOUCHED",flush=True)


if __name__=="__main__":
    main()

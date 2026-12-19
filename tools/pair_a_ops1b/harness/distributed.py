"""M2-B3.8-B disposable two-host REGTEST acceptance only; no install."""
from __future__ import annotations
import argparse, base64, json, os, re, shutil, socket, sqlite3, subprocess, sys, tempfile, time, threading, zipfile
from pathlib import Path
from contextlib import ExitStack, contextmanager, closing
from datetime import timedelta
from dataclasses import asdict, replace
from decimal import Decimal
from http.server import BaseHTTPRequestHandler
from urllib.request import Request
from unittest.mock import patch

ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/"tests")]
import pair_a_probe as probe
import test_m2_b32b_independent_signer as f
import live_m2_b36 as live
from services import m2_private_admission_transport as transport
from services.m2_independent_signer_gate import M2WitnessAdmissionClient
from services.m1_verified_coordinator import M1V3WitnessClient
from services.m2_authorization_binding import M2AuthorizationBinding
from thronos_regtest_settlement import workflow as w, registry as reg, bootstrap as boot
from thronos_regtest_settlement.security import ContractError, strict_json, utc_now, parse_time, b64u, public_key_bytes, digest_bytes
from thronos_regtest_settlement.rotation import registry_sha256
from thronos_regtest_settlement.witness import SQLiteWitness, build_witness_server, read_checkpoint_readonly
from thronos_regtest_settlement.journal import DurableJournal
from thronos_regtest_settlement.bitcoin import unsigned_tx_from_psbt, verify_core_state, verify_psbt, verify_core_decoded_psbt
from thronos_regtest_settlement.protocol import approve_intent, issue_grant, txid_from_raw, verify_signed_receipt
import resilience as rz
from acceptance_control import confirm as require_approval
import acceptance_control as ac

HOST=PEER=LINK=SESSION=None
ADMISSION,CONTROL,EXECUTION,P2P=9444,9445,9446,19444
EXECUTION_RESTART=9447
WALLET="thronos-regtest-singer"
# The disposable observer calls scantxoutset through the same LocalRPC as funding.
# Keep all other methods unchanged; never widen the operational RPC policy.
METHODS=live.SETUP | {"scantxoutset","getpeerinfo","getwalletinfo","utxoupdatepsbt","getindexinfo","getrawmempool","getbalances","invalidateblock","generateblock","listwallets","loadwallet"}
need=probe.need
sha=probe.sha
def log(*a):
    # Never emit transaction bytes, addresses, hashes, paths or identities.
    text = str(a[0]) if a else ""
    if text.startswith("{") or "\n" in text: return
    text = re.sub(r"[0-9a-fA-F]{64}|bcrt1[0-9a-z]+|(?:\d{1,3}\.){3}\d{1,3}", "[redacted]", text)
    print(text, flush=True)
# Intercept the disposable LocalRPC adapter, including funding/mining.
_local_call = live.LocalRPC.call
def guarded_local_call(self, method, *params):
    # Core shutdown must remain possible after cancellation.
    if method != "stop":
        require_approval(method, params)
        ac.check_active()
    return _local_call(self, method, *params)
live.LocalRPC.call = guarded_local_call

def flags():
    for k in ("EARN_BTC_EXTERNAL_CASHOUT_ENABLED","EARN_BTC_AUTOMATIC_PAYOUT_ENABLED","BTC_DEPOSIT_DELIVERY_ENABLED","CREDIT_ENABLED"):
        need(os.getenv(k,"0").strip().lower() in ("0","false","no",""),"production flags must be OFF: "+k)
def until(fn,seconds=90):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        ac.check_active()
        result=fn()
        if result:return result
        time.sleep(.25)
    raise RuntimeError("timed out waiting for isolated chain / state")

@contextmanager
def core(executable,folder,host):
    data=folder/"bitcoin";data.mkdir()
    conf=data/"empty.conf";conf.write_text("# disposable regtest only\n",encoding="ascii")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
    command=[str(executable),"-regtest","-server=1","-dnsseed=0","-fixedseeds=0","-discover=0",
      "-listenonion=0","-rpcbind=127.0.0.1","-rpcallowip=127.0.0.1","-fallbackfee=0.0002",
      "-persistmempool=0","-txindex=1","-printtoconsole","-datadir="+str(data),"-conf="+str(conf),f"-rpcport={port}"]
    command += [f"-bind={HOST}:{P2P}",f"-port={P2P}","-listen=1","-connect=0"] if host else [
      "-listen=0",f"-connect={HOST}:{P2P}","-blocksonly=1","-walletbroadcast=0"]
    with (folder/"bitcoind.log").open("ab") as out:
        proc=None
        rpc=live.LocalRPC(port,data/"regtest"/".cookie",methods=METHODS)
        wallet=live.LocalRPC(port,rpc.cookie,wallet=WALLET,methods=METHODS)
        def start(fresh):
            nonlocal proc
            proc=subprocess.Popen(command,stdout=out,stderr=subprocess.STDOUT)
            def ready():
                need(proc.poll() is None,"isolated Core exited; inspect "+str(folder/"bitcoind.log"))
                try:return rpc.call("getblockchaininfo")
                except Exception:return None
            info=until(ready,60);need(info["chain"]=="regtest","not regtest")
            if fresh:
                if host:need(info["blocks"]==0,"host is not a fresh chain")
                rpc.call("createwallet",WALLET)
            elif WALLET not in rpc.call("listwallets"):
                rpc.call("loadwallet",WALLET)
            return info
        def stop():
            if proc is not None and proc.poll() is None:
                try:rpc.call("stop")
                except Exception:pass
                try:proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait()
            log("DISPOSABLE CORE STOPPED")
        def restart():
            before=rpc.call("getblockchaininfo");old=proc.pid
            stop();need(proc.returncode==0,"Core did not stop gracefully")
            after=start(False)
            need(proc.pid!=old and after["blocks"]==before["blocks"] and after["bestblockhash"]==before["bestblockhash"],
                 "restart changed persisted chain or did not replace process")
            log("DISPOSABLE CORE RESTARTED WITH SAME CHAIN AND WALLET: PASS",old,proc.pid)
            return {"old_pid":old,"new_pid":proc.pid,"tip_hash":after["bestblockhash"],"tip_height":after["blocks"]}
        try:
            start(True)
            log("FRESH LOCAL REGTEST CORE:", "WINDOWS" if host else "DEBIAN", "RPC loopback",port)
            yield rpc,wallet,restart
        finally:stop()

def peer_ok(rpc,host):
    rows=rpc.call("getpeerinfo")
    expected=PEER if host else HOST
    need(all(row["addr"].split(":")[0]==expected for row in rows),"unexpected P2P peer")
    return bool(rows)

def tls_args(tls,role,port,local=False):
    return dict(base_url=f"https://{'127.0.0.1' if local else HOST}:{port}",ca_file=tls["ca_file"],
      ca_sha256=tls["ca_sha256"],server_cert_sha256=tls["server"][2],client_cert=tls[role][0],client_key=tls[role][1],
      **({} if local else {"private_link":LINK}))
def opener(args):
    # Reuse the proven TLS1.3, source-bound, certificate-pinned HTTPS transport.
    return M2WitnessAdmissionClient(**args)._opener
def http_call(op,base,path,payload=None,timeout=100,*,control=False):
    raw=None if payload is None else f._canonical(payload)
    req=Request(base+path,data=raw,headers={"Content-Type":"application/json"} if raw is not None else {})
    try:
        with op.open(req,timeout=ac.CONTROL_READ_SECONDS if control else timeout) as res:
            need(res.status==200 and res.geturl()==base+path,"unexpected HTTP response")
            if control:
                # The authenticated server emits whitespace while awaiting human input.
                # A bounded read deadline is independent of cryptographic validity.
                end=time.monotonic()+ac.SESSION_SECONDS
                parts=[];size=0
                while True:
                    if time.monotonic()>=end:raise ac.AcceptanceError("SESSION_EXPIRED")
                    chunk=res.read1(65536)
                    if not chunk:break
                    size+=len(chunk);need(size<=2*1048576,"response too large")
                    parts.append(chunk)
                raw=b"".join(parts)
            else:
                raw=res.read(2*1048576+1);need(len(raw)<=2*1048576,"response too large")
        result=strict_json(raw);need(isinstance(result,dict),"invalid response")
        if control:
            if set(result)=={"ok","result"} and result["ok"] is True and isinstance(result["result"],dict):
                return result["result"]
            if set(result)=={"ok","code"} and result["ok"] is False:
                raise ac.AcceptanceError(result["code"])
            raise ac.AcceptanceError("INVALID_REQUEST")
        return result
    except Exception as exc:
        if control:ac.report(path,exc)
        raise

def endpoint(stack,tls,role,port,cn,dispatch,*,gate=None,done=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version="HTTP/1.0"
        def log_message(self,*a):pass
        def do_GET(self):self.run(None)
        def do_POST(self):
            if not self.authorized():self.send_error(403);return
            lengths=self.headers.get_all("Content-Length",[])
            if (self.headers.get("Transfer-Encoding") is not None or len(lengths)!=1
                or not re.fullmatch(r"[1-9][0-9]{0,6}",lengths[0]) or int(lengths[0])>2*1048576
                or self.headers.get_content_type()!="application/json"):
                self.send_error(400);return
            try:
                raw=self.rfile.read(int(lengths[0]));need(len(raw)==int(lengths[0]),"short request")
                body=strict_json(raw);need(isinstance(body,dict),"bad body")
            except Exception:self.send_error(400);return
            self.run(body)
        def run(self,body):
            if not self.authorized():self.send_error(403);return
            if gate is not None:
                self.control_stream(body)
                return
            try:
                ac.check_active()
                result=dispatch(self.path,body)
                if result is None:self.send_error(403);return
                raw=f._canonical(result);need(len(raw)<=2*1048576,"response too large")
                self.send_response(200);self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
            except Exception as exc:
                ac.report("execution",exc)
                self.send_error(409)
        def control_stream(self,body):
            stage=self.path.removeprefix("/")
            stop=threading.Event()
            pulse=None
            headers=False
            try:
                if stage=="abort" and body=={}:
                    raise ac.AcceptanceError("SESSION_CANCELLED")
                gate.begin(stage)
                # HTTP/1.0 close framing: only this thread writes the final JSON,
                # after joining the heartbeat writer. No credentials in heartbeats.
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.send_header("Connection","close")
                self.end_headers();headers=True
                def heartbeat():
                    while not stop.wait(ac.HEARTBEAT_SECONDS):
                        try:
                            gate.cancellation.check()
                            self.wfile.write(b" ");self.wfile.flush()
                        except (OSError,ac.AcceptanceError) as exc:
                            gate.cancellation.cancel("PEER_DISCONNECTED")
                            ac.report(stage,exc)
                            done.set()
                            return
                pulse=threading.Thread(target=heartbeat,daemon=True);pulse.start()
                result=dispatch(self.path,body)
                if not isinstance(result,dict):raise ac.AcceptanceError("INVALID_REQUEST")
                raw=f._canonical({"ok":True,"result":result})
                need(len(raw)<=2*1048576-4096,"response too large")
                stop.set();pulse.join()
                gate.cancellation.check()
                self.wfile.write(raw);self.wfile.flush()
                gate.complete(stage)
                if stage=="finish":done.set()
            except Exception as exc:
                gate.cancellation.cancel(ac.diagnostic(stage,exc)["code"])
                ac.report(stage,exc)
                stop.set()
                if pulse is not None:pulse.join()
                try:
                    if not headers:
                        self.send_response(200)
                        self.send_header("Content-Type","application/json")
                        self.send_header("Connection","close");self.end_headers()
                    raw=f._canonical({"ok":False,"code":ac.diagnostic(stage,exc)["code"]})
                    self.wfile.write(raw);self.wfile.flush()
                except OSError:pass
                finally:done.set()
            finally:
                stop.set()
                if pulse is not None:pulse.join()
                self.close_connection=True
    return probe.start(stack,transport._make_server(address=HOST,peer=PEER,port=port,
        cert=tls["server"][0],key=tls["server"][1],client_ca=tls["ca_file"],client_ca_sha256=tls["ca_sha256"],
        expected_client_sha256=tls[role][2],expected_client_cn=cn,handler_type=Handler))

@contextmanager
def fixture_pins(registry):
    records={r["role"]:r for r in registry["keys"]}
    need(set(records)=={"operator","authority","receipt"} and all(r["key_id"]=="test-"+k and r["identity"]=="test-"+k for k,r in records.items()),"not disposable registry")
    need(len({r["fingerprint"] for r in records.values()})==3,"role reuse")
    digest=registry_sha256(registry)
    need(digest!=reg.PINNED_V0550_REGISTRY_SHA256,"operational registry forbidden")
    pins=dict(ROLE_IDENTITIES_V0550={role:(r["key_id"],r["identity"]) for role,r in records.items()},
        V0549_AUTHORITY_FINGERPRINT=records["authority"]["fingerprint"],V0550_OPERATOR_FINGERPRINT=records["operator"]["fingerprint"],
        V0550_RECEIPT_FINGERPRINT=records["receipt"]["fingerprint"],PINNED_V0550_REGISTRY_SHA256=digest,
        PINNED_V0550_MANIFEST_SHA256=registry["source_manifest_sha256"],PINNED_V0550_ARCHIVE_SHA256=registry["source_archive_sha256"])
    with patch.multiple(reg,**pins),patch.object(boot,"PINNED_V0550_REGISTRY_SHA256",digest):
        yield

def local_config(folder,rpc,registry,verify,execution):
    rp=folder/"registry.json";pp=folder/"registry-pin.json"
    w.write_json_atomic(rp,registry)
    w.write_json_atomic(pp,{"profile":"thronos-regtest-registry-pin-v0.5.5.0","registry_sha256":registry_sha256(registry),
        "source_manifest_sha256":registry["source_manifest_sha256"],"source_archive_sha256":registry["source_archive_sha256"]})
    return dict(authority_id=boot.FRESH_AUTHORITY_ID,epoch=1,registry_file=str(rp),registry_pin_file=str(pp),
        journal_file=str(folder/"journal.sqlite"),signed_transaction_dir=str(folder/"signed"),
        single_executor_id="test-executor",fence_token=1,bitcoin_wallet=WALLET,bitcoin_rpc_url=f"http://127.0.0.1:{rpc.port}",
        bitcoin_cookie_file=str(rpc.cookie),m2_verification=verify,witness=execution,
        m2_regtest_execution={"signing":False,"broadcast":False})

def fund(rpc,wallet,addresses):
    reserve,change=addresses
    need(reserve!=change and all(re.fullmatch(r"bcrt1q[0-9a-z]{38}",a) for a in addresses),"expected two distinct native P2WPKH regtest addresses")
    miner=wallet.call("getnewaddress","","bech32");dest=wallet.call("getnewaddress","","bech32")
    need(len({reserve,change,miner,dest})==4,"address reuse")
    infos=[wallet.call("getaddressinfo",a) for a in (reserve,change,dest)]
    need(not infos[0]["ismine"] and not infos[1]["ismine"] and infos[2]["ismine"],"Windows must not own reserve or change")
    wallet.call("generatetoaddress",101,miner)
    txid=wallet.call("sendtoaddress",reserve,0.01)
    blocks=wallet.call("generatetoaddress",6,miner)
    raw=rpc.call("getrawtransaction",txid,True,blocks[0])
    rows=[row for row in raw["vout"] if row["scriptPubKey"]["hex"]==infos[0]["scriptPubKey"] and Decimal(str(row["value"]))==Decimal("0.01")]
    need(len(rows)==1,"reserve funding output missing")
    vout=rows[0]["n"]
    psbt=rpc.call("createpsbt",[{"txid":txid,"vout":vout}],[{dest:0.00125},{change:0.008745}],0,True)
    psbt=base64.b64decode(rpc.call("utxoupdatepsbt",psbt),validate=True)
    tip=rpc.call("getblockchaininfo");height=tip["blocks"];need(height==107,"wrong funding height")
    log("WINDOWS FUNDED DEBIAN-OWNED UTXO:",txid,vout)
    return dict(txid=txid,vout=vout,descriptor="addr("+reserve+")",destination_address=dest,change_address=change,
        destination_script_hex=infos[2]["scriptPubKey"],change_script_hex=infos[1]["scriptPubKey"],
        miner=miner,tip_height=height,tip_hash=tip["bestblockhash"],anchor_height=height-1,
        anchor_hash=rpc.call("getblockhash",height-1),psbt=psbt)

class RemoteExecutionWitness:
    def __init__(self,args):
        self.base=args["base_url"];self.op=opener(args)
    def read(self):
        return http_call(self.op,self.base,"/v1/checkpoint",timeout=5)["checkpoint"]
    def compare_and_set(self,expected,new_checkpoint):
        return http_call(self.op,self.base,"/v1/checkpoint",{"expected":dict(expected),"checkpoint":dict(new_checkpoint)})["checkpoint"]

def host_main(exe,kit,evidence_dir):
    need(not kit.exists() and not evidence_dir.exists(),"choose fresh kit/evidence destination")
    evidence_dir.mkdir()
    with tempfile.TemporaryDirectory(prefix="m2-b38-host-") as tmp, ExitStack() as stack:
        folder=Path(tmp);cancellation=ac.configure(folder);gate=ac.RequestGate(cancellation)
        rpc,wallet,restart_core=stack.enter_context(core(exe,folder,True))
        tls=probe.provision_tls(folder,HOST);state={};lock=threading.RLock();done=threading.Event()
        exe_db=folder/"execution.sqlite";m1_db=folder/"m1.sqlite"
        def execution(path,body):
            if path!="/v1/checkpoint" or "genesis" not in state:return None
            with lock,closing_witness(exe_db) as store:
                if body is None:return {"checkpoint":store.read()}
                need(set(body)=={"expected","checkpoint"},"invalid CAS fields")
                new=body["checkpoint"]
                statuses=("initialized","journal_bound","reserved","signing_started","signing_stage_saved","signed","broadcast","confirmed","reconciliation_required","confirmed")
                sequence=new.get("sequence");need(type(sequence) is int and 1<=sequence<=9 and new["status"]==statuses[sequence],"test lifecycle only")
                committed=store.compare_and_set(body["expected"],new)
                state.setdefault("checkpoint_log",[]).append(committed)
                return {"checkpoint":committed}
        def register(body):
            need(not state and set(body)=={"reserve","change","receipt_public_key"},"duplicate or invalid registration")
            need(peer_ok(rpc,True),"Debian P2P peer missing")
            registry,keys,records,intent,_=f.make_signer_case()
            # Receipt private key originates on Debian; replace discarded fixture key with registered public key.
            del keys["receipt"]
            records["receipt"]["public_key"]=body["receipt_public_key"]
            registry.update(source_manifest_sha256="sha256:"+sha(b"m2-b37-manifest"+os.urandom(32)),
                            source_archive_sha256="sha256:"+sha(b"m2-b37-archive"+os.urandom(32)))
            for record in records.values():
                record.update(fingerprint=reg.key_fingerprint(record["public_key"]),algorithm="Ed25519",network="regtest")
            stack.enter_context(fixture_pins(registry))
            require_approval("operator-approval", body, "disposable genesis")
            require_approval("authority-grant", body, "disposable genesis")
            ac.check_active();now=utc_now()
            genesis=boot.create_fresh_genesis_authorization(registry,keys["operator"],keys["authority"],now=now,
                expires_at=now+timedelta(minutes=5),debian_preflight={"state":"verified_never_initialized",
                  "candidate_for_fresh_genesis":True,"open_reservations":0,"witness_state":"uninitialized"})
            with closing_witness(exe_db) as store:store.initialize_fresh_genesis(genesis,registry,now=utc_now())
            chain=fund(rpc,wallet,(body["reserve"],body["change"]))
            f.NOW=int(time.time());data=f.rig(folder)
            policy=replace(data["policy"],trusted_bootstrap_tip_height=chain["anchor_height"],
                 trusted_bootstrap_tip_hash=chain["anchor_hash"],destination_script_allowlist=(chain["destination_script_hex"],),
                 change_script_allowlist=(chain["change_script_hex"],))
            policy_doc=f._canonical(asdict(policy));pin=sha(b"thronos/m1/settlement-policy/v1\n"+policy_doc)
            policy_path=folder/"policy.json";policy_path.write_bytes(policy_doc)
            provider=f.load_local_pinned_settlement_policy(policy_path,independently_pinned_fingerprint=pin)
            root_pub=data["root_key"].public_key().public_bytes_raw();root_b64=base64.b64encode(root_pub).decode("ascii");root_pin=sha(root_pub)
            server=probe.start(stack,build_witness_server(str(m1_db),"127.0.0.1",0,*tls["server"][:2],tls["ca_file"],
                 expected_m1_client_sha256=tls["m1"][2],expected_m2_client_sha256=tls["m2"][2],
                 m1_root_public_key_b64=root_b64,m1_root_fingerprint=root_pin,m1_policy_path=str(policy_path),m1_policy_fingerprint=pin))
            probe.start(stack,transport.build_pair_a_admission_server(private_link=LINK,port=ADMISSION,
                 database=m1_db,cert=tls["server"][0],key=tls["server"][1],client_ca=tls["ca_file"],client_ca_sha256=tls["ca_sha256"],
                 expected_client_sha256=tls["m2"][2],policy_path=policy_path,policy_fingerprint=pin,
                 root_public_key_b64=root_b64,root_fingerprint=root_pin))
            writer=M1V3WitnessClient(**tls_args(tls,"m1",server.server_port,local=True),policy_identity=provider.policy_identity())
            coordinator=f.VerifiedSettlementCoordinator(provider=provider,trust_registry=data["trust_registry"],
                store=f.BtcObserverStore(str(folder/"coordinator.sqlite3")),witness=writer)
            host_verify=dict(policy_path=str(policy_path),policy_fingerprint=pin,root_public_key_b64=root_b64,
                 root_fingerprint=root_pin,witness=tls_args(tls,"m2",server.server_port,local=True))
            config=local_config(folder,rpc,registry,host_verify,{})
            config["witness_database"]=str(exe_db);config["m2_regtest_execution"]["broadcast"]=True
            state.update(registry=registry,keys=keys,records=records,intent=intent,chain=chain,genesis=genesis,
                         data=data,coordinator=coordinator,config=config,writer=writer)
            return {"registry":registry,"registry_sha256":registry_sha256(registry),"genesis":genesis,
              "policy_b64":base64.b64encode(policy_doc).decode("ascii"),"policy_fingerprint":pin,
              "root_public_key_b64":root_b64,"root_fingerprint":root_pin,"tip_height":chain["tip_height"],"tip_hash":chain["tip_hash"],
              "funding_txid":chain["txid"],"funding_vout":chain["vout"]}
        def ticket():
            need("chain" in state and "ticket" not in state,"single ticket per run")
            cp=read_checkpoint_readonly(exe_db);need(cp["sequence"]==1,"Debian genesis binding required")
            chain=state["chain"];data=state["data"];coordinator=state["coordinator"]
            f.NOW=int(time.time())
            candidate=replace(data["candidate"],input_txid=chain["txid"],input_vout=chain["vout"],
              destination_script_hex=chain["destination_script_hex"],change_script_hex=chain["change_script_hex"])
            publishers=[]
            for i,(record,key) in enumerate(zip(data["registry_manifest"]["keys"],data["keys"])):
                evidence_key=live.EvidenceKey(**{**record,"service_ids":tuple(record["service_ids"])})
                source=live.BitcoinCoreRegtestSnapshotSource(live.ObserverRPC(live.LocalRPC(rpc.port,rpc.cookie)),
                    service_id=f.SERVICE,reserve_domain=f.RESERVE,accounting_domain=f.ACCOUNTING,
                    reserve_descriptor=chain["descriptor"],input_txid=chain["txid"],input_vout=chain["vout"],
                    reserve_state_source=live.SyntheticDomain(f.RESERVE),accounting_source=live.SyntheticDomain(f.ACCOUNTING))
                publishers.append(live.IndependentEvidencePublisher(source_id=evidence_key.source_id,key_id=evidence_key.key_id,
                    service_id=f.SERVICE,evidence_key=evidence_key,signer=live.TestKeyHandle(key),
                    snapshot_source=source,store=f.BtcObserverStore(str(folder/("publisher-"+str(i)+".sqlite3"))),ttl_seconds=60))
            try:
                for publisher in publishers:
                    envelope=publisher.publish()
                    need(envelope.payload["reserve"]["confirmed_sats"]==1_000_000 and envelope.payload["outpoint"]["confirmations"]==6,"real reserve publication mismatch")
            except Exception as exc:
                ac.report("ticket-observer",exc)
                raise
            try:
                breaker=f.make_breaker(data,changed_at=f.NOW-1,expires_at=f.NOW+90)
                prop=coordinator.propose_from_sources(candidate,publishers,circuit_breaker=breaker,now=int(time.time()))
            except Exception as exc:
                ac.report("ticket-proposal",exc)
                raise
            log("REAL CORE RESERVE SOURCES TO M1 DURABLE COMMIT: PASS")
            registry,keys,records=state["registry"],state["keys"],state["records"]
            psbt=chain["psbt"];unsigned,_=unsigned_tx_from_psbt(psbt)
            intent=dict(state["intent"],lease_expires_at=f.iso(utc_now()+timedelta(minutes=10)))
            intent.update({k:chain[k] for k in ("tip_height","tip_hash","destination_address","change_address","destination_script_hex","change_script_hex")})
            intent.update(input_outpoint={"txid":chain["txid"],"vout":chain["vout"]},prepared_psbt_sha256=digest_bytes(psbt),
              unsigned_transaction_sha256=digest_bytes(unsigned),unsigned_txid=txid_from_raw(unsigned))
            verify_core_state(rpc,intent);verify_core_decoded_psbt(rpc.call("decodepsbt",base64.b64encode(psbt).decode("ascii")),verify_psbt(psbt,intent),intent)
            binding=M2AuthorizationBinding(coordinator=coordinator)
            prepared=binding.prepare_context(proposal_hash=prop.proposal_hash,candidate_intent=intent,psbt_bytes=psbt,
                registry=registry,expected_executor_id="test-executor",expected_fence=1)
            intent=prepared["candidate_intent"]
            scope=dict(authority_domain_id=boot.FRESH_AUTHORITY_ID,registry_sha256=registry_sha256(registry))
            evidence_deadline=time.monotonic()+max(0,f.NOW+60-time.time())
            require_approval("operator-approval", intent, "synthetic intent", deadline=evidence_deadline)
            require_approval("authority-grant", intent, "synthetic intent", deadline=evidence_deadline)
            ac.check_active();now=utc_now()
            if int(now.timestamp())>=f.NOW+60:raise ac.AcceptanceError("EVIDENCE_EXPIRED")
            approval=approve_intent(intent,keys["operator"],records["operator"],now=now,expires_at=now+timedelta(minutes=3),**scope)
            grant=issue_grant(intent,approval,keys["authority"],records["authority"],now=now,grant_seconds=120,**scope)["grant"]
            bundle=dict(profile="thronos-regtest-integrated-settlement-bundle-v0.5.5.0-fresh",schema_version=1,network="regtest",
                        intent=intent,operator_approval=approval,grant=grant)
            handoff=binding.export_signer_handoff(prop.proposal_hash)
            state.update(ticket={"bundle":bundle,"handoff":handoff,"psbt_b64":base64.b64encode(psbt).decode("ascii")},
                m1_snapshot=probe.dump(m1_db),breaker=breaker)
            original=folder/"original.psbt";original.write_bytes(psbt)
            state["original"]=original
            log("FRESH SIGNED 120-SECOND REGTEST TICKET CREATED")
            return state["ticket"]
        def broadcast(body):
            need("ticket" in state and "receipt" not in state and set(body)=={"receipt","signed_tx_hex"},"invalid or replayed handoff")
            receipt=body["receipt"];raw=bytes.fromhex(body["signed_tx_hex"]);need(len(raw)<100000,"unexpected tx size")
            t=state["ticket"];bundle=t["bundle"];config=state["config"];txid=bundle["intent"]["unsigned_txid"]
            verify_signed_receipt(receipt,state["registry"],bundle)
            # Debian may be fractionally ahead. Wait for actual UTC, never alter grant timestamps.
            lag=parse_time(receipt["issued_at"]).timestamp()-time.time()
            need(lag<=4,"receipt clock mismatch")
            if lag>0:time.sleep(lag+.1)
            need(txid not in rpc.call("getrawmempool"),"payout already propagated before Windows broadcast")
            outbox=folder/"events.json"
            job=rz.job(config,t,state["keys"]["authority"],state["original"],folder,receipt=receipt,raw=raw,outbox=outbox)
            rz.run(job,"broadcast-crash",74)
            need(not outbox.exists() and txid in rpc.call("getrawmempool") and rpc.call("getrawtransaction",txid,False)==raw.hex(),
                 "broadcast crash did not leave exactly the authorized transaction in mempool")
            need(read_checkpoint_readonly(exe_db)["status"]=="signed","unexpected witness mutation before import")
            log("WINDOWS BROADCAST WORKER HARD EXIT AFTER CORE ACCEPTANCE BEFORE OUTBOX: PASS")
            result=rz.run(job,"broadcast-recover",0)
            need(result["status"]=="broadcast" and result["txid"]==txid and result.get("already_in_mempool") is True,"recovered existing broadcast mismatch")
            rz.check_audit(folder,{"walletprocesspsbt":0,"finalizepsbt":0,"sendrawtransaction":1})
            log("WINDOWS FRESH WORKER RECOVERED EXACT MEMPOOL TX WITHOUT RESEND: PASS")
            state.update(receipt=receipt,raw=raw,outbox=outbox)
            log("WINDOWS EXISTING M2 BROADCAST: PASS",txid)
            return w.load_json(outbox)
        def confirm(body):
            need(body=={} and "receipt" in state and "confirmation" not in state,"invalid confirmation request")
            t=state["ticket"];bundle=t["bundle"];txid=bundle["intent"]["unsigned_txid"];config=state["config"]
            need(read_checkpoint_readonly(exe_db)["status"]=="broadcast","Debian broadcast import required")
            with rz.no_critical_rpc(w):
                replay=w.broadcast_m2_transaction(config,t["handoff"],bundle,state["original"],state["receipt"],state["raw"],state["keys"]["authority"],
                        explicit_confirmation="BROADCAST REGTEST "+txid,outbox_path=state["outbox"])
            need(replay.get("replayed") is True,"broadcast replay guard failed")
            wallet.call("generatetoaddress",6,state["chain"]["miner"])
            def indexed():
                row=rpc.call("getindexinfo").get("txindex",{});return row.get("synced") and row.get("best_block_height",0)>=113
            until(indexed,15)
            with rz.no_critical_rpc(w):
                result=w.reconcile_transaction(config,bundle,state["receipt"],state["raw"],state["keys"]["authority"],state["registry"],outbox_path=state["outbox"])
            need(result["status"]=="confirmed" and result["confirmations"]==6,"Windows confirmation failed")
            chaininfo=rpc.call("getblockchaininfo")
            state["confirmation"]={"outbox":w.load_json(state["outbox"]),"tip_hash":chaininfo["bestblockhash"],"tip_height":chaininfo["blocks"]}
            log("WINDOWS SIX CONFIRMATIONS AND REPLAY GUARD: PASS")
            return state["confirmation"]
        def open_breaker(body):
            need(body=={} and "receipt" in state and "breaker_opened" not in state,"invalid breaker request")
            need(probe.dump(m1_db)==state["m1_snapshot"],"M1 archive mutated before intentional governance transition")
            t=state["ticket"]; grant=t["bundle"]["grant"]
            need(time.time()<parse_time(grant["expires_at"]).timestamp()-8,"not enough live grant time to test breaker")
            writer=state["writer"];prior=state["breaker"]
            require_approval("breaker-transition", {"state":"open"}, "disposable witness",
                deadline=time.monotonic()+max(0,parse_time(grant["expires_at"]).timestamp()-time.time()-8))
            need(time.time()<parse_time(grant["expires_at"]).timestamp()-8,"not enough live grant time to test breaker")
            opening=f.make_breaker(state["data"],state="open",version=2,changed_at=int(time.time()),
                    expires_at=int(time.time())+90,previous=prior.digest)
            need(writer.compare_and_set_m1_signed_circuit_breaker(writer.read_m1_circuit_breaker(),
                    {"version":2,"digest":opening.digest,"payload":opening.as_record()},
                    signed_manifest=state["data"]["registry_manifest"]),"signed breaker CAS failed")
            state["breaker_opened"]=True;state["signed_breaker"]=opening.as_record();state["m1_after_breaker"]=probe.dump(m1_db)
            return {"state":"open","version":2,"digest":opening.digest}
        def reorg(body):
            need(body=={} and state.get("breaker_opened") and "confirmation" in state and "reorg" not in state,"invalid reorg request")
            t=state["ticket"];bundle=t["bundle"];txid=bundle["intent"]["unsigned_txid"]
            need(time.time()>=parse_time(bundle["grant"]["expires_at"]).timestamp(),"real grant expiry required")
            old=read_checkpoint_readonly(exe_db);need(old["sequence"]==7 and old["status"]=="confirmed","confirmed checkpoint required")
            old_tip=state["confirmation"]["tip_hash"];old_block=rpc.call("getblockhash",108)
            with closing(sqlite3.connect(str(exe_db))) as src,closing(sqlite3.connect(str(folder/"stale-witness.sqlite"))) as dst:src.backup(dst)
            # Actual longer competing branch: exclude the payout from seven newly mined blocks.
            need(rpc.call("getblockchaininfo")["bestblockhash"]==old_tip,"unexpected host chain change")
            rpc.call("invalidateblock",old_block)
            need(rpc.call("getblockchaininfo")["blocks"]==107,"failed to rewind payout branch")
            for _ in range(7):rpc.call("generateblock",state["chain"]["miner"],[])
            tip=rpc.call("getblockchaininfo")
            need(tip["blocks"]==114 and rpc.call("getblockhash",108)!=old_block,"competing chain missing")
            until(lambda:rpc.call("getindexinfo").get("txindex",{}).get("best_block_height",0)>=114,30)
            utxo=rpc.call("gettxout",state["chain"]["txid"],state["chain"]["vout"],False)
            need(utxo and utxo["value"]==Decimal("0.01"),"original input must be unspent on replacement chain")
            with rz.no_critical_rpc(w):
                result=w.reconcile_transaction(state["config"],bundle,state["receipt"],state["raw"],state["keys"]["authority"],state["registry"],outbox_path=state["outbox"])
            need(result["status"]=="reconciliation_required" and result["event"]["event_state"]=="reconciliation_required","reorg failed closed")
            event=result["event"]
            need(event["confirmations"]==0 and event["tip_hash"]==tip["bestblockhash"],"incorrect reorg event")
            try:
                with rz.no_critical_rpc(w):
                    w.reconcile_transaction(state["config"],bundle,state["receipt"],state["raw"],state["keys"]["authority"],state["registry"],outbox_path=state["outbox"])
            except ContractError as exc:
                need(exc.code in {"DURABLE_SIGNING_EVIDENCE_MISSING","M2_RECONCILIATION_PENDING_IMPORT"},"unexpected pending import rejection: "+exc.code)
            else:raise RuntimeError("uncommitted reorg event treated as independently committed")
            log("UNCOMMITTED OUTBOX RECONCILIATION HELD UNTIL WITNESS IMPORT: PASS")
            state["reorg"]={"outbox":w.load_json(state["outbox"]),"tip_hash":tip["bestblockhash"],"tip_height":tip["blocks"],"old_tip":old_tip,"old_block":old_block}
            log("WINDOWS REAL LONGER BRANCH REORG; RECONCILIATION_REQUIRED: PASS")
            return state["reorg"]
        def reconcile_now(config=None):
            t=state["ticket"]
            with rz.no_critical_rpc(w):
                return w.reconcile_transaction(config or state["config"],t["bundle"],state["receipt"],state["raw"],
                     state["keys"]["authority"],state["registry"],outbox_path=state["outbox"])
        execution_stack=stack.enter_context(ExitStack())
        def witness_down(body):
            need(body=={} and "reorg" in state and "witness_down" not in state,"invalid outage request")
            cp=read_checkpoint_readonly(exe_db);need(cp["sequence"]==8 and cp["status"]=="reconciliation_required","reorg import required")
            stale=dict(state["config"],witness_database=str(folder/"stale-witness.sqlite"))
            try:reconcile_now(stale)
            except ContractError as exc:need(exc.code in {"DURABLE_SIGNING_EVIDENCE_MISSING","M2_RECONCILIATION_PENDING_IMPORT"},"unexpected stale witness rejection: "+exc.code)
            else:raise RuntimeError("rolled back witness accepted")
            state["outbox_before_restart"]=state["outbox"].read_bytes()
            execution_stack.close();state["witness_down"]=cp
            log("STALE WITNESS COPY REJECTED AND REAL EXECUTION TLS LISTENER STOPPED: PASS")
            return {"checkpoint":cp,"state":"offline"}
        def witness_up(body):
            need(body=={} and "witness_down" in state and "witness_up" not in state,"invalid witness resume")
            endpoint(execution_stack,tls,"execution",EXECUTION_RESTART,"thronos-regtest-signer",execution)
            cp=read_checkpoint_readonly(exe_db);need(cp==state["witness_down"],"witness checkpoint changed during outage")
            state["witness_up"]=True
            log("EXECUTION WITNESS REOPENED FROM SAME DURABLE DB ON PRIVATE PORT: PASS")
            return {"checkpoint":cp,"port":EXECUTION_RESTART}
        def restart_host(body):
            need(body=={} and state.get("witness_up") and "host_restart" not in state,"invalid restart request")
            need(read_checkpoint_readonly(exe_db)==state["witness_down"],"checkpoint changed during restart")
            state["host_restart"]=restart_core()
            need(state["host_restart"]["tip_hash"]==state["reorg"]["tip_hash"],"unexpected restarted chain")
            need(state["outbox"].read_bytes()==state["outbox_before_restart"],"outbox changed during Core restart")
            return state["host_restart"]
        def observe_one(body):
            need(body=={} and "host_restart" in state and "one" not in state,"invalid observation request")
            need(peer_ok(rpc,True),"restarted Debian peer missing")
            need(read_checkpoint_readonly(exe_db)==state["witness_down"],"reconciliation checkpoint changed")
            # Mine EXACT historical raw bytes on replacement branch. No wallet signature,
            # sendrawtransaction or fresh authorization. This creates a Regtest block only.
            result=rpc.call("generateblock",state["chain"]["miner"],[state["raw"].hex()])
            tip=rpc.call("getblockchaininfo");need(tip["blocks"]==115 and result["hash"]==tip["bestblockhash"],"unexpected replacement payout block")
            until(lambda:rpc.call("getindexinfo").get("txindex",{}).get("best_block_height",0)>=115,30)
            observed=reconcile_now()
            need(observed["status"]=="reconciliation_required" and observed["confirmations"]==1 and observed["replayed"] is True
                 and state["outbox"].read_bytes()==state["outbox_before_restart"],"one confirmation incorrectly cleared reconciliation")
            state["one"]={"tip_hash":tip["bestblockhash"],"tip_height":115,"block_hash":result["hash"]}
            log("ONE CONFIRMATION DOES NOT CLEAR RECONCILIATION; NO NEW EVENT: PASS")
            return state["one"]
        def reconfirm(body):
            need(body=={} and "one" in state and "reconfirmed" not in state,"invalid reconfirm request")
            wallet.call("generatetoaddress",5,state["chain"]["miner"])
            tip=rpc.call("getblockchaininfo");need(tip["blocks"]==120,"unexpected replacement tip")
            until(lambda:rpc.call("getindexinfo").get("txindex",{}).get("best_block_height",0)>=120,30)
            result=reconcile_now()
            need(result["status"]=="confirmed" and result["confirmations"]==6 and not result["replayed"]
                 and result["event"]["event_version"]==5 and result["event"]["block_hash"]==state["one"]["block_hash"],"new reconfirmation event not emitted")
            state["reconfirmed"]={"outbox":w.load_json(state["outbox"]),"tip_hash":tip["bestblockhash"],"tip_height":120,"block_hash":state["one"]["block_hash"]}
            log("NEW MONOTONIC SIX-CONFIRMATION EVENT ON REPLACEMENT CHAIN: PASS")
            return state["reconfirmed"]
        def finish(body):
            need("reconfirmed" in state and set(body)=={"checkpoint","tip_hash","confirmations","txid","tests","signer_rpc_audit","debian_restart"},"unexpected completion")
            cp=read_checkpoint_readonly(exe_db);txid=state["ticket"]["bundle"]["intent"]["unsigned_txid"]
            need(cp==body["checkpoint"] and cp["sequence"]==9 and cp["status"]=="confirmed"
                and body["txid"]==txid and body["confirmations"]==6 and body["tip_hash"]==state["reconfirmed"]["tip_hash"]
                and body["tests"]==rz.CLIENT_TESTS,"distributed final state mismatch")
            rz.validate_audit(body["signer_rpc_audit"],{"walletprocesspsbt":1,"finalizepsbt":1,"sendrawtransaction":0})
            rz.check_audit(folder,{"walletprocesspsbt":0,"finalizepsbt":0,"sendrawtransaction":1})
            need([c["sequence"] for c in state["checkpoint_log"]]==list(range(1,10)),"checkpoint sequence log mismatch")
            need(probe.dump(m1_db)==state["m1_after_breaker"],"M1 archive mutated after intentional governance transition")
            replay=reconcile_now()
            need(replay["status"]=="confirmed" and replay["replayed"] is True and replay["event"]["event_version"]==5,"final reconfirmation replay mismatch")
            need(body["debian_restart"]["old_pid"]!=body["debian_restart"]["new_pid"] and body["debian_restart"]["tip_hash"]==state["reorg"]["tip_hash"],"Debian restart evidence mismatch")
            report=dict(network="regtest",txid=txid,confirmations=6,prior_confirmations=6,reorg_confirmations=0,sequence=9,final_checkpoint=cp["checkpoint_hash"],
                   state="confirmed",previous_tip=state["reorg"]["old_tip"],replacement_tip=state["reorg"]["tip_hash"],
                   replacement_block=state["reconfirmed"]["block_hash"],host_restart=state["host_restart"],debian_restart=body["debian_restart"],
                   tests=rz.CLIENT_TESTS+rz.HOST_TESTS,
                   receipt_hash=state["receipt"]["receipt_hash"],payout_sats=125000,change_sats=874500,fee_sats=500,
                   tip_hash=body["tip_hash"],authorization_ref=state["ticket"]["bundle"]["intent"]["authorization_ref"],
                   mode="disposable-pair-a-distributed-resilience",production=False)
            redacted = {"schema":"thronos/pair-a/ops1b-acceptance/v1", "network":"regtest",
                        "production":False, "status":"pass", "sequence":9,
                        "confirmations":6, "reorg_confirmations":0,
                        "scenarios":{name:"pass" for name in rz.CLIENT_TESTS+rz.HOST_TESTS}}
            state["final_redacted"]=redacted
            return report
        def control(path,body):
            with lock:
                if path=="/clock" and body is None:return {"unix_ms":time.time_ns()//1_000_000}
                if path=="/register" and body is not None:return register(body)
                if path=="/ticket" and body=={}:return ticket()
                if path=="/signed" and body is not None:return broadcast(body)
                if path=="/confirm" and body=={}:return confirm(body)
                if path=="/breaker" and body is not None:return open_breaker(body)
                if path=="/reorg" and body is not None:return reorg(body)
                if path=="/witness-down" and body is not None:return witness_down(body)
                if path=="/witness-up" and body is not None:return witness_up(body)
                if path=="/restart-host" and body is not None:return restart_host(body)
                if path=="/observe-one" and body is not None:return observe_one(body)
                if path=="/reconfirm" and body is not None:return reconfirm(body)
                if path=="/finish" and body is not None:return finish(body)
                return None
        endpoint(stack,tls,"control",CONTROL,"m2-b37-disposable-control",control,gate=gate,done=done)
        endpoint(execution_stack,tls,"execution",EXECUTION,"thronos-regtest-signer",execution)
        # Client kit has only disposable client TLS credentials, never role/Bitcoin keys.
        cfg={"protocol":"ops1b-r2","link":LINK,"ca_sha256":tls["ca_sha256"],"server_cert_sha256":tls["server"][2]}
        # Transfer only ephemeral TLS material, never executable code or wallet keys.
        with zipfile.ZipFile(kit,"x",compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("session.json",f._canonical(cfg))
            z.write(tls["ca_file"],"ca.pem")
            for role in ("control","execution","m2"):
                z.write(tls[role][0],role+".pem");z.write(tls[role][1],role+".key")
        print("CLIENT KIT SHA256:", sha(kit.read_bytes()), flush=True); log("WAITING FOR DEBIAN B3.8-B; transfer kit now")
        try:
            if not done.wait(max(0,cancellation.deadline-time.monotonic())):
                cancellation.cancel("SESSION_EXPIRED")
            cancellation.check()
            need(gate.finished and "final_redacted" in state,"distributed acceptance incomplete; no PASS")
        except BaseException:
            cancellation.cancel()
            raise
        # Endpoint shutdown joins request workers before producing evidence.
    cancellation.check()
    w.write_json_atomic(evidence_dir/"result.json",state["final_redacted"])
    log("ALL 22 DISPOSABLE SCENARIOS VERIFIED")
    log("TEMPORARY HOST SERVICES STOPPED")
    log("M2-B3.8-B DISTRIBUTED REGTEST RESTART ROLLBACK AND RECONFIRMATION: PASS")

@contextmanager
def closing_witness(path):
    store=SQLiteWitness(path)
    try:yield store
    finally:store.db.close()

def client_main(exe):
    cfg=strict_json((SESSION/"session.json").read_bytes());need(cfg.get("protocol")=="ops1b-r2" and cfg["link"]==LINK,"wrong Pair A link or session revision")
    tls=dict(ca_file=str(SESSION/"ca.pem"),ca_sha256=cfg["ca_sha256"],server=(None,None,cfg["server_cert_sha256"]))
    for role in ("control","execution","m2"):
        tls[role]=(str(SESSION/(role+".pem")),str(SESSION/(role+".key")))
    control_args=tls_args(tls,"control",CONTROL);control_op=opener(control_args)
    call=lambda path,payload=None:http_call(control_op,control_args["base_url"],path,payload,control=True)
    start=time.time_ns()//1_000_000;mono=time.monotonic_ns()
    clock=call("/clock");end=time.time_ns()//1_000_000;elapsed=(time.monotonic_ns()-mono)//1_000_000
    offset=clock["unix_ms"]-(start+end)/2
    need(end>=start and abs((end-start)-elapsed)<250 and abs(offset)+elapsed/2<=4000 and elapsed<=2000,"clock offset exceeds safe window; synchronize clocks, not contracts")
    log(f"AUTHENTICATED CLOCK OFFSET: {offset/1000:+.3f}s; RTT {elapsed}ms")
    with tempfile.TemporaryDirectory(prefix="m2-b38-debian-") as tmp, ExitStack() as stack:
        folder=Path(tmp);ac.configure(folder);rpc,wallet,restart_core=stack.enter_context(core(exe,folder,False))
        until(lambda:peer_ok(rpc,False),60)
        reserve=wallet.call("getnewaddress","","bech32");change=wallet.call("getnewaddress","","bech32")
        need(reserve!=change and all(wallet.call("getaddressinfo",addr)["ismine"] for addr in (reserve,change)),"local wallet ownership invalid")
        receipt_key=f.Ed25519PrivateKey.generate()
        receipt_pub=b64u(public_key_bytes(receipt_key.public_key()))
        log("DEBIAN GENERATED LOCAL BITCOIN AND RECEIPT KEYS; NO PRIVATE KEY EXPORT")
        setup=call("/register",{"reserve":reserve,"change":change,"receipt_public_key":receipt_pub})
        registry=setup["registry"]
        need(registry_sha256(registry)==setup["registry_sha256"],"fixture registry digest mismatch")
        rec=next(r for r in registry["keys"] if r["role"]=="receipt")
        need(rec["public_key"]==receipt_pub,"host registry changed Debian receipt key")
        policy=folder/"policy.json";policy.write_bytes(base64.b64decode(setup["policy_b64"],validate=True))
        verify=dict(policy_path=str(policy),policy_fingerprint=setup["policy_fingerprint"],root_public_key_b64=setup["root_public_key_b64"],
                    root_fingerprint=setup["root_fingerprint"],witness=tls_args(tls,"m2",ADMISSION))
        exe_args=tls_args(tls,"execution",EXECUTION);remote=RemoteExecutionWitness(exe_args)
        config=local_config(folder,rpc,registry,verify,{"url":exe_args["base_url"],"client_cert":exe_args["client_cert"],"client_key":exe_args["client_key"],"ca_file":exe_args["ca_file"],"ca_sha256":exe_args["ca_sha256"]})
        config["m2_regtest_execution"]["signing"]=True
        stack.enter_context(fixture_pins(registry))
        # Fixture transport only: use a TLS1.3 pinned private CAS adapter instead of
        # the legacy HTTPS client. Actual journal, receipt and verifier logic unchanged.
        def make_private_witness(c):
            need(c["witness"]==config["witness"],"unexpected witness config")
            return remote
        stack.enter_context(patch.object(w,"make_witness",make_private_witness))
        def sync(height,tip):
            def check():
                info=rpc.call("getblockchaininfo")
                need(info["chain"]=="regtest","wrong local chain")
                return info["blocks"]==height and info["bestblockhash"]==tip
            until(check,120)
        sync(setup["tip_height"],setup["tip_hash"]);need(peer_ok(rpc,False),"private P2P disconnected")
        utxo=rpc.call("gettxout",setup["funding_txid"],setup["funding_vout"],True)
        need(utxo and utxo["confirmations"]==6 and utxo["value"]==Decimal("0.01") and utxo["scriptPubKey"]["hex"]==wallet.call("getaddressinfo",reserve)["scriptPubKey"],"local reserve mismatch")
        until(lambda:wallet.call("getbalances")["mine"]["trusted"]>=Decimal("0.01"),30)
        log("DEBIAN INDEPENDENT CORE TIP AND FUNDED UTXO: PASS")
        with closing(DurableJournal(config["journal_file"],config["signed_transaction_dir"],remote,authority_id=boot.FRESH_AUTHORITY_ID,
                      registry=registry,bootstrap=True,bootstrap_authorization=setup["genesis"])) as j:
            need(j.assert_synchronized()["sequence"]==1,"distributed genesis not bound")
        log("DEBIAN JOURNAL TO WINDOWS EXECUTION WITNESS GENESIS: PASS")
        ticket=call("/ticket",{})
        bundle=ticket["bundle"];handoff=ticket["handoff"];intent=bundle["intent"]
        ready=max(parse_time(bundle["operator_approval"]["approved_at"]).timestamp(),parse_time(bundle["grant"]["issued_at"]).timestamp(),
            handoff["receipt"]["committed_at"],handoff["historical_admission"]["checked_at"])
        wait=ready-time.time();need(wait<=4.0,"ticket issued too far in future")
        if wait>0:time.sleep(wait+.1)
        psbt=base64.b64decode(ticket["psbt_b64"],validate=True);original=folder/"original.psbt";original.write_bytes(psbt)
        need(intent["input_outpoint"]=={"txid":setup["funding_txid"],"vout":setup["funding_vout"]} and intent["change_address"]==change and
              intent["payout_sat"]==125000 and intent["fee_sat"]==500 and intent["change_amount_sat"]==874500,"unexpected fixture payout")
        txid=intent["unsigned_txid"];verify_core_state(rpc,intent)
        need(wallet.call("getaddressinfo",intent["change_address"])["ismine"] and not wallet.call("getaddressinfo",intent["destination_address"])["ismine"],"payout role ownership mismatch")
        # Production workflow methods, exact fixture-local per-role permissions.
        # Audit actual local Core calls: no broadcast method from Debian.
        job=rz.job(config,ticket,receipt_key,original,folder,remote_args=exe_args)
        rz.run(job,"sign-crash",73)
        with closing(w.make_journal(config,remote)) as j:
            cp=j.assert_synchronized();row=j.get_reservation(intent["authorization_ref"])
            need(cp["sequence"]==4 and cp["status"]=="signing_stage_saved" and not row["receipt_json"],"durable signer crash checkpoint mismatch")
            need(j.read_signing_stage(intent["authorization_ref"])!=psbt,"signing stage not produced")
        log("DEBIAN SIGNER WORKER HARD EXIT AFTER DURABLE CORE SIGNATURE: PASS")
        signed=rz.run(job,"sign-recover",0)
        need(signed["status"]=="recovered_without_resigning" and signed["txid"]==txid,"signing recovery mismatch")
        signer_audit=rz.check_audit(folder,{"walletprocesspsbt":1,"finalizepsbt":1,"sendrawtransaction":0})
        with patch.object(w,"make_rpc",side_effect=RuntimeError("export must not open Core RPC")):
            exported=w.export_m2_signed(config,bundle)
            try:w.recover_m2_signing(config,handoff,bundle,original,receipt_key,explicit_confirmation="RECOVER SIGN REGTEST "+txid)
            except ContractError as exc:need(exc.code=="RECOVERY_STATE_INVALID","unexpected repeated recovery rejection: "+exc.code)
            else:raise RuntimeError("repeated signer recovery accepted")
        log("DEBIAN FRESH SIGNER WORKER RECOVERED WITHOUT SECOND SIGNATURE: PASS")
        need(exported["receipt"]==signed["receipt"] and exported["broadcast_authorized"] is False,"durable export mismatch")
        raw=exported["raw_tx"];receipt=exported["receipt"]
        log("DEBIAN EXISTING M2 SIGNING, DURABLE RECEIPT AND EXPORT: PASS",txid)
        outbox=folder/"events.json"
        events=call("/signed",{"signed_tx_hex":raw.hex(),"receipt":receipt});w.write_json_atomic(outbox,events)
        imported=w.import_events(config,outbox,registry,remote);need(imported[-1]["event_state"]=="broadcast","signed broadcast event rejected")
        # Current admission succeeds before the intentional governance transition.
        w._verify_m2_current(config,bundle,registry,handoff,psbt,operation="signing")
        before=remote.read()
        opened=call("/breaker",{})
        need(opened["state"]=="open" and opened["version"]==2,"breaker transition missing")
        try:w._verify_m2_current(config,bundle,registry,handoff,psbt,operation="signing")
        except ContractError as exc:
            need(exc.code=="M2_INDEPENDENT_VERIFICATION_REJECTED" and str(exc)=="M2_WITNESS_ADMISSION_REJECTED","unexpected breaker rejection: "+exc.code+" "+str(exc))
        else:raise RuntimeError("open breaker accepted current admission")
        need(remote.read()==before,"breaker rejection mutated execution checkpoint")
        log("SIGNED GOVERNANCE OPEN BREAKER BLOCKS REMOTE CURRENT ADMISSION: PASS")
        confirmed=call("/confirm",{})
        sync(confirmed["tip_height"],confirmed["tip_hash"])
        # Avoid txindex startup lag: locate the payout by the first of six new blocks.
        blockhash=rpc.call("getblockhash",confirmed["tip_height"]-5)
        verbose=rpc.call("getrawtransaction",txid,True,blockhash)
        need(verbose["txid"]==txid and verbose["confirmations"]==6 and verbose["hex"]==raw.hex(),"Debian independent confirmation mismatch")
        w.write_json_atomic(outbox,confirmed["outbox"]);w.import_events(config,outbox,registry,remote)
        with closing(w.make_journal(config,remote)) as j:
            cp=j.assert_synchronized()
            need(cp["sequence"]==7 and cp["status"]=="confirmed" and j.get_reservation(intent["authorization_ref"])["status"]=="confirmed","durable final state mismatch")
        log("DEBIAN INDEPENDENT SIX CONFIRMATIONS AND DURABLE JOURNAL: PASS")
        before=remote.read()
        stale=folder/"stale-journal";stale.mkdir()
        with closing(sqlite3.connect(config["journal_file"])) as src,closing(sqlite3.connect(str(stale/"journal.sqlite"))) as dst:src.backup(dst)
        shutil.copyfile(config["journal_file"]+".anchor.json",stale/"journal.sqlite.anchor.json")
        # No mocked time: wait out the actual 120-second grant.
        delay=parse_time(bundle["grant"]["expires_at"]).timestamp()-time.time()+5.0
        need(delay<=130,"unexpected grant delay")
        log("WAITING FOR REAL GRANT EXPIRY:",max(0,int(delay)),"seconds")
        if delay>0:time.sleep(delay)
        with patch.object(w,"make_rpc",side_effect=RuntimeError("expired request touched Core RPC")):
            try:w.sign_m2_psbt(config,handoff,bundle,original,receipt_key,explicit_confirmation="SIGN REGTEST "+txid)
            except ContractError as exc:need(exc.code=="GRANT_EXPIRED","unexpected expiry rejection: "+exc.code)
            else:raise RuntimeError("expired grant accepted signing")
            archive=w.export_m2_signed(config,bundle)
        need(archive["raw_tx"]==raw and archive["receipt"]==receipt and archive["broadcast_authorized"] is False
             and remote.read()==before,"expired historical export altered durable state")
        log("REAL GRANT EXPIRY BLOCKS NEW SIGNING; HISTORICAL EXPORT ONLY: PASS")
        reorg=call("/reorg",{})
        sync(reorg["tip_height"],reorg["tip_hash"])
        need(reorg["tip_height"]==114 and rpc.call("getblockhash",108)!=reorg["old_block"],"Debian did not adopt competing chain")
        unspent=rpc.call("gettxout",setup["funding_txid"],setup["funding_vout"],False)
        need(unspent and unspent["value"]==Decimal("0.01"),"Debian confirms reserve input not spent on competing best chain")
        w.write_json_atomic(outbox,reorg["outbox"]);events=w.import_events(config,outbox,registry,remote)
        need(events[-1]["event_state"]=="reconciliation_required","reorg event rejected")
        with closing(w.make_journal(config,remote)) as j:
            cp=j.assert_synchronized()
            need(cp["sequence"]==8 and cp["status"]=="reconciliation_required" and j.get_reservation(intent["authorization_ref"])["status"]=="reconciliation_required","reorg journal not safely blocked")
            need(j.db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0]==1 and j.db.execute("SELECT COUNT(*) FROM events").fetchone()[0]==4,"duplicate durable reservation or event")
            w.import_events(config,outbox,registry,remote)
            need(j.assert_synchronized()==cp,"reorg import replay mutated checkpoint")
        log("DEBIAN INDEPENDENT LONGER BRANCH AND DURABLE RECONCILIATION INTERLOCK: PASS")
        stale_config=dict(config,journal_file=str(stale/"journal.sqlite"),signed_transaction_dir=str(stale/"signed"))
        try:
            with closing(w.make_journal(stale_config,remote)) as j:j.assert_synchronized()
        except ContractError as exc:need(exc.code=="INDEPENDENT_CHECKPOINT_DIVERGENCE","unexpected stale journal rejection: "+exc.code)
        else:raise RuntimeError("rolled back journal accepted")
        log("STALE JOURNAL + MATCHING OLD ANCHOR REJECTED BY CURRENT WITNESS: PASS")
        snapshot=probe.dump(Path(config["journal_file"]))
        offline=call("/witness-down",{})
        need(offline["checkpoint"]==cp and offline["state"]=="offline","unexpected outage")
        from urllib.error import URLError
        try:
            with closing(w.make_journal(config,remote)) as j:j.assert_synchronized()
        except (URLError,TimeoutError,ConnectionError):pass
        else:raise RuntimeError("unavailable witness did not block journal synchronization")
        need(snapshot==probe.dump(Path(config["journal_file"])),"outage mutated journal")
        log("ACTUAL WITNESS LISTENER OUTAGE BLOCKS JOURNAL WITHOUT MUTATION: PASS")
        resumed=call("/witness-up",{})
        need(resumed["checkpoint"]==cp and resumed["port"]==EXECUTION_RESTART,"wrong resumed witness")
        exe_args=tls_args(tls,"execution",EXECUTION_RESTART)
        remote=RemoteExecutionWitness(exe_args);config["witness"]["url"]=exe_args["base_url"]
        with closing(w.make_journal(config,remote)) as j:need(j.assert_synchronized()==cp,"reopened witness mismatch")
        host_restart=call("/restart-host",{})
        need(host_restart["tip_hash"]==reorg["tip_hash"],"host restart tip mismatch")
        debian_restart=restart_core()
        sync(reorg["tip_height"],reorg["tip_hash"]);until(lambda:peer_ok(rpc,False),60)
        with closing(w.make_journal(config,remote)) as j:need(j.assert_synchronized()==cp,"restarted local journal mismatch")
        one=call("/observe-one",{})
        sync(one["tip_height"],one["tip_hash"]);verbose=rpc.call("getrawtransaction",txid,True,one["block_hash"])
        need(verbose["hex"]==raw.hex() and verbose["confirmations"]==1 and remote.read()==cp,"independent one-confirmation hold mismatch")
        final=call("/reconfirm",{})
        sync(final["tip_height"],final["tip_hash"]);verbose=rpc.call("getrawtransaction",txid,True,final["block_hash"])
        need(verbose["hex"]==raw.hex() and verbose["confirmations"]==6 and final["block_hash"]!=reorg["old_block"],"independent replacement confirmation mismatch")
        w.write_json_atomic(outbox,final["outbox"]);w.import_events(config,outbox,registry,remote)
        with closing(w.make_journal(config,remote)) as j:
            cp=j.assert_synchronized()
            need(cp["sequence"]==9 and cp["status"]=="confirmed" and j.get_reservation(intent["authorization_ref"])["status"]=="confirmed"
                and j.db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0]==1
                and j.db.execute("SELECT COUNT(*) FROM events").fetchone()[0]==5,"new durable confirmation state mismatch")
        with patch.object(w,"make_rpc",side_effect=RuntimeError("historical export touched Core")):
            archive=w.export_m2_signed(config,bundle)
        need(archive["raw_tx"]==raw and archive["receipt"]==receipt and archive["broadcast_authorized"] is False,"post-reorg historical export mismatch")
        w.import_events(config,outbox,registry,remote);need(remote.read()==cp,"final event import replay changed checkpoint")
        log("DEBIAN RESTARTED CORE AND JOURNAL; SAME TX SIX CONFIRMATIONS ON REPLACEMENT CHAIN: PASS")
        result=call("/finish",{"checkpoint":cp,"tip_hash":final["tip_hash"],"confirmations":6,"txid":txid,"tests":rz.CLIENT_TESTS,"signer_rpc_audit":signer_audit,"debian_restart":debian_restart})
        need(result["txid"]==txid and result["final_checkpoint"]==cp["checkpoint_hash"] and result["state"]=="confirmed","host final receipt mismatch")
        log("M2-B3.8-B DISTRIBUTED REGTEST RESTART ROLLBACK AND RECONFIRMATION: PASS")
    log("NO OPERATIONAL WALLET, DATABASE OR PRODUCTION STATE TOUCHED")

def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest="mode",required=True)
    h=sub.add_parser("host");h.add_argument("--bitcoind",type=Path,required=True);h.add_argument("--kit",type=Path,required=True);h.add_argument("--evidence",type=Path,required=True)
    c=sub.add_parser("client");c.add_argument("--bitcoind",type=Path,required=True)
    for subparser in (h,c):
        subparser.add_argument("--mapping",type=Path,required=True)
    c.add_argument("--session-dir",type=Path,required=True)
    from run_ops1b import verify_package
    verify_package()
    a=p.parse_args();flags()
    global HOST,PEER,LINK,SESSION
    LINK=strict_json(a.mapping.read_bytes())
    HOST,PEER=transport.validate_pair_a(LINK)
    if a.mode=="client": SESSION=a.session_dir.resolve(strict=True)
    exe=a.bitcoind.resolve(strict=True);need(exe.is_file(),"missing executable")
    if a.mode=="host": host_main(exe,a.kit.absolute(),a.evidence.absolute())
    else:
        try:client_main(exe)
        except (Exception,KeyboardInterrupt):
            # One authenticated best-effort abort, never retry a mutation.
            try:
                cfg=strict_json((SESSION/"session.json").read_bytes())
                if cfg.get("protocol")!="ops1b-r2" or cfg.get("link")!=LINK:raise ac.AcceptanceError("INVALID_REQUEST")
                tls=dict(ca_file=str(SESSION/"ca.pem"),ca_sha256=cfg["ca_sha256"],server=(None,None,cfg["server_cert_sha256"]),
                    control=(str(SESSION/"control.pem"),str(SESSION/"control.key")))
                args=tls_args(tls,"control",CONTROL)
                http_call(opener(args),args["base_url"],"/abort",{},control=True)
            except Exception:pass
            raise

if __name__=="__main__":
    try: main()
    except (Exception,KeyboardInterrupt) as exc:
        ac.report("host" if "host" in sys.argv[1:2] else "client",exc)
        print("ACCEPTANCE STOPPED:", type(exc).__name__, flush=True)
        raise SystemExit(1) from None

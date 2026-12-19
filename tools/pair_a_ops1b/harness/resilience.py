"""Disposable M2 hard-exit worker boundary. No operational configuration supported."""
from __future__ import annotations
import json, os, subprocess, sys
sys.path.insert(0,str(__import__("pathlib").Path(__file__).resolve().parent))
from acceptance_control import confirm
import acceptance_control as ac
from pathlib import Path
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

CLIENT_TESTS=["signer_hard_exit_after_stage","fresh_worker_recovery_no_resign","remote_signed_breaker_rejection",
              "actual_grant_expiry","expired_historical_export","independent_longer_chain_reorg","journal_reorg_replay","stale_journal_rejected","real_witness_outage","debian_core_restart","one_confirmation_hold","independent_six_reconfirmation","final_event_replay"]
HOST_TESTS=["broadcast_hard_exit_after_send","fresh_worker_no_resend","six_confirmations_before_reorg","pending_outbox_hold","stale_witness_rejected","witness_restart","windows_core_restart","monotonic_reconfirmation_event","final_reconfirmation_replay"]
CRITICAL={"walletprocesspsbt","finalizepsbt","sendrawtransaction"}
def need(ok,msg):
    if not ok:raise RuntimeError(msg)

def job(config,ticket,key,original,folder,*,remote_args=None,receipt=None,raw=None,outbox=None):
    return dict(config=config,ticket=ticket,private_key=key.private_bytes_raw().hex(),
                original=str(original),folder=str(folder),remote_args=remote_args,receipt=receipt,
                raw=raw.hex() if raw is not None else None,outbox=str(outbox) if outbox else None)

def run(job,mode,exit_code):
    ac.check_active()
    folder=Path(job["folder"]);result=folder/("worker-"+mode+".json")
    need(not result.exists(),"worker output already exists")
    p=subprocess.run([sys.executable,"-I","-B",str(Path(__file__).resolve()),mode],
                     input=json.dumps(job).encode(),timeout=600,check=False)
    ac.check_active()
    need(p.returncode==exit_code,f"{mode}: expected exit {exit_code}; got {p.returncode}")
    if exit_code:
        need(not result.exists(),"crash worker unexpectedly returned output")
        return None
    return json.loads(result.read_bytes())

def audit(folder,mode,method,phase):
    with (folder/"rpc-audit.jsonl").open("a",encoding="ascii") as f:
        f.write(json.dumps(dict(mode=mode,method=method,phase=phase),sort_keys=True)+"\n")
        f.flush();os.fsync(f.fileno())

def check_audit(folder,expected):
    rows=[json.loads(line) for line in (folder/"rpc-audit.jsonl").read_text().splitlines()]
    validate_audit(rows,expected)
    return rows

def validate_audit(rows,expected):
    need(type(rows) is list and all(type(x) is dict and set(x)=={"mode","method","phase"} and x["method"] in CRITICAL and x["phase"] in {"call","returned"} for x in rows),"invalid audit records")
    for m,count in expected.items():
        need(sum(x["method"]==m and x["phase"]=="call" for x in rows)==count,"wrong critical RPC call count: "+m)
        need(sum(x["method"]==m and x["phase"]=="returned" for x in rows)==count,"wrong successful critical RPC count: "+m)
    return rows

@contextmanager
def no_critical_rpc(workflow):
    real=workflow.make_rpc
    class ReadOnly:
        def __init__(self,rpc):self.rpc=rpc
        def call(self,method,*args):
            need(method not in CRITICAL,"replay or reconciliation attempted critical RPC: "+method)
            return self.rpc.call(method,*args)
    with patch.object(workflow,"make_rpc",lambda *a,**kw:ReadOnly(real(*a,**kw))):
        yield

def worker(mode,job):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import distributed as d
    d.flags();folder=Path(job["folder"]).resolve(strict=True)
    signer=mode.startswith("sign-")
    need(folder.name.startswith("m2-b38-debian-" if signer else "m2-b38-host-"),"not disposable worker folder")
    ac.configure(folder)
    cfg=job["config"];ticket=job["ticket"];bundle=ticket["bundle"];handoff=ticket["handoff"]
    original=Path(job["original"]).resolve(strict=True)
    need(original==folder/"original.psbt" and cfg["bitcoin_wallet"]==d.WALLET,"invalid disposable worker paths")
    need(Path(cfg["bitcoin_cookie_file"]).resolve()==folder/"bitcoin/regtest/.cookie","wrong cookie")
    need(Path(cfg["journal_file"]).resolve()==folder/"journal.sqlite" and Path(cfg["registry_file"]).resolve()==folder/"registry.json"
         and Path(cfg["registry_pin_file"]).resolve()==folder/"registry-pin.json" and Path(cfg["signed_transaction_dir"]).resolve()==folder/"signed","invalid disposable worker config")
    need(cfg["bitcoin_rpc_url"].startswith("http://127.0.0.1:") and cfg["m2_regtest_execution"]=={"signing":signer,"broadcast":not signer},"invalid worker role")
    registry=d.w.load_json(cfg["registry_file"]);key=d.f.Ed25519PrivateKey.from_private_bytes(bytes.fromhex(job["private_key"]))
    txid=bundle["intent"]["unsigned_txid"]
    real=d.w.make_rpc
    class Audited:
        def __init__(self,rpc):self.rpc=rpc
        def call(self,method,*args):
            if signer:need(method!="sendrawtransaction","signer broadcast forbidden")
            else:need(method not in {"walletprocesspsbt","finalizepsbt"},"broadcaster signing forbidden")
            if mode=="sign-crash" and method=="finalizepsbt":
                # Calling finalize is deliberately prevented; stage and witness must already be durable.
                os._exit(73)
            if mode=="sign-recover":need(method!="walletprocesspsbt","recovery attempted another signature")
            if mode=="broadcast-recover":need(method!="sendrawtransaction","recovery attempted a second send")
            deadline=None
            if signer and method in {"walletprocesspsbt","finalizepsbt"}:
                import time
                end=d.parse_time(bundle["grant"]["expires_at"]).timestamp()
                deadline=time.monotonic()+max(0,end-time.time())
            confirm(method,args,"txid="+txid,deadline=deadline)
            ac.check_active()
            if deadline is not None and time.monotonic()>=deadline:
                raise ac.AcceptanceError("GRANT_EXPIRED")
            if method in CRITICAL:audit(folder,mode,method,"call")
            value=self.rpc.call(method,*args)
            if method in CRITICAL:audit(folder,mode,method,"returned")
            if mode=="broadcast-crash" and method=="sendrawtransaction":
                need(value==txid,"wrong Core txid")
                # The actual send succeeded; no outbox event has been written.
                os._exit(74)
            return value
    with ExitStack() as stack:
        stack.enter_context(d.fixture_pins(registry))
        stack.enter_context(patch.object(d.w,"make_rpc",lambda *a,**kw:Audited(real(*a,**kw))))
        if signer:
            remote=d.RemoteExecutionWitness(job["remote_args"])
            stack.enter_context(patch.object(d.w,"make_witness",lambda c:remote))
            if mode=="sign-crash":
                d.w.sign_m2_psbt(cfg,handoff,bundle,original,key,explicit_confirmation="SIGN REGTEST "+txid)
                raise RuntimeError("sign crash boundary not reached")
            need(mode=="sign-recover","unknown signer worker")
            result=d.w.recover_m2_signing(cfg,handoff,bundle,original,key,explicit_confirmation="RECOVER SIGN REGTEST "+txid)
        else:
            need(mode in {"broadcast-crash","broadcast-recover"},"unknown broadcast worker")
            need(Path(cfg["witness_database"]).resolve()==folder/"execution.sqlite" and Path(job["outbox"]).resolve()==folder/"events.json","invalid broadcaster paths")
            result=d.w.broadcast_m2_transaction(cfg,handoff,bundle,original,job["receipt"],bytes.fromhex(job["raw"]),key,
                     explicit_confirmation="BROADCAST REGTEST "+txid,outbox_path=job["outbox"])
            need(mode=="broadcast-recover","broadcast crash boundary not reached")
        d.w.write_json_atomic(folder/("worker-"+mode+".json"),result)

if __name__=="__main__":
    need(len(sys.argv)==2 and sys.argv[1] in {"sign-crash","sign-recover","broadcast-crash","broadcast-recover"},"invalid worker mode")
    raw=sys.stdin.buffer.read(4*1024*1024+1);need(len(raw)<=4*1024*1024,"oversized worker job")
    worker(sys.argv[1],json.loads(raw))

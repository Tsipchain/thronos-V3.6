"""Disposable-only regression: no wallet, no Bitcoin RPC, no non-loopback peer."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tools/pair_a_ops1b/harness"


class ControlTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("r1_control", HARNESS / "acceptance_control.py")
        self.ac = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.ac)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)

    def test_registration_consumed_before_mutation(self):
        ac = self.ac
        cancel = ac.configure(self.path)
        gate = ac.RequestGate(cancel)
        gate.begin("register")
        with self.assertRaisesRegex(ac.AcceptanceError, "DUPLICATE_REGISTER"):
            gate.begin("register")
        with self.assertRaisesRegex(ac.AcceptanceError, "REQUEST_IN_PROGRESS"):
            gate.begin("ticket")
        gate.complete("register")
        with self.assertRaisesRegex(ac.AcceptanceError, "DUPLICATE_REGISTER"):
            gate.begin("register")
        cancel.cancel()
        with self.assertRaisesRegex(ac.AcceptanceError, "SESSION_CANCELLED"):
            gate.begin("ticket")
        self.assertTrue((self.path/"acceptance-cancelled").is_file())
        with self.assertRaisesRegex(ac.AcceptanceError, "SESSION_CANCELLED"):
            ac.configure(self.path)

    def test_approval_cancel_while_terminal_waits(self):
        ac = self.ac
        cancel = ac.configure(self.path)
        entered, release = threading.Event(), threading.Event()
        class Terminal(io.StringIO):
            def readline(self):
                entered.set()
                release.wait(5)
                return "APPROVE REGTEST createwallet wrong\n"
        timer = threading.Thread(target=lambda: (entered.wait(5), cancel.cancel()), daemon=True)
        timer.start()
        try:
            with patch.object(ac,"open",lambda *a,**k:Terminal(),create=True):
                with self.assertRaisesRegex(ac.AcceptanceError,"SESSION_CANCELLED"):
                    ac.confirm("createwallet", ["disposable"])
                with self.assertRaises(ac.AcceptanceError):
                    ac.confirm("getblockchaininfo", [])
        finally:
            release.set()
            timer.join(5)

    def test_approval_timeout_does_not_authorize_late_input(self):
        ac = self.ac
        ac.configure(self.path)
        release = threading.Event()
        class Terminal(io.StringIO):
            def readline(self):
                release.wait(5)
                return "YES\n"
        try:
            with patch.object(ac,"open",lambda *a,**k:Terminal(),create=True):
                with self.assertRaisesRegex(ac.AcceptanceError,"APPROVAL_TIMEOUT"):
                    ac.confirm("sendtoaddress", ["fixture"], deadline=time.monotonic()+.05)
        finally:
            release.set()
        self.assertTrue((self.path/"acceptance-cancelled").exists())
        with self.assertRaises(ac.AcceptanceError):
            ac.confirm("getnewaddress", [])

    def test_delayed_exact_approval(self):
        ac = self.ac
        ac.configure(self.path)
        token=hashlib.sha256(b'createwallet\n["fixture"]').hexdigest()[:16]
        class Terminal(io.StringIO):
            def readline(self):
                time.sleep(.15)
                return "APPROVE REGTEST createwallet "+token+"\n"
        with patch.object(ac,"open",lambda *a,**k:Terminal(),create=True):
            ac.confirm("createwallet", ["fixture"], deadline=time.monotonic()+2)
        ac.check_active()

    def test_diagnostics_fixed_vocabulary(self):
        ac = self.ac
        class PrivateError(Exception):
            code = "PRIVATE_SECRET"
        for err in (PrivateError("PRIVATE_SECRET"), RuntimeError("PRIVATE_SECRET"),
                    OSError("PRIVATE_SECRET"), TimeoutError("PRIVATE_SECRET"),
                    ac.AcceptanceError("PRIVATE_SECRET"), ac.AcceptanceError({})):
            result = ac.diagnostic("/PRIVATE_SECRET", err)
            self.assertNotIn("PRIVATE_SECRET",json.dumps(result))
            self.assertEqual(result["stage"],"unknown")
            self.assertIn(result["code"],ac.SAFE_CODES)
        self.assertEqual(ac.diagnostic("/register", TimeoutError())["code"],"NETWORK_TIMEOUT")

    def test_real_grant_boundary_not_extended(self):
        src = (HARNESS/"distributed.py").read_text()
        self.assertEqual(src.count("grant_seconds=120"),1)
        self.assertIn("actual_grant_expiry", (HARNESS/"resilience.py").read_text())
        self.assertIn('now=utc_now()\n            if int(now.timestamp())>=f.NOW+60',src)

    def test_loopback_authenticated_control_heartbeat_disconnect_and_cleanup(self):
        """Actual TLS1.3 endpoint, scaled limits; no Core or actual approvals."""
        out=self.path/"out"
        subprocess.run([sys.executable,str(ROOT/"scripts/build_pair_a_ops1b.py"),"--out",str(out)],check=True)
        pkg=self.path/"pkg"
        with zipfile.ZipFile(next(out.glob("*.zip"))) as z:z.extractall(pkg)
        code=r"""
import sys,time,threading,tempfile
from pathlib import Path
from contextlib import ExitStack
from urllib.request import Request
sys.path.insert(0,sys.argv[1])
import distributed as d
import acceptance_control as ac
d.HOST=d.PEER="127.0.0.1"
ac.HEARTBEAT_SECONDS=.05
ac.CONTROL_READ_SECONDS=.5
for disconnect in (False,True):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        folder=Path(tmp); cancel=ac.configure(folder); gate=ac.RequestGate(cancel);done=threading.Event()
        tls=d.probe.provision_tls(folder,d.HOST)
        entered=threading.Event();calls=[]
        def dispatch(path,body):
            calls.append(path);entered.set()
            for _ in range(50 if not disconnect else 250):
                cancel.check();time.sleep(.02)
            return {"test":"ok"}
        server=d.endpoint(stack,tls,"control",0,"m2-b37-disposable-control",dispatch,gate=gate,done=done)
        args=d.tls_args(tls,"control",server.server_port,local=True);op=d.opener(args)
        if not disconnect:
            assert d.http_call(op,args["base_url"],"/register",{},control=True)=={"test":"ok"}
            try:d.http_call(op,args["base_url"],"/register",{},control=True)
            except ac.AcceptanceError as e:assert e.code=="DUPLICATE_REGISTER"
            else:raise AssertionError("duplicate accepted")
        else:
            req=Request(args["base_url"]+"/register",data=b"{}",headers={"Content-Type":"application/json"})
            with op.open(req,timeout=2) as res:
                assert entered.wait(1)
                assert res.read1(1)==b" "
            assert done.wait(8), "disconnect did not cancel acceptance"
        assert calls==["/register"]
        assert cancel.event.is_set()
        assert (folder/"acceptance-cancelled").is_file()
        from unittest.mock import patch
        with patch.object(d,"_local_call",return_value="stopped") as rpc:
            try:d.guarded_local_call(None,"getnewaddress")
            except ac.AcceptanceError:pass
            else:raise AssertionError("cancelled RPC admitted")
            rpc.assert_not_called()
            assert d.guarded_local_call(None,"stop")=="stopped"
    assert server.socket.fileno()<0
"""
        result=subprocess.run([sys.executable,"-I","-B","-c",code,str(pkg)],capture_output=True,text=True,timeout=40)
        self.assertEqual(result.returncode,0,result.stdout+"\n"+result.stderr)


if __name__=="__main__":
    unittest.main()

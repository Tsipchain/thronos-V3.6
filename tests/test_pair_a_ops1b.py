"""Synthetic checks only; never connects to Core, a VM, or a live witness."""
import hashlib
import importlib.util
import json
from datetime import timedelta
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pair_a_ops import orchestration as o, tip
from thronos_regtest_settlement.security import b64u, iso, public_key_bytes, sign_object, utc_now

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools/pair_a_ops1b"


def record(key, domain, body):
    digest, sig = sign_object(key, domain, body)
    return dict(body=body, hash=digest, signature=sig)


@pytest.fixture
def anchors(tmp_path, monkeypatch):
    attestor, operator = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    apub = public_key_bytes(attestor.public_key())
    opub = b64u(public_key_bytes(operator.public_key()))
    op = dict(key_id="test-operator", public_key=opub)
    monkeypatch.setattr(tip, "make_registry", lambda cfg: {"test": 1})
    monkeypatch.setattr(tip, "registry_sha256", lambda registry: "sha256:" + "1"*64)
    monkeypatch.setattr(tip, "key_for_role", lambda *args: op)
    def anchor(version, height, block, previous):
        return record(attestor, tip.ANCHOR_DOMAIN, dict(profile="thronos-pair-a-chain-anchor-v1",
            network="regtest", authority_id="domain", version=version, previous_hash=previous,
            height=height, block_hash=block))
    first = anchor(1, 100, "a"*64, None)
    second = anchor(2, 101, "b"*64, first["hash"])
    path = tmp_path / "anchor.json"
    path.write_text(json.dumps(first))
    now = utc_now()
    approval = record(operator, tip.APPROVAL_DOMAIN, dict(profile="thronos-pair-a-tip-approval-v1",
        network="regtest", authority_id="domain", registry_sha256="sha256:"+"1"*64,
        operator_key_id=op["key_id"], previous_anchor_hash=first["hash"], next_anchor_hash=second["hash"],
        approved_at=iso(now-timedelta(seconds=5)), expires_at=iso(now+timedelta(seconds=120))))
    cfg = dict(authority_id="domain", chain_tip=dict(height=100, hash="a"*64),
        bitcoin_rpc_url="http://127.0.0.1:1234", bitcoin_cookie_file="unused",
        tip_control=dict(attestor_public_key_b64=b64u(apub), attestor_sha256=hashlib.sha256(apub).hexdigest(),
                         anchor_file=str(path), pinned_anchor_hash=first["hash"]))
    return cfg, first, second, approval, anchor


def test_advance_requires_independent_anchor_and_current_chain(anchors, monkeypatch):
    cfg, first, second, approval, _ = anchors
    class Rpc:
        def __init__(self, *a, **k): pass
        def call(self, method, *args):
            if method == "getblockchaininfo":
                return dict(chain="regtest", initialblockdownload=False, blocks=101, headers=101, bestblockhash="b"*64)
            return {100:"a"*64, 101:"b"*64}[args[0]]
    monkeypatch.setattr(tip, "CoreRpc", Rpc)
    assert tip.verify_advance(cfg, second, approval, second)["height"] == 101
    with pytest.raises(Exception): tip.verify_advance(cfg, second, approval, first)
    with pytest.raises(Exception): tip.verify_advance(cfg, second, dict(approval, signature="bad"), second)


def test_reorg_and_wrong_domain_rejected(anchors, monkeypatch):
    cfg, first, second, approval, anchor = anchors
    class Rpc:
        def __init__(self, *a, **k): pass
        def call(self, method, *args):
            if method == "getblockchaininfo":
                return dict(chain="regtest", initialblockdownload=False, blocks=101, headers=101, bestblockhash="b"*64)
            return "c"*64 if args[0] == 100 else "b"*64
    monkeypatch.setattr(tip, "CoreRpc", Rpc)
    with pytest.raises(Exception): tip.verify_advance(cfg, second, approval, second)
    with pytest.raises(Exception): tip.verify_advance(dict(cfg, authority_id="other"), second, approval, second)
    bad = anchor(3, 102, "c"*64, first["hash"])
    with pytest.raises(Exception): tip.verify_advance(cfg, bad, approval, bad)


def test_expired_approval_and_anchor_substitution(anchors):
    cfg, first, second, approval, _ = anchors
    with pytest.raises(Exception):
        tip.verify_approval(cfg, approval, first["hash"], "sha256:"+"0"*64)
    cfg["tip_control"]["pinned_anchor_hash"] = "sha256:"+"0"*64
    with pytest.raises(Exception): tip.current_anchor(cfg)


def test_rpc_policy_is_strict_and_never_uses_admin_cookie(tmp_path):
    conf, cookie = tmp_path/"bitcoin.conf", tmp_path/"credential"
    conf.write_text("rpcwhitelistdefault=1\nrpcwhitelist=reader:getblockchaininfo,getblockhash\n")
    cookie.write_text("reader:secret")
    item = dict(config_file=str(conf), data_dir=str(tmp_path), _cookie_file=str(cookie),
                config_sha256=hashlib.sha256(conf.read_bytes()).hexdigest())
    o.verify_rpc_policy(item, [])
    cookie.write_text("__cookie__:secret")
    with pytest.raises(Exception): o.verify_rpc_policy(item, [])
    cookie.write_text("reader:secret")
    with pytest.raises(Exception): o.verify_rpc_policy(item, ["-rpcwhitelist=reader:sendrawtransaction"])
    conf.write_text("rpcwhitelistdefault=1\nrpcwhitelist=reader:getblockchaininfo,sendrawtransaction\n")
    item["config_sha256"] = hashlib.sha256(conf.read_bytes()).hexdigest()
    with pytest.raises(Exception): o.verify_rpc_policy(item, [])


def test_boot_order_and_no_execution(monkeypatch):
    calls = []
    roles = {k:dict(name=k) for k in ("debian_core", "debian_peer")}
    roles["authorization_reader_1"] = dict(name="reader", kind="systemd")
    monkeypatch.setattr(o, "enrollment", lambda cfg: dict(roles=roles))
    monkeypatch.setattr(o, "current_anchor", lambda cfg: calls.append("anchor"))
    monkeypatch.setattr(o, "start_systemd", lambda x: calls.append(x["name"]))
    monkeypatch.setattr(o, "check_chain", lambda cfg: calls.append("chain") or True)
    monkeypatch.setattr(o, "wait_until", lambda f: f())
    o.boot_linux({"bitcoin_cookie_file": "unused"})
    assert calls == ["anchor", "debian_core", "chain", "debian_peer", "reader"]


def test_bounded_wait_and_failed_dependency():
    now = [0]
    with pytest.raises(Exception):
        o.wait_until(lambda: False, seconds=4, interval=2, clock=lambda:now[0],
                     sleep=lambda x:now.__setitem__(0, now[0]+x))
    assert now[0] == 4


def test_enrollment_signature_and_expiry(tmp_path, monkeypatch):
    key = Ed25519PrivateKey.generate()
    op = dict(key_id="operator", public_key=b64u(public_key_bytes(key.public_key())))
    monkeypatch.setattr(o, "make_registry", lambda cfg: {})
    monkeypatch.setattr(o, "key_for_role", lambda *a: op)
    monkeypatch.setattr(o, "registry_sha256", lambda *a: "sha256:"+"1"*64)
    core = dict(kind="systemd", name="core.service", user="bitcoin", fragment_sha256="1"*64,
                exec_sha256="2"*64, binary_sha256="3"*64, data_dir="/data", config_sha256="4"*64, config_file="/conf")
    peer = dict(kind="systemd", name="peer.service", user="monitor", fragment_sha256="1"*64, exec_sha256="2"*64)
    win = dict(kind="service", name="Core", user="service", definition_sha256="1"*64, binary_sha256="3"*64,
               data_dir="C:/data", config_sha256="4"*64, config_file="C:/conf", acl_sha256="5"*64)
    witness = dict(kind="task", name="Witness", user="service", definition_sha256="2"*64, acl_sha256="6"*64)
    body = dict(profile="thronos-pair-a-ops-enrollment-v1", network="regtest", authority_id="domain",
                registry_sha256="sha256:"+"1"*64, operator_key_id="operator", revision=1,
                expires_at=iso(utc_now()+timedelta(hours=1)), roles=dict(debian_core=core, debian_peer=peer,
                windows_core=win, windows_witness=witness), vm_id="12345678-1234-1234-1234-123456789abc")
    signed = record(key, o.ENROLL_DOMAIN, body)
    path = tmp_path/"enrollment.json"
    path.write_text(json.dumps(signed))
    cfg = dict(authority_id="domain", ops1b=dict(enrollment_file=str(path), enrollment_hash=signed["hash"]))
    assert o.enrollment(cfg)["revision"] == 1
    signed["body"]["revision"] = 2
    path.write_text(json.dumps(signed))
    with pytest.raises(Exception): o.enrollment(cfg)
    body["expires_at"] = iso(utc_now()-timedelta(seconds=1))
    signed = record(key, o.ENROLL_DOMAIN, body)
    path.write_text(json.dumps(signed))
    cfg["ops1b"]["enrollment_hash"] = signed["hash"]
    with pytest.raises(Exception): o.enrollment(cfg)


def test_scenario_inventory_preserves_accepted_checks():
    spec = importlib.util.spec_from_file_location("ops_resilience", TOOLS/"harness/resilience.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(TOOLS/"harness"))
    try: spec.loader.exec_module(mod)
    finally: sys.path.pop(0)
    inv = json.loads((TOOLS/"scenarios.json").read_text())
    assert inv == dict(CLIENT_TESTS=mod.CLIENT_TESTS, HOST_TESTS=mod.HOST_TESTS)
    assert len(set(mod.CLIENT_TESTS+mod.HOST_TESTS)) == 22
    assert "actual_grant_expiry" in mod.CLIENT_TESTS
    assert "broadcast_hard_exit_after_send" in mod.HOST_TESTS


def test_reproducible_packages_and_tamper_detection(tmp_path):
    script = ROOT/"scripts/build_pair_a_ops1b.py"
    for dest in ("a", "b"):
        subprocess.run([sys.executable, str(script), "--out", str(tmp_path/dest)], check=True)
    for p in (tmp_path/"a").iterdir():
        assert p.read_bytes() == (tmp_path/"b"/p.name).read_bytes()
    target = tmp_path/"unpacked"
    with zipfile.ZipFile(next((tmp_path/"a").glob("*.zip"))) as z:
        z.extractall(target)
    cmd = [sys.executable, "-I", "-B", str(target/"run_ops1b.py"), "--help"]
    assert subprocess.run(cmd, capture_output=True).returncode == 0
    (target/"pair_a_ops/tip.py").write_text("tampered")
    assert subprocess.run(cmd, capture_output=True).returncode != 0


def test_manual_gate_cannot_use_stdin_or_approve_wrong_token(monkeypatch):
    import builtins
    import io
    spec = importlib.util.spec_from_file_location("ops_control", TOOLS/"harness/acceptance_control.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with pytest.raises(RuntimeError): mod.confirm("walletpassphrase", [])
    opened = []
    def no_terminal(path, *args, **kwargs):
        opened.append(path)
        raise OSError("no terminal")
    monkeypatch.setattr(builtins, "open", no_terminal)
    with pytest.raises(RuntimeError): mod.confirm("sendrawtransaction", ["test"])
    assert opened and opened[0] in ("/dev/tty", "CONIN$")
    monkeypatch.setattr(builtins, "open", lambda *a, **k: io.StringIO("YES\n"))
    with pytest.raises(RuntimeError): mod.confirm("walletprocesspsbt", ["test"])


def test_packaged_harness_imports_without_network(tmp_path):
    subprocess.run([sys.executable, str(ROOT/"scripts/build_pair_a_ops1b.py"), "--out", str(tmp_path)], check=True)
    target = tmp_path/"unpacked"
    with zipfile.ZipFile(next(tmp_path.glob("*.zip"))) as z:
        z.extractall(target)
    code = "import sys; sys.path.insert(0,sys.argv[1]); import run_ops1b; run_ops1b.verify_package(); import distributed"
    subprocess.run([sys.executable, "-I", "-B", "-c", code, str(target)], check=True, capture_output=True)


def test_reboot_evidence_rejects_rollback_and_unexpected_work():
    from pair_a_ops.health import verify_reboot
    before = dict(ok=True, role="signer", network="regtest", epoch=1, sequence=7,
                  checkpoint_hash="sha256:"+"a"*64, anchor_hash="sha256:"+"b"*64,
                  height=137, pending=0)
    assert verify_reboot(before, dict(before))["state"] == "unchanged"
    for field, value in (("sequence", 6), ("checkpoint_hash", "sha256:"+"c"*64),
                         ("anchor_hash", "sha256:"+"d"*64), ("pending", 1), ("height", 138)):
        with pytest.raises(Exception): verify_reboot(before, dict(before, **{field:value}))


def test_core_arguments_reject_ambiguous_network_and_data():
    o.validate_core_args(["bitcoind", "-regtest", "-datadir=/approved"], "/approved")
    for args in (["-regtest", "-noregtest"], ["-regtest=0"], ["-chain=main"],
                 ["-chain=regtest", "-regtest=0"], ["-regtest", "-testnet4"],
                 ["-regtest", "-datadir=/other"]):
        with pytest.raises(Exception):
            o.validate_core_args(["bitcoind", "-datadir=/approved", *args], "/approved")

"""Regression for strict X.509 verification of actual disposable Pair A certificates."""
import base64
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
import ssl
import sys
import time

import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tools/pair_a_ops1b/harness"


def check_pair_a_disposable_fixture_strict_mtls(tmp_path, case):
    # Load actual harness in checkout; the packaged layout has it at ROOT.
    sys.path[:0] = [str(HARNESS if HARNESS.is_dir() else ROOT), str(ROOT), str(ROOT / "tests")]
    try:
        import pair_a_probe as probe
        import distributed as dist
    finally:
        del sys.path[:3]
    from thronos_regtest_settlement.witness import build_witness_server
    from services.m1_verified_coordinator import M1V3WitnessClient
    from services.m1_s1_witness import M1WitnessError

    f = probe.f
    previous_now = f.NOW
    try:
        f.NOW = int(time.time())
        data = f.rig(tmp_path)
    finally:
        f.NOW = previous_now
    policy_doc = f._canonical(asdict(data["policy"]))
    pin = probe.sha(b"thronos/m1/settlement-policy/v1\n" + policy_doc)
    policy = tmp_path / "policy.json"
    policy.write_bytes(policy_doc)
    policy.chmod(0o600)
    provider = f.load_local_pinned_settlement_policy(policy, independently_pinned_fingerprint=pin)
    root_pub = data["root_key"].public_key().public_bytes_raw()

    # Real R3 fixture, not the independent signer's separate certificate generator.
    tls = probe.provision_tls(tmp_path, "127.0.0.1")
    with ExitStack() as stack:
        server = build_witness_server(
            str(tmp_path / "witness.sqlite3"), "127.0.0.1", 0,
            *tls["server"][:2], tls["ca_file"],
            expected_m1_client_sha256=tls["m1"][2],
            expected_m2_client_sha256=tls["m2"][2],
            m1_root_public_key_b64=base64.b64encode(root_pub).decode("ascii"),
            m1_root_fingerprint=probe.sha(root_pub),
            m1_policy_path=str(policy), m1_policy_fingerprint=pin,
        )
        try:
            # Exercise strict defaults on Python 3.12 too; never weaken verification.
            server.socket.context.verify_flags |= ssl.VERIFY_X509_STRICT
        except BaseException:
            server.server_close()
            raise
        probe.start(stack, server)
        def writer(role):
            client = M1V3WitnessClient(
                **dist.tls_args(tls, role, server.server_port, local=True),
                policy_identity=provider.policy_identity(),
            )
            client.context.verify_flags |= ssl.VERIFY_X509_STRICT
            return client

        assert writer("m1").read_all_checkpoints() == {}
        with case.assertRaises(M1WitnessError):
            writer("m2").read_all_checkpoints()
        assert writer("m1").read_all_checkpoints() == {}


class PairAFixtureStrictTLS(unittest.TestCase):
    def test_pair_a_disposable_fixture_strict_mtls(self):
        with tempfile.TemporaryDirectory(prefix="pair-a-r4-tls-") as work:
            check_pair_a_disposable_fixture_strict_mtls(Path(work), self)


if __name__ == "__main__":
    unittest.main()

import importlib.util
from pathlib import Path
import sqlite3
import ssl
import unittest
from unittest.mock import Mock

from services.m1_s1_witness import M1WitnessError
from services.m1_verified_coordinator import M1RecoveryError, M1V3WitnessClient, VerifiedSettlementCoordinator, recovery_diagnostic


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("r3_control", ROOT / "tools/pair_a_ops1b/harness/acceptance_control.py")
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)


class RecoveryDiagnosticsTests(unittest.TestCase):
    def test_only_reset_read_is_reconnected(self):
        client = M1V3WitnessClient.__new__(M1V3WitnessClient)
        try:
            try:
                raise ConnectionResetError("PRIVATE")
            except ConnectionResetError as cause:
                raise M1WitnessError("m1_witness_unavailable") from cause
        except M1WitnessError as error:
            client._request = Mock(side_effect=[error, {"ok": True, "checkpoints": {}}])
        self.assertEqual(client.read_all_checkpoints(), {})
        self.assertEqual(client._request.call_count, 2)
        try:
            try:
                raise ssl.SSLCertVerificationError("PRIVATE")
            except ssl.SSLError as cause:
                raise M1WitnessError("m1_witness_unavailable") from cause
        except M1WitnessError as error:
            client._request = Mock(side_effect=error)
        with self.assertRaises(M1WitnessError):
            client.read_all_checkpoints()
        self.assertEqual(client._request.call_count, 1)

    def test_transport_failure_is_closed_and_redacted(self):
        coordinator = VerifiedSettlementCoordinator.__new__(VerifiedSettlementCoordinator)
        coordinator.store = Mock()
        coordinator.store.m1_v3_snapshot.return_value = ({}, None)
        coordinator.witness = Mock()
        try:
            try:
                raise TimeoutError("PRIVATE_PATH_OR_CREDENTIAL")
            except TimeoutError as cause:
                raise M1WitnessError("m1_witness_unavailable") from cause
        except M1WitnessError as error:
            coordinator.witness.read_all_checkpoints.side_effect = error
        with self.assertRaises(M1RecoveryError) as caught:
            coordinator._synchronize_witness()
        result = control.diagnostic("ticket-proposal", caught.exception)
        self.assertEqual(result["code"], "M1_V3_RECOVERY_REQUIRED")
        self.assertEqual(result["recovery"], {"phase": "remote_read",
            "reason": "m1_witness_unavailable", "transport": "timeout"})
        self.assertNotIn("PRIVATE", str(result))
        coordinator.witness.submit_commit_request.assert_not_called()
        coordinator.store.m1_v3_acknowledge.assert_not_called()

    def test_untrusted_diagnostic_and_sqlite_message_are_never_printed(self):
        detail = recovery_diagnostic("PRIVATE", sqlite3.OperationalError("PRIVATE"))
        self.assertEqual(detail["phase"], "unknown")
        self.assertNotIn("PRIVATE", str(detail))
        error = M1RecoveryError("snapshot", ValueError("PRIVATE"))
        error.diagnostic = {"phase": "PRIVATE", "reason": "PRIVATE", "transport": "PRIVATE"}
        self.assertNotIn("recovery", control.diagnostic("ticket-proposal", error))


if __name__ == "__main__":
    unittest.main()

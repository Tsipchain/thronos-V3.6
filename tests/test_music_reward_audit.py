import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server


class MusicRewardAuditTests(unittest.TestCase):
    """Read-only checks for existing financial boundaries; no balances are mutated."""

    @staticmethod
    def _server_source():
        return Path(server.__file__).read_text(encoding="utf-8")

    def test_existing_mining_split_is_ten_percent_with_six_decimal_rounding(self):
        source = self._server_source()
        self.assertIn('ai_share = round(total_reward*0.10, 6)', source)
        self.assertIn('"reward_to_ai": ai_share', source)

        # Keep the stated economics and rounding explicit at the test boundary.
        expected = {
            1.0: 0.1,
            12.345678: 1.234568,
            0.000001: 0.0,
        }
        for total_reward, expected_ai_share in expected.items():
            self.assertEqual(round(total_reward * 0.10, 6), expected_ai_share)

    def test_master_replica_guards_are_present_for_writes(self):
        source = self._server_source()
        self.assertIn('if READ_ONLY or NODE_ROLE != "master":', source)
        self.assertIn('if READ_ONLY or NODE_ROLE == "replica":', source)
        self.assertIn('"error": "read_only_node"', source)

    def test_music_tip_contract_records_supported_asset_and_history_link(self):
        source = self._server_source()
        self.assertIn('if token_symbol == "THR":', source)
        self.assertIn('elif token_symbol == "WBTC":', source)
        self.assertIn('Unknown token:', source)
        self.assertIn('persist_normalized_tx(tx)', source)
        self.assertIn('emit_crosschain_event("MUSIC_TIP", {', source)
        self.assertIn('"tx_id": tx_id,', source)

    def test_history_keeps_iot_and_music_categories_distinct(self):
        self.assertEqual(server._categorize_transaction({"type": "mining_reward"}), "mining")
        self.assertEqual(server._categorize_transaction({"type": "music_tip"}), "music_tip")
        self.assertEqual(server._categorize_transaction({"type": "iot_telemetry"}), "iot")
        self.assertEqual(server._categorize_transaction({"type": "music_gps_telemetry"}), "iot")

    def test_audit_records_unclosed_replay_and_listener_reward_paths(self):
        audit_path = "docs/DECENT_MUSIC_AUDIT_2026-11-29.md"
        with open(audit_path, encoding="utf-8") as audit_file:
            audit = audit_file.read()
        self.assertIn("no request-level replay/idempotency key guard", audit)
        self.assertIn("must not be credited merely because a track was played", audit)
        self.assertIn("reward_paid/reward_txid", audit)


if __name__ == "__main__":
    unittest.main()

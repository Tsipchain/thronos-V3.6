"""Offline regression for binding a reserve scan to the selected input."""
import copy
import unittest

from services.m1_s1_evidence import BitcoinCoreRegtestSnapshotSource, EvidencePublisherError

TX = "a" * 64
TIP = "b" * 64
SCRIPT = "0014" + "12" * 20


class Rpc:
    def __init__(self):
        self.utxo = {"bestblock": TIP, "scriptPubKey": {"hex": SCRIPT},
                     "value": "0.01000000", "confirmations": 6}
        self.row = {"txid": TX, "vout": 0, "height": 132,
                    "scriptPubKey": SCRIPT, "amount": "0.01000000"}
        self.rows = [self.row]

    def call(self, method, params):
        if method == "getblockchaininfo":
            return {"chain": "regtest", "initialblockdownload": False}
        if method == "getblockcount":
            return 137
        if method == "getblockhash":
            return TIP if params[0] == 137 else "c" * 64
        if method == "gettxout":
            return copy.deepcopy(self.utxo)
        if method == "scantxoutset":
            return {"success": True, "height": 137, "bestblock": TIP,
                    "total_amount": "0.01000000", "unspents": copy.deepcopy(self.rows)}
        raise AssertionError(method)


class Domain:
    def __init__(self, domain):
        self.domain = domain

    def read(self, *, tip_height, tip_hash):
        return {"domain_id": self.domain, "observed_tip_hash": tip_hash,
                "reserved_sats": 0, "payable_sats": 100, "version": 1}


def snapshot(rpc):
    return BitcoinCoreRegtestSnapshotSource(
        rpc, service_id="earn-btc", reserve_domain="earn-reserve",
        accounting_domain="earn-accounting", reserve_descriptor="addr(bcrt1example)",
        input_txid=TX, input_vout=0, reserve_state_source=Domain("earn-reserve"),
        accounting_source=Domain("earn-accounting"),
    ).snapshot()


class ReserveScanBindingTests(unittest.TestCase):
    def test_valid(self):
        result = snapshot(Rpc())
        self.assertEqual(result["reserve"]["confirmed_sats"], 1_000_000)
        self.assertEqual(result["outpoint"]["txid"], TX)

    def test_invalid_scans(self):
        cases = [
            ("duplicate", "reserve_scan_duplicate_outpoint"),
            ("foreign", "reserve_scan_input_not_in_domain"),
            ("amount", "reserve_scan_input_mismatch"),
            ("height", "reserve_scan_input_mismatch"),
            ("script", "reserve_scan_input_mismatch"),
            ("vout", "reserve_scan_outpoint_invalid"),
            ("hash", "reserve_scan_outpoint_invalid"),
            ("tip", "reserve_outpoint_tip_mismatch"),
            ("missing-script", "reserve_outpoint_script_invalid"),
        ]
        for mutation, code in cases:
            with self.subTest(mutation=mutation):
                rpc = Rpc()
                if mutation == "duplicate":
                    rpc.rows.append(dict(rpc.row))
                elif mutation == "foreign":
                    rpc.row["txid"] = "d" * 64
                elif mutation == "amount":
                    rpc.row["amount"] = "0.00900000"
                elif mutation == "height":
                    rpc.row["height"] = 131
                elif mutation == "script":
                    rpc.row["scriptPubKey"] = "0014" + "34" * 20
                elif mutation == "vout":
                    rpc.row["vout"] = True
                elif mutation == "hash":
                    rpc.row["txid"] = "bad"
                elif mutation == "tip":
                    rpc.utxo["bestblock"] = "d" * 64
                elif mutation == "missing-script":
                    rpc.utxo.pop("scriptPubKey")
                with self.assertRaisesRegex(EvidencePublisherError, code):
                    snapshot(rpc)


    def test_scan_total_must_match_unique_outputs(self):
        class WrongTotalRpc(Rpc):
            def call(self, method, params):
                result = super().call(method, params)
                if method == "scantxoutset":
                    result["total_amount"] = "0.02000000"
                return result

        with self.assertRaisesRegex(EvidencePublisherError, "reserve_scan_total_mismatch"):
            snapshot(WrongTotalRpc())

    def test_reject_subsatoshi_scan_amount(self):
        rpc = Rpc()
        rpc.row["amount"] = "0.010000001"
        with self.assertRaisesRegex(EvidencePublisherError, "reserve_scan_amount_invalid"):
            snapshot(rpc)


if __name__ == "__main__":
    unittest.main()

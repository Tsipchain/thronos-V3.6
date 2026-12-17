"""Integration rehearsal using synthetic Core responses, real publishers and mTLS."""
import tempfile
from pathlib import Path
import unittest

import live_m2_regtest as live
import test_m2_b32b_independent_signer as f
from thronos_regtest_settlement.bitcoin import unsigned_tx_from_psbt


class FakeCore:
    def __init__(self,psbt):
        self.psbt=psbt
    def call(self,method,*params):
        if method=="getblockchaininfo": return {"chain":"regtest","initialblockdownload":False,"blocks":137,"bestblockhash":f.TIP}
        if method=="getblockcount": return 137
        if method=="getblockhash": return {137:f.TIP,136:f.ANCHOR,132:f.BLOCK}[params[0]]
        if method=="gettxout": return {"value":"0.01000000","confirmations":6,"bestblock":f.TIP,"scriptPubKey":{"hex":"0014"+"3"*40}}
        if method=="scantxoutset": return {"success":True,"height":137,"bestblock":f.TIP,"total_amount":"0.01",
                  "unspents":[{"txid":f.TXID,"vout":0,"height":132,"scriptPubKey":"0014"+"3"*40,"amount":"0.01"}]}
        if method=="decodepsbt":
            raw,tx=unsigned_tx_from_psbt(self.psbt)
            return {"tx":{"txid":f.txid_from_raw(raw),"vin":tx["inputs"],
                    "vout":[{"value":str(o["amount_sat"]/100_000_000),"scriptPubKey":{"hex":o["script_hex"]}} for o in tx["outputs"]]}}
        raise AssertionError(method)


class SourceConnectionTest(unittest.TestCase):
    def test_publisher_to_independent_admission(self):
        _,_,_,intent,psbt=f.make_signer_case()
        chain={**{k:intent[k] for k in ("tip_height","tip_hash","destination_script_hex","change_script_hex",
                              "destination_address","change_address")},
               "txid":f.TXID,"vout":0,"descriptor":"addr(bcrt1example)",
               "anchor_height":136,"anchor_hash":f.ANCHOR,"psbt":psbt}
        with tempfile.TemporaryDirectory() as work:
            result=live.exercise(Path(work),FakeCore(psbt),chain)
            self.assertFalse(result["execution_enabled"])


if __name__=="__main__":
    unittest.main(verbosity=2)

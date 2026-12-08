#!/usr/bin/env bash
set -euo pipefail
umask 077
CLI="${1:?usage: preflight-fresh-genesis-v0550.sh THRONOS_CLI CONFIG.json OUTPUT.json}"
CONFIG="${2:?usage: preflight-fresh-genesis-v0550.sh THRONOS_CLI CONFIG.json OUTPUT.json}"
OUTPUT="${3:?usage: preflight-fresh-genesis-v0550.sh THRONOS_CLI CONFIG.json OUTPUT.json}"
for name in EARN_BTC_EXTERNAL_CASHOUT_ENABLED EARN_BTC_AUTOMATIC_PAYOUT_ENABLED BTC_DEPOSIT_DELIVERY_ENABLED CREDIT_ENABLED; do
  export "${name}=0"
done
"${CLI}" recovery-inspect --config "${CONFIG}" > "${OUTPUT}"
python3 - "${OUTPUT}" <<'PY'
import json, pathlib, sys
row=json.loads(pathlib.Path(sys.argv[1]).read_text())
expected=(row.get("state")=="verified_never_initialized"
          and row.get("candidate_for_fresh_genesis") is True
          and row.get("open_reservations")==0
          and row.get("witness_state")=="uninitialized")
if not expected:
    raise SystemExit("fresh-genesis preflight failed closed: preserve state and stop")
print(json.dumps({k:row[k] for k in ("state","candidate_for_fresh_genesis","open_reservations","witness_state")}, indent=2))
PY
echo "Preflight saved to ${OUTPUT}. Transfer this public inspection record to Windows for the dual-signature approval."

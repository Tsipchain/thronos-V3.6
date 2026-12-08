#!/usr/bin/env bash
set -euo pipefail
umask 077
CLI="${1:?usage: initialize-fresh-genesis-v0550.sh THRONOS_CLI CONFIG.json AUTHORIZATION.json}"
CONFIG="${2:?usage: initialize-fresh-genesis-v0550.sh THRONOS_CLI CONFIG.json AUTHORIZATION.json}"
AUTHORIZATION="${3:?usage: initialize-fresh-genesis-v0550.sh THRONOS_CLI CONFIG.json AUTHORIZATION.json}"
for name in EARN_BTC_EXTERNAL_CASHOUT_ENABLED EARN_BTC_AUTOMATIC_PAYOUT_ENABLED BTC_DEPOSIT_DELIVERY_ENABLED CREDIT_ENABLED; do
  export "${name}=0"
done
test -r "${CONFIG}" && test -r "${AUTHORIZATION}"
"${CLI}" fresh-bootstrap-journal --config "${CONFIG}" --authorization "${AUTHORIZATION}"
echo 'Fresh v0550 journal is synchronized with the approved witness checkpoint.'
echo 'No transaction was signed or broadcast; wallets, PSBTs, reserves, and diagnostic journals were not changed.'

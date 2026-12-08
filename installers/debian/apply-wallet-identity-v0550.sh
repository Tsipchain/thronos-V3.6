#!/usr/bin/env bash
set -euo pipefail

BUNDLE_ROOT="$(cd "${1:?usage: apply-wallet-identity-v0550.sh BUNDLE_ROOT [INSTALL_ROOT]}" && pwd)"
INSTALL_ROOT="${2:-${HOME}/.local/lib/thronos-regtest-settlement}"
STAGE="${INSTALL_ROOT}/package-v0.5.5.0"
MODULE_DIR="${STAGE}/thronos_regtest_settlement"
TARGET="${MODULE_DIR}/workflow.py"
VENV_PYTHON="${INSTALL_ROOT}/.venv/bin/python"
BACKUP_DIR="${INSTALL_ROOT}/updates/wallet-identity-v0550"
BACKUP="${BACKUP_DIR}/workflow.py.before"

if [[ "${EUID}" -eq 0 ]]; then echo "Run as the isolated signer operator, not root." >&2; exit 2; fi
[[ -d "${STAGE}" && -d "${MODULE_DIR}" && -f "${TARGET}" && ! -L "${TARGET}" ]] || {
  echo "Staged v0.5.5.0 runtime was not found or workflow.py is not a regular file." >&2; exit 2;
}
[[ -x "${VENV_PYTHON}" ]] || { echo "The existing v0.5.5.0 virtual environment is missing." >&2; exit 2; }
[[ ! -e "${BACKUP}" ]] || { echo "A prior backup exists; inspect it before applying this update again." >&2; exit 2; }

(cd "${BUNDLE_ROOT}" && sha256sum --strict -c SHA256SUMS)
python_file="${BUNDLE_ROOT}/thronos_regtest_settlement/workflow.py"
[[ -f "${python_file}" ]] || { echo "Updated workflow module is missing from the package." >&2; exit 2; }
"${VENV_PYTHON}" -c 'from pathlib import Path; import sys; compile(Path(sys.argv[1]).read_text(encoding="utf-8"), sys.argv[1], "exec")' "${python_file}"

install -d -m 700 "${BACKUP_DIR}"
cp -p "${TARGET}" "${BACKUP}"
temporary="$(mktemp "${TARGET}.new.XXXXXX")"
trap 'rm -f "${temporary}"' EXIT
install -m "$(stat -c '%a' "${TARGET}")" "${python_file}" "${temporary}"
mv -f "${temporary}" "${TARGET}"

if ! PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="${STAGE}" "${VENV_PYTHON}" - <<'PY'
from thronos_regtest_settlement.workflow import validate_signer_wallet_identity as validate
from thronos_regtest_settlement.security import ContractError

assert validate({"authority_id": "thronos-earn-regtest-v0550-fresh",
                 "bitcoin_wallet": "thronos-regtest-singer"}) == "thronos-regtest-singer"
assert validate({"authority_id": "thronos-earn-regtest-v0548",
                 "bitcoin_wallet": "thronos-regtest-signer"}) == "thronos-regtest-signer"
try:
    validate({"authority_id": "thronos-earn-regtest-v0550-fresh",
              "bitcoin_wallet": "untrusted-wallet"})
except ContractError as exc:
    assert exc.code == "SIGNER_WALLET_FORBIDDEN"
else:
    raise AssertionError("wallet substitution accepted")
PY
then
  cp -p "${BACKUP}" "${temporary}"
  mv -f "${temporary}" "${TARGET}"
  echo "Updated module failed its import/pin check; original workflow.py restored." >&2
  exit 1
fi

echo "Wallet identity update applied to ${TARGET}."
echo "Backup: ${BACKUP}"
echo "No config, genesis, journal, witness, wallet, PSBT, key or reserve was changed."

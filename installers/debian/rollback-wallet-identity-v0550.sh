#!/usr/bin/env bash
set -euo pipefail

INSTALL_ROOT="${1:-${HOME}/.local/lib/thronos-regtest-settlement}"
TARGET="${INSTALL_ROOT}/package-v0.5.5.0/thronos_regtest_settlement/workflow.py"
BACKUP="${INSTALL_ROOT}/updates/wallet-identity-v0550/workflow.py.before"
VENV_PYTHON="${INSTALL_ROOT}/.venv/bin/python"

if [[ "${EUID}" -eq 0 ]]; then echo "Run as the isolated signer operator, not root." >&2; exit 2; fi
[[ -f "${TARGET}" && ! -L "${TARGET}" && -f "${BACKUP}" && -x "${VENV_PYTHON}" ]] || {
  echo "Expected updated file, backup or v0.5.5.0 interpreter is missing." >&2; exit 2;
}
temporary="$(mktemp "${TARGET}.rollback.XXXXXX")"
trap 'rm -f "${temporary}"' EXIT
cp -p "${BACKUP}" "${temporary}"
"${VENV_PYTHON}" -c 'from pathlib import Path; import sys; compile(Path(sys.argv[1]).read_text(encoding="utf-8"), sys.argv[1], "exec")' "${temporary}"
mv -f "${temporary}" "${TARGET}"
echo "Original workflow.py restored from ${BACKUP}."
echo "No config, genesis, journal, witness, wallet, PSBT, key or reserve was changed."

#!/usr/bin/env bash
set -euo pipefail

INSTALL_ROOT="${1:?usage: activate-v0549.sh INSTALL_ROOT CONFIG_FILE ROTATION_CERT MIGRATION_ATTESTATION [BIN_ROOT]}"
CONFIG_FILE="${2:?missing v0.5.4.9 signer config}"
ROTATION_CERT="${3:?missing rotation certificate}"
MIGRATION_ATTESTATION="${4:?missing signed migration attestation}"
BIN_ROOT="${5:-${HOME}/.local/bin}"
STAGE="${INSTALL_ROOT}/package-v0.5.4.9"
VENV_PYTHON="${INSTALL_ROOT}/.venv/bin/python"
OLD_REGISTRY="${STAGE}/config/regtest-v0547/trusted-regtest-registry.json"
OLD_PIN="${STAGE}/config/regtest-v0547/trusted-regtest-registry.pin.json"
NEW_REGISTRY="${STAGE}/config/regtest-v0549/trusted-regtest-registry.json"
NEW_PIN="${STAGE}/config/regtest-v0549/trusted-regtest-registry.pin.json"
LAUNCHER="${BIN_ROOT}/thronos-regtest"
BACKUP="${BIN_ROOT}/thronos-regtest.v0548"

if [[ "${EUID}" -eq 0 ]]; then echo "Run as the isolated signer operator, not root." >&2; exit 2; fi
[[ -x "${VENV_PYTHON}" && -d "${STAGE}/thronos_regtest_settlement" && -x "${LAUNCHER}" ]] || { echo "Staged v0.5.4.9 or existing launcher is missing." >&2; exit 2; }
[[ ! -e "${BACKUP}" ]] || { echo "Existing v0.5.4.8 launcher backup exists; inspect before activation." >&2; exit 2; }
PYTHONPATH="${STAGE}" "${VENV_PYTHON}" -m thronos_regtest_settlement.cli verify-rotation-migration \
  --old-registry "${OLD_REGISTRY}" --old-pin "${OLD_PIN}" --new-registry "${NEW_REGISTRY}" --new-pin "${NEW_PIN}" \
  --certificate "${ROTATION_CERT}" --attestation "${MIGRATION_ATTESTATION}" --config "${CONFIG_FILE}"

cp -p "${LAUNCHER}" "${BACKUP}"
temporary="${LAUNCHER}.v0549-new"
cat > "${temporary}" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="${STAGE}"
exec "${VENV_PYTHON}" -m thronos_regtest_settlement.cli "\$@"
EOF
chmod 755 "${temporary}"
mv "${temporary}" "${LAUNCHER}"
echo "v0.5.4.9 activated after the signer-signed migration attestation and independent witness verified."
echo "Previous launcher preserved at ${BACKUP}. No Bitcoin Core wallet, PSBT, database, reserve or financial flag was changed by activation."

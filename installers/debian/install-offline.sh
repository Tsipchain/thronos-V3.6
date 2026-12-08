#!/usr/bin/env bash
set -euo pipefail

BUNDLE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
INSTALL_ROOT="${1:-${HOME}/.local/lib/thronos-regtest-settlement}"
CONFIG_ROOT="${2:-${XDG_CONFIG_HOME:-${HOME}/.config}/thronos-regtest}"

if [[ "${EUID}" -eq 0 ]]; then
  echo "Run as the isolated signer operator, not root." >&2
  exit 2
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required; this installer performs no network downloads." >&2
  exit 2
fi
python3 - <<'PY'
import sys
if sys.version_info < (3, 11): raise SystemExit("Python 3.11 or newer is required")
PY

mkdir -p "${INSTALL_ROOT}" "${CONFIG_ROOT}/registry-v0547" "${HOME}/.local/bin"
chmod 700 "${INSTALL_ROOT}" "${CONFIG_ROOT}" "${CONFIG_ROOT}/registry-v0547"
cp -a "${BUNDLE_ROOT}/thronos_regtest_settlement" "${INSTALL_ROOT}/"
cp -a "${BUNDLE_ROOT}/wheelhouse" "${INSTALL_ROOT}/"
cp "${BUNDLE_ROOT}/requirements-regtest-runtime.txt" "${INSTALL_ROOT}/"
cp "${BUNDLE_ROOT}/config/regtest-v0547/trusted-regtest-registry.json" "${CONFIG_ROOT}/registry-v0547/"
cp "${BUNDLE_ROOT}/config/regtest-v0547/trusted-regtest-registry.pin.json" "${CONFIG_ROOT}/registry-v0547/"
chmod 644 "${CONFIG_ROOT}/registry-v0547/"*.json

python3 -m venv "${INSTALL_ROOT}/.venv"
"${INSTALL_ROOT}/.venv/bin/python" -m pip install --no-index --find-links "${INSTALL_ROOT}/wheelhouse" -r "${INSTALL_ROOT}/requirements-regtest-runtime.txt"

cat > "${HOME}/.local/bin/thronos-regtest" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="${INSTALL_ROOT}"
exec "${INSTALL_ROOT}/.venv/bin/python" -m thronos_regtest_settlement.cli "\$@"
EOF
chmod 755 "${HOME}/.local/bin/thronos-regtest"
"${HOME}/.local/bin/thronos-regtest" registry-verify \
  --registry "${CONFIG_ROOT}/registry-v0547/trusted-regtest-registry.json" \
  --pin "${CONFIG_ROOT}/registry-v0547/trusted-regtest-registry.pin.json"
mkdir -p "${HOME}/.local/state/thronos-regtest/signed"
chmod 700 "${HOME}/.local/state/thronos-regtest" "${HOME}/.local/state/thronos-regtest/signed"
echo "Installed offline. Add ${HOME}/.local/bin to PATH if needed. No keys or Bitcoin Core settings were changed."

#!/usr/bin/env bash
set -euo pipefail

BUNDLE_ROOT="$(cd "${1:?usage: upgrade-in-place-v0549.sh BUNDLE_ROOT [INSTALL_ROOT] [CONFIG_ROOT]}" && pwd)"
INSTALL_ROOT="${2:-${HOME}/.local/lib/thronos-regtest-settlement}"
CONFIG_ROOT="${3:-${XDG_CONFIG_HOME:-${HOME}/.config}/thronos-regtest}"
BIN_ROOT="${4:-${HOME}/.local/bin}"
STAGE="${INSTALL_ROOT}/package-v0.5.4.9"
VENV_PYTHON="${INSTALL_ROOT}/.venv/bin/python"

if [[ "${EUID}" -eq 0 ]]; then echo "Run as the isolated signer operator, not root." >&2; exit 2; fi
if [[ ! -x "${VENV_PYTHON}" || ! -d "${INSTALL_ROOT}/thronos_regtest_settlement" ]]; then
  echo "Existing v0.5.4.8 runtime was not found; this is a side-by-side upgrade, not a clean installer." >&2; exit 2
fi
"${VENV_PYTHON}" -c 'import cryptography; v=tuple(map(int, cryptography.__version__.split(".")[:2])); assert (41,0) <= v < (51,0)'
if [[ -e "${STAGE}" ]]; then echo "Staging path already exists; inspect it before retrying: ${STAGE}" >&2; exit 2; fi

while IFS= read -r line; do
  [[ "${line}" =~ ^([0-9a-f]{64})[[:space:]]+(.+)$ ]] || { echo "Malformed bundle manifest row." >&2; exit 2; }
  expected="${BASH_REMATCH[1]}"; relative="${BASH_REMATCH[2]}"
  [[ "${relative}" != /* && "/${relative}/" != *"/../"* ]] || { echo "Bundle manifest path escapes its root." >&2; exit 2; }
  [[ -f "${BUNDLE_ROOT}/${relative}" ]] || { echo "Bundle file missing: ${relative}" >&2; exit 2; }
  actual="$(sha256sum "${BUNDLE_ROOT}/${relative}" | cut -d ' ' -f1)"
  [[ "${actual}" == "${expected}" ]] || { echo "Bundle digest mismatch: ${relative}" >&2; exit 2; }
done < "${BUNDLE_ROOT}/bundle-manifest.sha256"

install -d -m 700 "${STAGE}"
cp -a "${BUNDLE_ROOT}/thronos_regtest_settlement" "${STAGE}/"
cp -a "${BUNDLE_ROOT}/config" "${STAGE}/"
cp -a "${BUNDLE_ROOT}/docs" "${STAGE}/"
export PYTHONPATH="${STAGE}"
"${VENV_PYTHON}" -m thronos_regtest_settlement.cli registry-verify \
  --registry "${STAGE}/config/regtest-v0549/trusted-regtest-registry.json" \
  --pin "${STAGE}/config/regtest-v0549/trusted-regtest-registry.pin.json"

mkdir -p "${BIN_ROOT}"
cat > "${BIN_ROOT}/thronos-regtest-v0549" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="${STAGE}"
exec "${VENV_PYTHON}" -m thronos_regtest_settlement.cli "\$@"
EOF
chmod 755 "${BIN_ROOT}/thronos-regtest-v0549"
echo "Staged v0.5.4.9 beside the existing runtime at ${STAGE}."
echo "Candidate command: ${BIN_ROOT}/thronos-regtest-v0549"
echo "The active launcher, config, wallet, PSBT, journal, signed artifacts, Bitcoin Core and reserves were not changed."
echo "Activation is separate and requires the signed epoch-2 migration proof."

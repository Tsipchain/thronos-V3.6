#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 4 ]]; then
  echo "Usage: $0 <debian-live-or-netinst.iso> <trusted-sha256-file> <offline-bundle.tar.gz> <output.iso>" >&2
  exit 2
fi
BASE_ISO="$1"; SHA_FILE="$2"; BUNDLE="$3"; OUTPUT="$4"
for path in "$BASE_ISO" "$SHA_FILE" "$BUNDLE"; do
  [[ -f "$path" ]] || { echo "Missing input: $path" >&2; exit 2; }
done
command -v xorriso >/dev/null 2>&1 || { echo 'xorriso is required on the ISO build workstation.' >&2; exit 2; }
[[ ! -e "$OUTPUT" ]] || { echo "Refusing to overwrite: $OUTPUT" >&2; exit 2; }

EXPECTED="$(awk 'NF {print tolower($1); exit}' "$SHA_FILE" | tr -d '*')"
ACTUAL="$(sha256sum "$BASE_ISO" | awk '{print tolower($1)}')"
[[ "$EXPECTED" =~ ^[0-9a-f]{64}$ && "$ACTUAL" == "$EXPECTED" ]] || {
  echo 'Base Debian ISO SHA256 does not match the operator-supplied trusted checksum.' >&2; exit 2;
}

OUTPUT_DIR="$(dirname "$OUTPUT")"
mkdir -p "$OUTPUT_DIR"
TMP_DIR="$(mktemp -d "${OUTPUT}.tmp.XXXXXX")"
TMP="${TMP_DIR}/regtest-installer.iso"
trap 'rm -rf "$TMP_DIR"' EXIT
# Replay the base ISO boot metadata and add the offline package as a data file.
# No autorun, boot-time signer, private key or wallet credential is added.
xorriso -indev "$BASE_ISO" -outdev "$TMP" \
  -mkdir /thronos \
  -map "$BUNDLE" /thronos/thronos-regtest-settlement-offline.tar.gz \
  -boot_image any replay -commit
xorriso -indev "$TMP" -find /thronos -type f -print 2>&1 | grep -q 'thronos-regtest-settlement-offline.tar.gz'
mv "$TMP" "$OUTPUT"
rm -rf "$TMP_DIR"
trap - EXIT
sha256sum "$OUTPUT" > "${OUTPUT}.sha256"
echo "Created bootable offline installer image: $OUTPUT"

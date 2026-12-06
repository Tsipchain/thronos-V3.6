#!/usr/bin/env bash
set -euo pipefail
umask 077

RUNTIME_ROOT=/opt/thronos/fresh
SIGNER_USER=thronossigner
BACKUP_DIR=/var/lib/thronos-regtest-wallet-identity-v0550-p1
BACKUP=$BACKUP_DIR/workflow.py.before
TEST_MODE=0

die() { echo "ERROR: $*" >&2; exit 2; }
[[ $EUID -eq 0 ]] || die "Run this updater with sudo as root."
if [[ $# -eq 3 && $1 == --test-runtime-root ]]; then
  RUNTIME_ROOT=$2
  BUNDLE_ARG=$3
  TEST_MODE=1
  case "$RUNTIME_ROOT" in
    /tmp/thronos-regtest-wallet-identity-ci-*/opt/thronos/fresh) ;;
    *) die "Test runtime must use the dedicated /tmp CI fixture path." ;;
  esac
else
  [[ $# -eq 1 ]] || die "Usage: sudo bash apply-wallet-identity-root-v0550.sh ROOT_OWNED_BUNDLE"
  BUNDLE_ARG=$1
fi

BUNDLE_ROOT=$(cd -- "$BUNDLE_ARG" && pwd -P) || die "Bundle directory is not accessible."
[[ -d $BUNDLE_ROOT && ! -L $BUNDLE_ROOT ]] || die "Bundle root must be a real directory."
[[ $(stat -c %u -- "$BUNDLE_ROOT") == 0 ]] || die "Bundle must be extracted by root into a root-owned directory."
BAD_BUNDLE_OWNER=$(find "$BUNDLE_ROOT" -xdev -not -uid 0 -print -quit)
[[ -z $BAD_BUNDLE_OWNER ]] || die "Bundle has a non-root-owned path: $BAD_BUNDLE_OWNER"
BAD_BUNDLE_MODE=$(find "$BUNDLE_ROOT" -xdev -perm /022 -print -quit)
[[ -z $BAD_BUNDLE_MODE ]] || die "Bundle has a group/world-writable path: $BAD_BUNDLE_MODE"
(cd "$BUNDLE_ROOT" && sha256sum --strict -c SHA256SUMS)

getent passwd "$SIGNER_USER" >/dev/null || die "Required service account $SIGNER_USER does not exist."
if [[ $TEST_MODE -eq 0 ]]; then
  [[ -d /opt && ! -L /opt && $(stat -c %u -- /opt) == 0 ]] || die "Expected root-owned /opt parent."
  [[ -d /opt/thronos && ! -L /opt/thronos && $(stat -c %u -- /opt/thronos) == 0 ]] || die "Expected root-owned /opt/thronos parent."
  OPT_MODE=$(stat -c %a -- /opt)
  OPT_MODE_VALUE=$((8#$OPT_MODE))
  if (( (OPT_MODE_VALUE & 18) != 0 && (OPT_MODE_VALUE & 512) == 0 )); then die "/opt is group/world-writable without sticky-bit protection."; fi
  runuser -u "$SIGNER_USER" -- test ! -w /opt/thronos || die "/opt/thronos is writable by $SIGNER_USER."
else
  [[ -d /tmp && ! -L /tmp && $(stat -c %u -- /tmp) == 0 ]] || die "Expected root-owned /tmp parent."
  TMP_MODE=$(stat -c %a -- /tmp)
  TMP_MODE_VALUE=$((8#$TMP_MODE))
  if (( (TMP_MODE_VALUE & 18) != 0 && (TMP_MODE_VALUE & 512) == 0 )); then die "/tmp is writable without sticky-bit protection."; fi
  TEST_TOP=$(dirname -- "$(dirname -- "$(dirname -- "$RUNTIME_ROOT")")")
  case "$TEST_TOP" in /tmp/thronos-regtest-wallet-identity-ci-*) ;; *) die "Invalid test fixture root." ;; esac
  for parent in "$TEST_TOP" "$TEST_TOP/opt" "$TEST_TOP/opt/thronos"; do
    [[ -d $parent && ! -L $parent && $(stat -c %u -- "$parent") == 0 ]] || die "Test fixture parent must be a real root-owned directory: $parent"
    runuser -u "$SIGNER_USER" -- test ! -w "$parent" || die "Test fixture parent is writable by $SIGNER_USER: $parent"
  done
fi
[[ -d $RUNTIME_ROOT && ! -L $RUNTIME_ROOT ]] || die "Expected root-owned runtime at $RUNTIME_ROOT."
[[ $(stat -c %u -- "$RUNTIME_ROOT") == 0 ]] || die "$RUNTIME_ROOT must remain root-owned."
[[ -d $RUNTIME_ROOT/.venv && ! -L $RUNTIME_ROOT/.venv ]] || die "Existing runtime .venv is missing or is a symlink."
VENV_PYTHON=$RUNTIME_ROOT/.venv/bin/python
[[ -x $VENV_PYTHON && ! -d $VENV_PYTHON ]] || die "Existing .venv/bin/python is missing."
[[ $(stat -c %u -- "$VENV_PYTHON") == 0 ]] || die "The installed virtual environment must remain root-owned."
MATCH_COUNT=0
for candidate in "$RUNTIME_ROOT/package-v0.5.5.0/thronos_regtest_settlement/workflow.py" "$RUNTIME_ROOT/thronos_regtest_settlement/workflow.py"; do
  if [[ -e $candidate || -L $candidate ]]; then
    [[ -f $candidate && ! -L $candidate ]] || die "Runtime module must be a regular, non-symlink file: $candidate"
    MATCH_COUNT=$((MATCH_COUNT + 1))
    TARGET=$candidate
  fi
done
[[ $MATCH_COUNT -eq 1 ]] || die "Expected exactly one v0550 workflow.py in the supported runtime layouts."
MODULE_DIR=$(dirname -- "$TARGET")
MODULE_PARENT=$(dirname -- "$MODULE_DIR")
[[ -d $MODULE_DIR && ! -L $MODULE_DIR && -d $MODULE_PARENT && ! -L $MODULE_PARENT ]] || die "Runtime module parents must be real directories, not symlinks."
[[ $(stat -c %u -- "$MODULE_PARENT") == 0 && $(stat -c %u -- "$MODULE_DIR") == 0 && $(stat -c %u -- "$TARGET") == 0 ]] || die "Runtime module and directories must be root-owned."
SOURCE=$BUNDLE_ROOT/thronos_regtest_settlement/workflow.py
[[ -f $SOURCE && ! -L $SOURCE ]] || die "Updated workflow.py is missing."
[[ $(stat -c %u -- "$SOURCE") == 0 ]] || die "Updated module must be root-owned."
runuser -u "$SIGNER_USER" -- test -x "$VENV_PYTHON" || die "$SIGNER_USER cannot execute the existing venv Python."
runuser -u "$SIGNER_USER" -- test -r "$TARGET" || die "$SIGNER_USER cannot read the installed module."
runuser -u "$SIGNER_USER" -- test ! -w "$RUNTIME_ROOT" || die "Runtime root is writable by $SIGNER_USER; refusing update."
runuser -u "$SIGNER_USER" -- test ! -w "$MODULE_PARENT" || die "Runtime module parent is writable by $SIGNER_USER; refusing update."
runuser -u "$SIGNER_USER" -- test ! -w "$MODULE_DIR" || die "Runtime module directory is writable by $SIGNER_USER; refusing update."
runuser -u "$SIGNER_USER" -- test ! -w "$TARGET" || die "Runtime code is writable by $SIGNER_USER; refusing update."

[[ ! -e $BACKUP_DIR && ! -L $BACKUP_DIR ]] || die "Backup path already exists; inspect it and use the rollback procedure if needed."
mkdir --mode=0700 -- "$BACKUP_DIR"
cp --preserve=all -- "$TARGET" "$BACKUP"
sha256sum "$BACKUP" | awk '{print $1}' > "$BACKUP_DIR/workflow.py.before.sha256"
chmod 0600 "$BACKUP_DIR/workflow.py.before.sha256"
sync -f "$BACKUP"
sync -f "$BACKUP_DIR/workflow.py.before.sha256"
sync -f "$BACKUP_DIR"
BEFORE_META=$(stat -c '%u:%g:%a' -- "$TARGET")
cmp -s -- "$TARGET" "$BACKUP" || die "Runtime module changed while the backup was being created."

restore_original() {
  local restore_tmp
  restore_tmp=$(mktemp "$MODULE_DIR/.workflow.py.restore.XXXXXX")
  cp --preserve=all -- "$BACKUP" "$restore_tmp"
  sync -f "$restore_tmp"
  mv -fT -- "$restore_tmp" "$TARGET"
  sync -f "$MODULE_DIR"
}

TEMP_FILE=$(mktemp "$MODULE_DIR/.workflow.py.p1.XXXXXX")
trap 'rm -f -- "$TEMP_FILE"' EXIT
cp --preserve=all -- "$TARGET" "$TEMP_FILE"
cat -- "$SOURCE" > "$TEMP_FILE"
sync -f "$TEMP_FILE"
mv -fT -- "$TEMP_FILE" "$TARGET"
sync -f "$MODULE_DIR"

if [[ $(stat -c '%u:%g:%a' -- "$TARGET") != "$BEFORE_META" ]]; then
  restore_original
  die "Ownership or mode changed during atomic replacement; original module restored."
fi
if ! runuser -u "$SIGNER_USER" -- test ! -w "$TARGET" || ! runuser -u "$SIGNER_USER" -- test ! -w "$MODULE_PARENT" || ! runuser -u "$SIGNER_USER" -- test ! -w "$MODULE_DIR"; then
  restore_original
  die "Runtime code became writable by $SIGNER_USER; original module restored."
fi
if ! runuser -u "$SIGNER_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$MODULE_PARENT" "$VENV_PYTHON" - "$TARGET" <<'PY'
from pathlib import Path
import sys
import thronos_regtest_settlement.workflow as workflow
from thronos_regtest_settlement.security import ContractError

assert Path(workflow.__file__).resolve() == Path(sys.argv[1]).resolve()
validate = workflow.validate_signer_wallet_identity
assert validate({"authority_id": "thronos-earn-regtest-v0550-fresh",
                 "bitcoin_wallet": "thronos-regtest-singer"}) == "thronos-regtest-singer"
assert validate({"authority_id": "thronos-earn-regtest-v0548",
                 "bitcoin_wallet": "thronos-regtest-signer"}) == "thronos-regtest-signer"
try:
    validate({"authority_id": "thronos-earn-regtest-v0550-fresh",
              "bitcoin_wallet": "thronos-regtest-signer"})
except ContractError as exc:
    assert exc.code == "SIGNER_WALLET_FORBIDDEN"
else:
    raise AssertionError("unauthorized wallet substitution was accepted")
PY
then
  restore_original
  echo "Signer import or wallet-identity check failed; original workflow.py restored." >&2
  exit 1
fi

echo "Atomic wallet-identity update applied at $TARGET."
echo "Owner:mode preserved as $BEFORE_META; runtime code remains non-writable by $SIGNER_USER."
echo "Rollback copy: $BACKUP"
echo "No venv, config, genesis, journal, witness, registry, wallet, PSBT, key, credential, or reserve was changed."

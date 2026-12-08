#!/usr/bin/env bash
set -euo pipefail
umask 077

RUNTIME_ROOT=/opt/thronos/fresh
SIGNER_USER=thronossigner
BACKUP_DIR=/var/lib/thronos-regtest-visible-confirmation-v0550-p1-r2
BACKUP=$BACKUP_DIR/cli.py.before
BACKUP_HASH=$BACKUP_DIR/cli.py.before.sha256
TEST_MODE=0
TEST_TOP=""

die() { echo "ERROR: $*" >&2; exit 2; }
[[ $EUID -eq 0 ]] || die "Run rollback with sudo as root."
if [[ $# -eq 2 && $1 == --test-runtime-root ]]; then
  RUNTIME_ROOT=$2
  TEST_MODE=1
  case "$RUNTIME_ROOT" in
    /tmp/thronos-regtest-visible-confirmation-ci-*/opt/thronos/fresh) ;;
    *) die "Test runtime must use the dedicated /tmp CI fixture path." ;;
  esac
else
  [[ $# -eq 0 ]] || die "Usage: sudo bash rollback-visible-confirmation-root-v0550.sh"
fi

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P) || die "Rollback package directory is not accessible."
[[ -d $SCRIPT_DIR && ! -L $SCRIPT_DIR && $(stat -c %u -- "$SCRIPT_DIR") == 0 ]] || die "Rollback package must be root-owned."
BAD_PACKAGE_OWNER=$(find "$SCRIPT_DIR" -xdev -not -uid 0 -print -quit)
[[ -z $BAD_PACKAGE_OWNER ]] || die "Rollback package contains a non-root-owned path: $BAD_PACKAGE_OWNER"
BAD_PACKAGE_MODE=$(find "$SCRIPT_DIR" -xdev -perm /022 -print -quit)
[[ -z $BAD_PACKAGE_MODE ]] || die "Rollback package contains a group/world-writable path: $BAD_PACKAGE_MODE"
(cd "$SCRIPT_DIR" && sha256sum --strict -c SHA256SUMS)
[[ -f $SCRIPT_DIR/validate-visible-confirmation-python-v0550.sh && ! -L $SCRIPT_DIR/validate-visible-confirmation-python-v0550.sh ]] || die "Verified interpreter validator is missing."
source "$SCRIPT_DIR/validate-visible-confirmation-python-v0550.sh"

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
  case "$TEST_TOP" in /tmp/thronos-regtest-visible-confirmation-ci-*) ;; *) die "Invalid test fixture root." ;; esac
  for parent in "$TEST_TOP" "$TEST_TOP/opt" "$TEST_TOP/opt/thronos"; do
    [[ -d $parent && ! -L $parent && $(stat -c %u -- "$parent") == 0 ]] || die "Test fixture parent must be a real root-owned directory: $parent"
    runuser -u "$SIGNER_USER" -- test ! -w "$parent" || die "Test fixture parent is writable by $SIGNER_USER: $parent"
  done
fi
[[ -d $RUNTIME_ROOT && ! -L $RUNTIME_ROOT ]] || die "Expected installed runtime at $RUNTIME_ROOT."
assert_root_owned_components "$RUNTIME_ROOT"
validate_pinned_interpreter_layout "$RUNTIME_ROOT" "$TEST_MODE" "$TEST_TOP"
[[ -d $BACKUP_DIR && ! -L $BACKUP_DIR && $(stat -c %u -- "$BACKUP_DIR") == 0 ]] || die "Root-only rollback directory is missing."
[[ -f $BACKUP && ! -L $BACKUP && -f $BACKUP_HASH && ! -L $BACKUP_HASH ]] || die "Rollback backup or hash is missing."
[[ $(stat -c %u -- "$BACKUP") == 0 && $(stat -c '%a' -- "$BACKUP_DIR") == 700 ]] || die "Rollback evidence ownership or directory mode is unsafe."
EXPECTED_HASH=$(cat -- "$BACKUP_HASH")
ACTUAL_HASH=$(sha256sum "$BACKUP" | awk '{print $1}')
[[ $EXPECTED_HASH == "$ACTUAL_HASH" ]] || die "Rollback backup checksum mismatch."
getent passwd "$SIGNER_USER" >/dev/null || die "Required service account $SIGNER_USER does not exist."

MATCH_COUNT=0
for candidate in "$RUNTIME_ROOT/package-v0.5.5.0/thronos_regtest_settlement/cli.py" "$RUNTIME_ROOT/thronos_regtest_settlement/cli.py"; do
  if [[ -e $candidate || -L $candidate ]]; then
    [[ -f $candidate && ! -L $candidate ]] || die "Runtime module must be a regular, non-symlink file: $candidate"
    MATCH_COUNT=$((MATCH_COUNT + 1))
    TARGET=$candidate
  fi
done
[[ $MATCH_COUNT -eq 1 ]] || die "Expected exactly one supported v0550 cli.py."
MODULE_DIR=$(dirname -- "$TARGET")
MODULE_PARENT=$(dirname -- "$MODULE_DIR")
[[ -d $MODULE_DIR && ! -L $MODULE_DIR && -d $MODULE_PARENT && ! -L $MODULE_PARENT ]] || die "Runtime module parents must be real directories, not symlinks."
[[ $(stat -c %u -- "$RUNTIME_ROOT") == 0 && $(stat -c %u -- "$MODULE_PARENT") == 0 && $(stat -c %u -- "$MODULE_DIR") == 0 && $(stat -c %u -- "$TARGET") == 0 ]] || die "Runtime tree must remain root-owned."
assert_root_owned_components "$MODULE_PARENT"
runuser -u "$SIGNER_USER" -- test ! -w "$MODULE_PARENT" || die "Runtime module parent is writable by $SIGNER_USER."
runuser -u "$SIGNER_USER" -- test ! -w "$RUNTIME_ROOT" || die "Runtime root is writable by $SIGNER_USER."
runuser -u "$SIGNER_USER" -- test ! -w "$MODULE_DIR" || die "Runtime module directory is writable by $SIGNER_USER."
runuser -u "$SIGNER_USER" -- test ! -w "$TARGET" || die "Runtime code is writable by $SIGNER_USER."

TEMP_FILE=$(mktemp "$MODULE_DIR/.cli.py.rollback.XXXXXX")
trap 'rm -f -- "$TEMP_FILE"' EXIT
cp --preserve=all -- "$BACKUP" "$TEMP_FILE"
sync -f "$TEMP_FILE"
mv -fT -- "$TEMP_FILE" "$TARGET"
sync -f "$MODULE_DIR"

if ! verify_visible_confirmation_cli_import_as_signer "$MODULE_PARENT" "$TARGET"
then
  echo "Previous module was restored, but the signer import smoke test failed; stop and inspect before restart." >&2
  exit 1
fi
runuser -u "$SIGNER_USER" -- test ! -w "$TARGET" || die "Restored runtime code is writable by $SIGNER_USER."
echo "Original cli.py restored atomically at $TARGET."
echo "The backup and checksum are retained at $BACKUP_DIR."
echo "No venv, config, genesis, journal, witness, registry, wallet, PSBT, key, credential, or reserve was changed."

# Shared pinned path and import validation for the root-only P1-R2 CLI updater/rollback.
# This file is verified by the package SHA256SUMS before it is sourced.

assert_root_owned_components() {
  local path=$1 allow_leaf_symlink=${2:-no} current="" owner mode is_last
  local -a parts=()
  [[ $path == /* ]] || die "Expected an absolute trusted path: $path"
  IFS='/' read -r -a parts <<< "${path#/}"
  for ((index = 0; index < ${#parts[@]}; index++)); do
    [[ -n ${parts[index]} ]] || continue
    current="${current}/${parts[index]}"
    is_last=no
    (( index == ${#parts[@]} - 1 )) && is_last=yes
    [[ -e $current || -L $current ]] || die "Trusted path component is missing: $current"
    owner=$(stat -c %u -- "$current")
    [[ $owner == 0 ]] || die "Trusted path component is not root-owned: $current"
    if [[ -L $current ]]; then
      [[ $allow_leaf_symlink == yes && $is_last == yes ]] || die "Unexpected symlink in trusted path: $current"
    elif [[ $is_last == no ]]; then
      [[ -d $current ]] || die "Trusted path parent is not a directory: $current"
    fi
    if [[ ! -L $current ]] && runuser -u "$SIGNER_USER" -- test -w "$current"; then
      mode=$(stat -c %a -- "$current")
      if [[ ( $current == /tmp || $current == /opt ) && -d $current ]] && (( (8#$mode & 512) != 0 )); then
        : # Root-owned sticky ancestors protect their root-owned children.
      else
        die "Trusted path component is writable by $SIGNER_USER: $current"
      fi
    fi
  done
}

assert_tree_root_owned_readonly() {
  local root=$1 nonroot writable
  nonroot=$(find "$root" -xdev -not -uid 0 -print -quit)
  [[ -z $nonroot ]] || die "Interpreter/dependency tree contains a non-root-owned path: $nonroot"
  writable=$(runuser -u "$SIGNER_USER" -- find "$root" -xdev -writable -print -quit)
  [[ -z $writable ]] || die "Interpreter/dependency tree is writable by $SIGNER_USER: $writable"
}

validate_pinned_interpreter_layout() {
  local runtime_root=$1 test_mode=$2 test_top=$3 expected_venv_link
  if [[ $test_mode == 1 ]]; then
    expected_venv_link="$test_top/opt/thronos/v0548/.venv"
  else
    expected_venv_link=/opt/thronos/v0548/.venv
  fi

  VENV_LINK="$runtime_root/.venv"
  [[ -L $VENV_LINK ]] || die "Expected the existing .venv symlink at $VENV_LINK."
  [[ $(readlink -- "$VENV_LINK") == "$expected_venv_link" ]] || die ".venv symlink does not match the pinned v0548 target."
  assert_root_owned_components "$VENV_LINK" yes
  [[ $(readlink -f -- "$VENV_LINK") == "$expected_venv_link" ]] || die ".venv resolved path differs from the pinned v0548 target."

  VENV_ROOT=$expected_venv_link
  [[ -d $VENV_ROOT && ! -L $VENV_ROOT ]] || die "Pinned v0548 virtual environment target is not a real directory."
  assert_root_owned_components "$VENV_ROOT"
  assert_tree_root_owned_readonly "$VENV_ROOT"

  [[ -f $VENV_ROOT/pyvenv.cfg && ! -L $VENV_ROOT/pyvenv.cfg ]] || die "Pinned virtual environment pyvenv.cfg is missing or unsafe."
  assert_root_owned_components "$VENV_ROOT/pyvenv.cfg"
  VENV_PYTHON="$VENV_ROOT/bin/python"
  VENV_PYTHON3="$VENV_ROOT/bin/python3"
  [[ -L $VENV_PYTHON && $(readlink -- "$VENV_PYTHON") == python3 ]] || die "venv/bin/python is not the pinned python3 symlink."
  [[ -L $VENV_PYTHON3 && $(readlink -- "$VENV_PYTHON3") == /usr/bin/python3 ]] || die "venv/bin/python3 is not the pinned /usr/bin/python3 symlink."
  [[ -L /usr/bin/python3 && $(readlink -- /usr/bin/python3) == python3.13 ]] || die "/usr/bin/python3 is not the pinned python3.13 symlink."
  PYTHON_REAL=/usr/bin/python3.13
  [[ -f $PYTHON_REAL && ! -L $PYTHON_REAL && -x $PYTHON_REAL ]] || die "Pinned system interpreter is not a regular executable."
  [[ $(stat -c '%u:%g:%a' -- "$PYTHON_REAL") == 0:0:755 ]] || die "Pinned system interpreter must remain root:root mode 0755."
  [[ $(readlink -f -- "$VENV_PYTHON") == "$PYTHON_REAL" ]] || die "venv interpreter does not resolve to the pinned system interpreter."
  assert_root_owned_components "$VENV_PYTHON" yes
  assert_root_owned_components "$VENV_PYTHON3" yes
  assert_root_owned_components /usr/bin/python3 yes
  assert_root_owned_components "$PYTHON_REAL"
  runuser -u "$SIGNER_USER" -- test -x "$VENV_PYTHON" || die "$SIGNER_USER cannot execute the pinned interpreter."
  runuser -u "$SIGNER_USER" -- test ! -w "$PYTHON_REAL" || die "Pinned system interpreter is writable by $SIGNER_USER."

  PYTHON_STDLIB=/usr/lib/python3.13
  [[ -d $PYTHON_STDLIB && ! -L $PYTHON_STDLIB ]] || die "Pinned Python 3.13 standard library is missing."
  assert_root_owned_components "$PYTHON_STDLIB"
  [[ -d $PYTHON_STDLIB/lib-dynload && ! -L $PYTHON_STDLIB/lib-dynload ]] || die "Pinned Python 3.13 extension library directory is missing."
  assert_root_owned_components "$PYTHON_STDLIB/lib-dynload"

  VENV_SITE_PACKAGES="$VENV_ROOT/lib/python3.13/site-packages"
  [[ -d $VENV_SITE_PACKAGES && ! -L $VENV_SITE_PACKAGES ]] || die "Pinned venv site-packages directory is missing."
  assert_root_owned_components "$VENV_SITE_PACKAGES"
  assert_tree_root_owned_readonly "$VENV_SITE_PACKAGES"
}

verify_visible_confirmation_cli_import_as_signer() {
  local module_parent=$1 target=$2
  runuser -u "$SIGNER_USER" -- sh -c 'cd / && exec env -i HOME=/nonexistent PYTHONDONTWRITEBYTECODE=1 "$@"' \
    sh "$VENV_PYTHON" -I -S - "$module_parent" "$target" "$VENV_ROOT" "$VENV_SITE_PACKAGES" "$PYTHON_REAL" "$PYTHON_STDLIB" <<'PY'
from pathlib import Path
import os
import site
import stat
import sys
import sysconfig

module_parent = Path(sys.argv[1]).resolve(strict=True)
expected_cli = Path(sys.argv[2]).resolve(strict=True)
venv_root = Path(sys.argv[3]).resolve(strict=True)
venv_site = Path(sys.argv[4]).resolve(strict=True)
expected_python = Path(sys.argv[5]).resolve(strict=True)
expected_stdlib = Path(sys.argv[6]).resolve(strict=True)

def fail(message):
    raise SystemExit(f"unsafe Python import environment: {message}")

def secure_path(value):
    lexical = Path(value)
    if not lexical.is_absolute():
        lexical = Path.cwd() / lexical
    if ".." in lexical.parts:
        fail(f"parent traversal in import path: {lexical}")
    current = Path("/")
    for part in lexical.parts[1:]:
        current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            fail(f"unresolvable import path component {current}: {exc}")
        if stat.S_ISLNK(info.st_mode):
            fail(f"unapproved symlink in import path: {current}")
        component = current
        info = component.stat()
        if info.st_uid != 0:
            fail(f"non-root-owned import path component: {component}")
        if os.access(component, os.W_OK):
            sticky_ancestor = (str(component) in ("/opt", "/tmp")
                               and stat.S_ISDIR(info.st_mode)
                               and bool(info.st_mode & stat.S_ISVTX))
            if not sticky_ancestor:
                fail(f"signer-writable import path component: {component}")
    resolved = lexical.resolve(strict=True)
    if resolved != lexical:
        fail(f"import path did not resolve exactly as supplied: {lexical} -> {resolved}")
    return resolved

if sys.flags.isolated != 1 or sys.flags.no_site != 1 or sys.flags.ignore_environment != 1:
    fail("interpreter was not launched in isolated no-site mode")
if sys.version_info[:2] != (3, 13):
    fail(f"unexpected interpreter version: {sys.version}")
if Path(sys.executable).resolve(strict=True) != expected_python:
    fail("sys.executable resolved outside the pinned system interpreter")
if Path(sysconfig.get_path("stdlib")).resolve(strict=True) != expected_stdlib:
    fail("standard-library root differs from the pinned Python 3.13 path")

base_paths = []
archive_paths = []
for entry in sys.path:
    if not entry:
        continue
    candidate = Path(entry)
    if not candidate.exists():
        continue
    resolved = secure_path(candidate)
    if resolved == expected_stdlib or expected_stdlib in resolved.parents:
        base_paths.append(resolved)
    elif resolved.suffix == ".zip" and resolved.parent == expected_stdlib.parent:
        archive_paths.append(resolved)
    else:
        fail(f"unexpected isolated interpreter search path: {resolved}")

cfg = {}
for line in (venv_root / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
    if "=" in line:
        key, value = line.split("=", 1)
        cfg[key.strip().lower()] = value.strip()
if cfg.get("home", "").rstrip("/") != "/usr/bin":
    fail("pyvenv.cfg does not pin the expected /usr/bin interpreter home")
if not cfg.get("version", "").startswith("3.13."):
    fail("pyvenv.cfg does not identify a Python 3.13 virtual environment")

system_sites = []
if cfg.get("include-system-site-packages", "false").lower() == "true":
    system_sites.extend(site.getsitepackages())
    for key in ("purelib", "platlib"):
        system_sites.append(sysconfig.get_path(key))
system_sites = list(dict.fromkeys(Path(p) for p in system_sites if p and Path(p).exists()))
for path in system_sites:
    secure_path(path)

trusted_roots = [expected_stdlib, *archive_paths, *(p.resolve(strict=True) for p in system_sites), venv_site, module_parent]
for root in (venv_site, module_parent):
    secure_path(root)
sys.path[:] = [str(p) for p in dict.fromkeys([*base_paths, *archive_paths, *system_sites,
                                               venv_site, module_parent])]
if "sitecustomize" in sys.modules or "usercustomize" in sys.modules:
    fail("site customization was loaded")

import inspect
import thronos_regtest_settlement.cli as cli
import thronos_regtest_settlement.workflow as workflow
from thronos_regtest_settlement.security import ContractError

if Path(cli.__file__).resolve(strict=True) != expected_cli:
    fail("CLI module resolved outside the root-owned runtime module")
if Path(workflow.__file__).resolve(strict=True) != expected_cli.parent / "workflow.py":
    fail("workflow dependency resolved outside the same root-owned runtime module")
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
    fail("unauthorized wallet substitution was accepted")
public_confirmation_source = inspect.getsource(cli._type_confirmation)
if "input(prompt)" not in public_confirmation_source or "getpass" in public_confirmation_source:
    fail("public transaction confirmation is not visible terminal input")
private_prompt_source = inspect.getsource(cli._read_hidden_passphrase)
if "getpass.getpass" not in private_prompt_source or "GetPassWarning" not in private_prompt_source:
    fail("private key passphrase does not reject echoed fallback")
if not callable(cli.transaction_confirmation_code):
    fail("transaction-bound short confirmation helper is missing")

def within(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False

for name, module in tuple(sys.modules.items()):
    origin = getattr(module, "__file__", None)
    if origin:
        text = str(origin)
        if text in ("<stdin>", "<string>"):
            continue  # Synthetic interpreter entry point, not an imported filesystem dependency.
        zip_root = next((root for root in archive_paths if ".zip/" in text
                         and text.startswith(str(root) + "/")), None)
        if zip_root is not None:
            secure_path(zip_root)
            continue
        resolved = secure_path(origin)
        if not any(within(resolved, root) for root in trusted_roots):
            fail(f"import {name} came from an unpinned root: {resolved}")
    package_path = getattr(module, "__path__", None)
    if package_path is not None:
        for item in package_path:
            resolved = secure_path(item)
            if not any(within(resolved, root) for root in trusted_roots):
                fail(f"package {name} searches an unpinned directory: {resolved}")
print("Isolated signer import passed; every imported dependency is root-owned and signer-read-only.")
PY
}

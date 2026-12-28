"""Explicitly enrolled, bounded startup of existing services. No execution APIs."""
import hashlib
import json
import re
import shlex
import stat
import os
import subprocess
import time
from pathlib import Path

from thronos_regtest_settlement.registry import key_for_role
from thronos_regtest_settlement.rotation import registry_sha256
from thronos_regtest_settlement.security import parse_time, strict_json, utc_now
from thronos_regtest_settlement.workflow import make_registry
from .health import require, check_chain
from .tip import signed_record, current_anchor
from .peer import JournalPeerClient

ENROLL_DOMAIN = b"thronos/pair-a/ops1b/enrollment/v1\n"
ROLES = {"debian_core", "debian_peer", "windows_core", "windows_witness"}


def enrollment(cfg):
    registry = make_registry(cfg)
    record = strict_json(Path(cfg["ops1b"]["enrollment_file"]).read_bytes())
    require(record["hash"] == cfg["ops1b"]["enrollment_hash"], "ENROLLMENT_PIN_MISMATCH")
    op = key_for_role(registry, "operator")
    b = signed_record(record, op["public_key"], ENROLL_DOMAIN)
    require(set(b) == {"profile", "network", "authority_id", "registry_sha256", "operator_key_id",
                       "revision", "expires_at", "roles", "vm_id"}, "ENROLLMENT_FIELDS_INVALID")
    require(b["profile"] == "thronos-pair-a-ops-enrollment-v1" and b["network"] == "regtest"
            and b["authority_id"] == cfg["authority_id"] and b["registry_sha256"] == registry_sha256(registry)
            and b["operator_key_id"] == op["key_id"] and type(b["revision"]) is int and b["revision"] >= 1
            and utc_now() < parse_time(b["expires_at"]), "ENROLLMENT_SCOPE_INVALID")
    roles = b["roles"]
    require(type(roles) is dict and ROLES <= set(roles) and
            all(k in ROLES or re.fullmatch(r"authorization_reader_[1-9][0-9]*", k) for k in roles),
            "ENROLLMENT_ROLES_INVALID")
    require(re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                         b["vm_id"]) and b["vm_id"] != "00000000-0000-0000-0000-000000000000", "VM_ID_INVALID")
    for role, item in roles.items():
        if role.startswith("debian_") or (role.startswith("authorization_reader_") and item.get("kind") == "systemd"):
            extra = {"binary_sha256", "data_dir", "config_sha256", "config_file"} if role == "debian_core" else set()
            require(set(item) == {"kind", "name", "user", "fragment_sha256", "exec_sha256"} | extra
                    and item["kind"] == "systemd"
                    and re.fullmatch(r"[a-zA-Z0-9_.@-]+\.service", item["name"])
                    and re.fullmatch(r"[a-z_][a-z0-9_-]*", item["user"]) and item["user"] != "root"
                    and all(re.fullmatch(r"[0-9a-f]{64}", item[k]) for k in ("fragment_sha256", "exec_sha256")),
                    "SYSTEMD_MAPPING_INVALID")
        else:
            extra = {"binary_sha256", "data_dir", "config_sha256", "config_file"} if role == "windows_core" else set()
            require(set(item) == {"kind", "name", "user", "definition_sha256", "acl_sha256"} | extra
                    and item["kind"] in ("service", "task")
                    and re.fullmatch(r"[A-Za-z0-9_.@-]+", item["name"])
                    and isinstance(item["user"], str) and item["user"]
                    and all(re.fullmatch(r"[0-9a-f]{64}", item[k]) for k in ("definition_sha256", "acl_sha256")),
                    "WINDOWS_MAPPING_INVALID")
    require(all(v["kind"] == "systemd" for k, v in roles.items() if k.startswith("authorization_reader_")),
            "READER_UNIT_REQUIRED")
    require(roles["windows_core"]["kind"] == "service", "WINDOWS_CORE_SERVICE_REQUIRED")
    require(roles["windows_witness"]["kind"] == "task", "WINDOWS_WITNESS_TASK_REQUIRED")
    names = [item["name"].lower() for item in roles.values()]
    require(len(names) == len(set(names)), "DUPLICATE_SERVICE")
    for role in ("debian_core", "windows_core"):
        require(re.fullmatch(r"[0-9a-f]{64}", roles[role]["binary_sha256"])
                and isinstance(roles[role]["data_dir"], str) and roles[role]["data_dir"]
                and re.fullmatch(r"[0-9a-f]{64}", roles[role]["config_sha256"])
                and isinstance(roles[role]["config_file"], str) and roles[role]["config_file"], "CORE_MAPPING_INVALID")
    return b


def validate_core_args(args, data_dir):
    """Reject duplicate or negated chain/data selectors before starting Core."""
    lowered = [a.lower() for a in args[1:]]
    selectors = [a for a in lowered if a.startswith(("-regtest", "-noregtest", "-chain",
                                                        "-nochain", "-testnet", "-signet"))]
    require(len(selectors) == 1 and selectors[0] in ("-regtest", "-regtest=1", "-chain=regtest"),
            "CORE_NOT_ISOLATED")
    dirs = [a for a in args[1:] if a.lower().startswith(("-datadir", "-nodatadir"))]
    require(dirs == ["-datadir=" + data_dir], "CORE_DATA_DIR_INVALID")


def verify_rpc_policy(item, args):
    """Check the pinned effective local config and monitor credential allowlist.
    Only the credential username is compared; never return or log its password.
    """
    cfg_path = Path(item["config_file"])
    require(cfg_path.is_absolute() and cfg_path.is_file(), "CORE_CONFIG_INVALID")
    explicit = [a.split("=", 1)[1] for a in args if a.startswith("-conf=")]
    require(len(explicit) <= 1 and (explicit[0] if explicit else str(Path(item["data_dir"]) / "bitcoin.conf"))
            == str(cfg_path), "CORE_CONFIG_PATH_MISMATCH")
    require(not any(a.lower().startswith(("-includeconf", "-rpcwhitelist", "-rpcauth", "-norpcwhitelist", "-norpc", "-noconf", "-rpcuser", "-rpcpassword")) for a in args),
            "RPC_POLICY_OVERRIDE")
    raw = cfg_path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == item["config_sha256"], "CORE_CONFIG_DIGEST_MISMATCH")
    entries = []
    section = "default"
    for line in raw.decode("utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].lower()
            continue
        require("=" in line, "RPC_POLICY_INVALID")
        key, value = line.split("=", 1)
        key = key.strip().lower()
        require(key != "includeconf", "RPC_POLICY_INCLUDE_FORBIDDEN")
        if section in ("default", "regtest"):
            entries.append((key, value.strip()))
    defaults = [v for k, v in entries if k == "rpcwhitelistdefault"]
    require(defaults and all(v == "1" for v in defaults), "RPC_DEFAULT_NOT_DENY")
    cookie = Path(item["_cookie_file"]).read_text(encoding="utf-8").strip()
    require(":" in cookie, "RPC_CREDENTIAL_INVALID")
    username = cookie.split(":", 1)[0]
    require(username and username != "__cookie__", "RPC_COOKIE_ADMIN_FORBIDDEN")
    matches = [v.split(":", 1)[1] for k, v in entries
               if k == "rpcwhitelist" and ":" in v and v.split(":", 1)[0] == username]
    safe = {"getblockchaininfo", "getblockhash", "getnetworkinfo", "getwalletinfo", "getbalances",
            "getrawtransaction", "gettxout", "getmempoolentry", "getindexinfo", "getblockheader",
            "getblock", "listunspent", "getaddressinfo", "getrawmempool"}
    require(matches and all({"getblockchaininfo", "getblockhash"} <= set(v.split(",")) <= safe
                            for v in matches), "RPC_ALLOWLIST_INVALID")


def trusted_path(path):
    """Check every link and parent, including shared venv interpreter links."""
    pending = list(Path(path).absolute().parts[1:])
    current = Path("/")
    links = 0
    while pending:
        part = pending.pop(0)
        if part == "..":
            current = current.parent
            continue
        candidate = current / part
        s = candidate.lstat()
        require(s.st_uid == 0 and (stat.S_ISLNK(s.st_mode) or not s.st_mode & 0o022), "PATH_UNSAFE")
        if stat.S_ISLNK(s.st_mode):
            links += 1
            require(links <= 40, "PATH_LINK_LOOP")
            target = Path(os.readlink(candidate))
            if target.is_absolute():
                current = Path("/")
                pending = list(target.parts[1:]) + pending
            else:
                pending = list(target.parts) + pending
        else:
            current = candidate
    return current


def trusted_python(path):
    resolved = trusted_path(path)
    venv = trusted_path(Path(path).parent.parent)
    require((venv / "pyvenv.cfg").is_file(), "VENV_REQUIRED")
    for parent, dirs, files in os.walk(venv, followlinks=False):
        for name in dirs + files:
            entry = Path(parent) / name
            target = trusted_path(entry)
            if entry.is_symlink() and entry.is_dir():
                require(target.is_relative_to(venv), "VENV_EXTERNAL_DIRECTORY")
    require(resolved.is_file(), "PYTHON_INVALID")


def protected_root_file(path):
    path = Path(path)
    require(path.is_absolute() and path.resolve() == path, "UNIT_PATH_INVALID")
    for p in (path, *path.parents):
        s = p.stat()
        require(s.st_uid == 0 and not s.st_mode & (stat.S_IWGRP | stat.S_IWOTH), "UNIT_PATH_UNSAFE")
    return path


def systemd_identity(item, run=subprocess.run):
    def show(prop):
        r = run(["systemctl", "show", item["name"], "--property=" + prop, "--value"],
                check=True, capture_output=True, text=True, timeout=10)
        return r.stdout.rstrip("\n")
    require(show("LoadState") == "loaded" and show("User") == item["user"] and not show("DropInPaths"),
            "UNIT_IDENTITY_MISMATCH")
    path = protected_root_file(show("FragmentPath"))
    command = show("ExecStart")
    match = re.search(r"path=([^ ;]+)\s*;\s*argv\[\]=([^;]+)", command)
    require(match is not None and command.count("argv[]=") == 1, "UNIT_COMMAND_INVALID")
    args = shlex.split(match.group(2).strip())
    normalized = json.dumps(args, separators=(",", ":"), ensure_ascii=True).encode()
    require(hashlib.sha256(path.read_bytes()).hexdigest() == item["fragment_sha256"]
            and hashlib.sha256(normalized).hexdigest() == item["exec_sha256"], "UNIT_DIGEST_MISMATCH")
    if "binary_sha256" not in item:
        require(len(args) == 11 and args[1:3] == ["-I", "-B"] and
                Path(args[3]).name == "run_ops1b.py" and
                args[4:7] == ["service", "--service", "monitor"] and
                args[7] == "--config" and args[9:] == ["--role", "signer"], "READER_COMMAND_INVALID")
        trusted_python(args[0])
        protected_root_file(args[3])
        protected_root_file(args[8])
        # Every imported package member must also be protected from service users.
        package = Path(args[3]).parent
        for parent, dirs, files in os.walk(package, followlinks=False):
            for name in dirs + files:
                protected_root_file(Path(parent) / name)
    if "binary_sha256" in item:
        binary = protected_root_file(match.group(1))
        require(binary.name == "bitcoind" and hashlib.sha256(binary.read_bytes()).hexdigest() == item["binary_sha256"],
                "CORE_BINARY_MISMATCH")
        protected_root_file(item["config_file"])
        verify_rpc_policy(item, args)
        validate_core_args(args, item["data_dir"])
    state = show("ActiveState")
    if state == "active" and "binary_sha256" in item:
        pid = show("MainPID")
        require(pid.isdecimal() and int(pid) > 1, "CORE_PID_INVALID")
        proc = Path("/proc") / pid
        require(hashlib.sha256((proc / "exe").read_bytes()).hexdigest() == item["binary_sha256"],
                "RUNNING_CORE_MISMATCH")
        running = (proc / "cmdline").read_bytes().rstrip(b"\0").decode().split("\0")
        require(running == args, "RUNNING_CORE_ARGS_MISMATCH")
    return state


def wait_until(check, seconds=180, interval=2, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + seconds
    while True:
        try:
            result = check()
            if result:
                return result
        except Exception:
            pass
        require(clock() < deadline, "DEPENDENCY_TIMEOUT")
        sleep(min(interval, max(0, deadline - clock())))


def start_systemd(item, run=subprocess.run):
    state = systemd_identity(item, run)
    if state == "active":
        return
    require(state == "inactive", "UNIT_NOT_SAFE_TO_START")
    run(["systemctl", "start", "--no-block", item["name"]], check=True, capture_output=True, timeout=10)
    wait_until(lambda: systemd_identity(item, run) == "active")


def boot_linux(cfg):
    b = enrollment(cfg)
    core = dict(b["roles"]["debian_core"], _cookie_file=cfg["bitcoin_cookie_file"])
    current_anchor(cfg)
    start_systemd(core)
    wait_until(lambda: check_chain(cfg))
    start_systemd(b["roles"]["debian_peer"])
    for name in sorted(k for k in b["roles"] if k.startswith("authorization_reader_")
                       and b["roles"][k]["kind"] == "systemd"):
        start_systemd(b["roles"][name])


def peer_ready(cfg):
    from .peer import JournalPeerClient
    current = current_anchor(cfg)
    peer = JournalPeerClient(**cfg["journal_peer"])
    remote = peer.read_tip()
    require(current == remote, "INDEPENDENT_ANCHOR_MISMATCH")
    cp = peer.read()
    from .health import checkpoint_valid
    checkpoint_valid(cp, cfg, make_registry(cfg))
    return cp

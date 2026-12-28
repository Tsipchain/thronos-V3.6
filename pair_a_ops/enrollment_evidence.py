"""Read-only enrollment evidence. Output is a proposal, never an authorization."""
import hashlib
import json
import re
import shlex
import subprocess

from .health import require
from .orchestration import protected_root_file


def describe_systemd(name):
    require(re.fullmatch(r"[a-zA-Z0-9_.@-]+\.service", name), "UNIT_NAME_INVALID")
    def show(prop):
        return subprocess.run(["systemctl", "show", name, "--property="+prop, "--value"],
            check=True, capture_output=True, text=True, timeout=10).stdout.rstrip("\n")
    require(show("LoadState") == "loaded" and not show("DropInPaths"), "UNIT_IDENTITY_MISMATCH")
    user = show("User")
    require(user and user != "root", "UNIT_USER_INVALID")
    path = protected_root_file(show("FragmentPath"))
    match = re.search(r"path=([^ ;]+)\s*;\s*argv\[\]=([^;]+)", show("ExecStart"))
    require(match is not None, "UNIT_COMMAND_INVALID")
    args = shlex.split(match.group(2).strip())
    normalized = json.dumps(args, separators=(",", ":"), ensure_ascii=True).encode()
    return dict(kind="systemd", name=name, user=user,
                fragment_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                exec_sha256=hashlib.sha256(normalized).hexdigest())

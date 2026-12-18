#!/usr/bin/env python3
"""Root-only offline overlay switch. Does not start services or modify databases."""
import argparse
import hashlib
import fcntl
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess

ROOT = Path("/opt/thronos/pair-a-ops")
RUNTIME = Path("/opt/thronos/fresh")
PYTHON = RUNTIME / ".venv/bin/python"
CONFIG = "/etc/thronos/pair-a-ops/signer.json"


def trusted(path):
    # Resolve each link individually; checking only the final realpath misses
    # writable intermediate links in a shared virtual environment.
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
        if s.st_uid != 0 or (not stat.S_ISLNK(s.st_mode) and s.st_mode & 0o022):
            raise ValueError("untrusted path")
        if stat.S_ISLNK(s.st_mode):
            links += 1
            if links > 40:
                raise ValueError("link loop")
            target = Path(os.readlink(candidate))
            if target.is_absolute():
                current = Path("/")
                pending = list(target.parts[1:]) + pending
            else:
                pending = list(target.parts) + pending
        else:
            current = candidate
    return current


def verify_release(root):
    manifest = json.loads((root / "manifest.json").read_text())
    if manifest["profile"] != "thronos-pair-a-ops-v1" or manifest["platform"] != "debian":
        raise ValueError("manifest profile")
    for name, digest in manifest["files"].items():
        rel = PurePosixPath(name)
        if rel.is_absolute() or ".." in rel.parts or "\\" in name:
            raise ValueError("invalid path")
        path = root.joinpath(*rel.parts)
        if path.resolve() != path.absolute() or not path.is_file():
            raise ValueError("invalid file")
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("digest mismatch")
    return manifest


def switch(target):
    tmp = ROOT / (".current-" + str(os.getpid()))
    os.symlink(str(target), tmp)
    os.replace(tmp, ROOT / "current")
    fd = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def main():
    p = argparse.ArgumentParser()
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--install", type=Path)
    group.add_argument("--rollback", type=Path)
    p.add_argument("--apply", action="store_true")
    a = p.parse_args()
    if os.geteuid() != 0 or not a.apply:
        raise SystemExit("root and --apply required")
    # Refuse to switch beneath a running monitor.
    active = subprocess.run(["systemctl", "is-active", "--quiet", "thronos-pair-a-monitor.service"])
    if active.returncode == 0:
        raise SystemExit("stop monitor before switching")
    trusted(RUNTIME)
    trusted(PYTHON)
    trusted(RUNTIME / "thronos_regtest_settlement")
    trusted(RUNTIME / "services")
    if (RUNTIME / "services/__init__.py").exists():
        raise SystemExit("unexpected services package initializer")
    for folder in (RUNTIME / "thronos_regtest_settlement", RUNTIME / "services/__pycache__", RUNTIME / "__pycache__"):
        if folder.exists():
            for parent, dirs, files in os.walk(folder, followlinks=False):
                for name in dirs + files:
                    trusted(Path(parent) / name)
    for file in RUNTIME.glob("*.py"):
        trusted(file)
    for name in json.loads((Path(__file__).resolve().parents[3] / "runtime-pins.json").read_text()):
        trusted(RUNTIME / name)
    venv = trusted(RUNTIME / ".venv")
    for parent, dirs, files in os.walk(venv, followlinks=False):
        for name in dirs + files:
            trusted(Path(parent) / name)
    trusted(ROOT.parent)
    ROOT.mkdir(mode=0o755, exist_ok=True)
    trusted(ROOT)
    releases = ROOT / "releases"
    releases.mkdir(mode=0o755, exist_ok=True)
    trusted(releases)
    lock = open(ROOT / ".install-lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if a.install:
        src = a.install.absolute()
        manifest = verify_release(src)
        digest = hashlib.sha256((src / "manifest.json").read_bytes()).hexdigest()
        target = releases / digest
        if not target.exists():
            stage = releases / (".stage-" + str(os.getpid()))
            stage.mkdir(mode=0o700)
            try:
                for name in [*manifest["files"], "manifest.json"]:
                    dest = stage / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src / name, dest)
                    dest.chmod(0o444)
                verify_release(stage)
                for directory, _, _ in os.walk(stage, topdown=False):
                    Path(directory).chmod(0o555)
                os.rename(stage, target)
            except BaseException:
                shutil.rmtree(stage, ignore_errors=True)
                raise
    else:
        target = a.rollback.absolute()
        if target.parent != releases or not target.is_dir():
            raise SystemExit("rollback must select an installed release")
    trusted(target)
    verify_release(target)
    # The unprivileged account verifies runtime imports and current state.
    subprocess.run(["runuser", "-u", "thronosmonitor", "--", str(PYTHON), "-I", "-B",
                    str(target / "run.py"), "--runtime-root", str(RUNTIME),
                    "local-preflight", "--config", CONFIG, "--role", "signer"], check=True)
    switch(target)
    print("Release switched. Services were not started.")


if __name__ == "__main__":
    main()

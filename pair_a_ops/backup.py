"""Offline backup and restore-to-new-file only. Never replaces operational state."""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from .health import readonly, schema_digest


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_verified(source, destination, expected_sha=None, expected_schema=None):
    source, destination = Path(source), Path(destination)
    if expected_sha and any(Path(str(source) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("restore source must be a sealed backup")
    if expected_sha is not None and sha(source) != expected_sha:
        raise ValueError("backup digest mismatch")
    if expected_schema is not None and schema_digest(source) != expected_schema:
        raise ValueError("backup schema mismatch")
    # Exclusive creation prevents overwriting an existing database or symlink.
    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        if expected_sha:
            shutil.copyfile(source, destination)
            if sha(destination) != expected_sha:
                raise ValueError("restored digest mismatch")
        else:
            with closing(readonly(source)) as src, closing(sqlite3.connect(destination)) as dst:
                src.backup(dst)
                # Seal the new backup as a standalone file, without WAL sidecars.
                if dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                    raise ValueError("backup could not be sealed")
        with closing(readonly(destination)) as dst:
            if [tuple(row) for row in dst.execute("PRAGMA integrity_check")] != [("ok",)]:
                raise ValueError("backup integrity failed")
        if schema_digest(source) != schema_digest(destination):
            raise ValueError("schema changed during backup")
        with open(destination, "r+b") as stream:
            os.fsync(stream.fileno())
        return {"sha256": sha(destination), "schema_sha256": schema_digest(destination)}
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def main():
    p = argparse.ArgumentParser()
    p.add_argument("operation", choices=("backup", "restore-new"))
    p.add_argument("source")
    p.add_argument("destination")
    p.add_argument("--sha256")
    p.add_argument("--schema-sha256")
    a = p.parse_args()
    if a.operation == "restore-new" and not (a.sha256 and a.schema_sha256):
        p.error("restore-new requires both expected hashes")
    try:
        print(json.dumps(copy_verified(a.source, a.destination, a.sha256, a.schema_sha256), sort_keys=True))
    except Exception:
        print('{"ok":false,"code":"BACKUP_FAILED"}')
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

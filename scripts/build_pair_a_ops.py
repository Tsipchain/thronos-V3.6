"""Build reproducible source-only offline overlays; no credentials or runtime state."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "thronos-pair-a-ops-v1"


def digest(b):
    return hashlib.sha256(b).hexdigest()


def source_bytes(path):
    # Git checkout line endings differ between Windows and Linux.
    return path.read_bytes().replace(b"\r\n", b"\n")


def build(out):
    out.mkdir(parents=True, exist_ok=True)
    common = ["run.py", "runtime-pins.json", *[str(p.relative_to(ROOT)).replace("\\", "/")
              for p in sorted((ROOT / "pair_a_ops").glob("*.py"))]]
    for platform, extension in (("windows", "zip"), ("debian", "tar.gz")):
        platform_files = sorted(p.relative_to(ROOT).as_posix()
                                for p in (ROOT / "installers/pair-a" / platform).iterdir() if p.is_file())
        files = {name: source_bytes(ROOT / name) for name in sorted(common + platform_files)}
        files["RUNBOOK.md"] = source_bytes(ROOT / "docs/PAIR_A_OPS1_RUNBOOK.md")
        manifest = {"profile": PROFILE, "platform": platform,
                    "files": {name: digest(b) for name, b in sorted(files.items())}}
        files["manifest.json"] = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
        archive = out / ("thronos-pair-a-ops1-v0560-" + platform + "." + extension)
        if platform == "windows":
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as z:
                for name, data in sorted(files.items()):
                    entry = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
                    entry.create_system = 3
                    entry.compress_type = zipfile.ZIP_STORED
                    entry.external_attr = 0o100644 << 16
                    z.writestr(entry, data)
        else:
            with archive.open("wb") as stream, gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0, compresslevel=0) as gz:
                with tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tar:
                    for name, data in sorted(files.items()):
                        entry = tarfile.TarInfo(name)
                        entry.size, entry.mode, entry.mtime = len(data), 0o644, 0
                        tar.addfile(entry, io.BytesIO(data))
        archive.with_name(archive.name + ".sha256").write_text(digest(archive.read_bytes()) + "  " + archive.name + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    build(p.parse_args().out)

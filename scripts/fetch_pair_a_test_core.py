"""Fetch the pinned Core 31.0 executable for disposable CI only."""
import argparse
import hashlib
import os
from pathlib import Path
import tarfile
import tempfile
import urllib.request
import zipfile

PINS = {
    "win32": ("bitcoin-31.0-win64.zip", "82fd2c504a0f20a31d4d13bd407783d6fc7bf17622d0ce85228a9b92694e03f0", "bitcoin-31.0/bin/bitcoind.exe"),
    "linux": ("bitcoin-31.0-x86_64-linux-gnu.tar.gz", "d3e4c58a35b1d0a97a457462c94f55501ad167c660c245cb1ffa565641c65074", "bitcoin-31.0/bin/bitcoind"),
}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    import sys
    archive, digest, member = PINS[sys.platform]
    with tempfile.TemporaryDirectory(prefix="core-download-") as tmp:
        path = Path(tmp) / archive
        url = "https://bitcoincore.org/bin/bitcoin-core-31.0/" + archive
        with urllib.request.urlopen(url, timeout=120) as response, path.open("wb") as out:
            while chunk := response.read(1024 * 1024):
                out.write(chunk)
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise SystemExit("Core archive digest mismatch")
        if sys.platform == "win32":
            with zipfile.ZipFile(path) as z:
                executable = z.read(member)
        else:
            with tarfile.open(path, "r:gz") as tar:
                item = tar.getmember(member)
                if not item.isfile():
                    raise SystemExit("Core archive member invalid")
                executable = tar.extractfile(item).read()
        args.out.mkdir(parents=True, exist_ok=True)
        target = args.out / Path(member).name
        target.write_bytes(executable)
        if os.name != "nt":
            target.chmod(0o755)


if __name__ == "__main__":
    main()

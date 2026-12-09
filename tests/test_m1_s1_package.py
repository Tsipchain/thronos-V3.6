import hashlib
import json
import sys
import zipfile

from scripts import build_m1_s1_package as builder


def test_text_bytes_normalize_windows_newlines():
    assert builder.normalize_text_bytes(b"first\r\nsecond\r\n") == b"first\nsecond\n"


def test_package_is_reproducible_and_production_disabled(tmp_path, monkeypatch, capsys):
    packages = []
    for name in ("one.zip", "two.zip"):
        output = tmp_path / name
        monkeypatch.setattr(sys, "argv", ["build_m1_s1_package.py", "--output", str(output)])
        assert builder.main() == 0
        capsys.readouterr()
        packages.append(output.read_bytes())
    assert packages[0] == packages[1]

    with zipfile.ZipFile(tmp_path / "one.zip") as archive:
        assert all(info.compress_type == zipfile.ZIP_STORED for info in archive.infolist())
        manifest = json.loads(archive.read("PACKAGE_MANIFEST.json"))
        assert manifest["network"] == "regtest"
        assert manifest["signing_enabled"] is False
        assert manifest["broadcast_enabled"] is False
        assert manifest["genesis_initialization_enabled"] is False
        assert set(manifest["production_financial_flags"].values()) == {0}
        for item in manifest["files"]:
            data = archive.read(item["path"])
            assert b"\r\n" not in data
            assert hashlib.sha256(data).hexdigest() == item["sha256"]


#!/bin/sh
set -eu
# Package directory, trusted Python, trusted bitcoind, SHA256, mapping, transferred kit.
[ "$#" -eq 6 ] || { echo "usage: sh accept-disposable.sh PACKAGE PYTHON BITCOIND CORE_SHA256 MAPPING KIT" >&2; exit 2; }
package=$1
python=$2
core=$3
core_sha=$4
mapping=$5
kit=$6
[ "$(sha256sum "$core" | cut -d ' ' -f 1)" = "$core_sha" ] || { echo "Core digest mismatch" >&2; exit 1; }
[ -z "$(ip -4 route show default)" ] || { echo "Default route present; stop" >&2; exit 1; }
printf 'Enter the SHA256 displayed on the Windows host: ' >/dev/tty
IFS= read -r expected </dev/tty
[ "${#expected}" -eq 64 ] && [ "$(sha256sum "$kit" | cut -d ' ' -f 1)" = "$expected" ] || { echo "Session digest mismatch" >&2; exit 1; }
umask 077
session=$(mktemp -d)
trap 'rm -rf "$session"' EXIT HUP INT TERM
"$python" -I -B - "$kit" "$session" "$mapping" <<'PY'
import ipaddress,json,subprocess,sys,zipfile
from pathlib import Path
kit,dest,mapping=sys.argv[1:]
link=json.loads(Path(mapping).read_bytes())
ip=ipaddress.ip_address(link["client_ip"])
addresses=json.loads(subprocess.check_output(["ip","-j","address","show"]))
if not any(a.get("local")==str(ip) for x in addresses for a in x.get("addr_info", [])):
    raise SystemExit("Mapped isolated address missing")
allowed={"session.json","ca.pem","control.pem","control.key","execution.pem","execution.key","m2.pem","m2.key"}
with zipfile.ZipFile(kit) as z:
    names=z.namelist()
    if len(names)!=len(allowed) or set(names)!=allowed or any(x.file_size>65536 for x in z.infolist()):
        raise SystemExit("Invalid session archive")
    for name in names:
        (Path(dest)/name).write_bytes(z.read(name))
PY
printf 'Type START DISPOSABLE REGTEST: ' >/dev/tty
IFS= read -r approval </dev/tty
[ "$approval" = "START DISPOSABLE REGTEST" ] || exit 1
"$python" -I -B "$package/run_ops1b.py" accept-client --bitcoind "$core" --mapping "$mapping" --session-dir "$session"

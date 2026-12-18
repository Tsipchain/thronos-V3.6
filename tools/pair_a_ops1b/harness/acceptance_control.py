"""Interactive, disposable-only approval gate. No stdin or environment bypass."""
import hashlib
import json
import os

FORBIDDEN = {"walletpassphrase", "walletpassphrasechange", "walletlock", "encryptwallet",
             "importprivkey", "importwallet", "dumpprivkey", "sendmany", "send"}
MANUAL = {"createwallet", "loadwallet", "generatetoaddress", "generateblock", "invalidateblock",
          "getnewaddress", "sendtoaddress", "walletprocesspsbt", "finalizepsbt", "sendrawtransaction",
          "operator-approval", "authority-grant", "breaker-transition"}


def confirm(operation, arguments, summary=""):
    if operation in FORBIDDEN:
        raise RuntimeError("wallet operation forbidden")
    if operation not in MANUAL:
        return
    raw = json.dumps(arguments, sort_keys=True, separators=(",", ":"), default=str).encode()
    token = hashlib.sha256(operation.encode() + b"\n" + raw).hexdigest()[:16]
    phrase = "APPROVE REGTEST " + operation + " " + token
    # Worker stdin carries a private local job. Never read approval from it.
    inp, out = ("CONIN$", "CONOUT$") if os.name == "nt" else ("/dev/tty", "/dev/tty")
    try:
        with open(inp, "r", encoding="utf-8") as reader, open(out, "w", encoding="utf-8") as writer:
            writer.write("Disposable Regtest action: " + operation + " " + summary + "\nType exactly: " + phrase + "\n")
            writer.flush()
            answer = reader.readline().rstrip("\r\n")
    except OSError as exc:
        raise RuntimeError("interactive terminal required") from exc
    if answer != phrase:
        raise RuntimeError("operator declined")

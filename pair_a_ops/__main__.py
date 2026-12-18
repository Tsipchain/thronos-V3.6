"""Operational entry points. Configuration is read from an ACL protected local file."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

from thronos_regtest_settlement.security import ContractError, strict_json
from .health import inspect, witness_preflight
from .locking import process_lock


def emit(value):
    print(json.dumps(value, sort_keys=True, separators=(",", ":")), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("status", "local-preflight", "monitor", "witness"))
    parser.add_argument("--config", required=True)
    parser.add_argument("--role", choices=("signer", "witness"), required=True)
    args = parser.parse_args(argv)
    try:
        for name in ("EARN_BTC_EXTERNAL_CASHOUT_ENABLED", "EARN_BTC_AUTOMATIC_PAYOUT_ENABLED",
                     "BTC_DEPOSIT_DELIVERY_ENABLED", "CREDIT_ENABLED"):
            if os.environ.get(name, "0").strip().lower() not in ("0", "false", "no", ""):
                raise ContractError("PRODUCTION_FLAGS_MUST_BE_DISABLED", "financial flag enabled")
        cfg = strict_json(Path(args.config).read_bytes())
        if args.operation == "status":
            emit({"ok": True, **inspect(cfg, args.role)})
            return 0
        if args.operation == "local-preflight":
            if args.role != "signer":
                raise ContractError("ROLE_INVALID", "invalid service role")
            from contextlib import closing
            from .health import check_chain, check_pending, readonly
            from .peer import local_checkpoint
            from thronos_regtest_settlement.workflow import make_registry, validate_signer_wallet_identity
            cp = local_checkpoint(cfg)
            validate_signer_wallet_identity(cfg)
            with closing(readonly(cfg["journal_file"])) as db:
                pending = check_pending(db, cfg, make_registry(cfg), cp)
            emit({"ok": True, "role": "signer", "sequence": cp["sequence"],
                  "pending": pending, **check_chain(cfg)})
            return 0
        # Locks are held for the lifetime of the process. Lock directory must be
        # provisioned separately with ACLs; never create state on boot.
        with process_lock(cfg["lock_file"]):
            if args.operation == "witness":
                if args.role != "witness":
                    raise ContractError("ROLE_INVALID", "invalid service role")
                witness_preflight(cfg)
                from thronos_regtest_settlement.witness import build_witness_server
                from .transport import restrict_reader
                pin = cfg["ops_reader_cert_sha256"]
                import re
                if not isinstance(pin, str) or not re.fullmatch("[0-9a-f]{64}", pin):
                    raise ContractError("READER_PIN_INVALID", "invalid reader pin")
                server = build_witness_server(database=cfg["witness_database"], **cfg["witness_server"])
                restrict_reader(server, cfg["witness_database"], pin)
                server.handle_error = lambda *args: None
                try:
                    server.serve_forever()
                finally:
                    server.server_close()
            else:
                # Stay observable during dependency outages. No recovery writes
                # or authorization are performed by this loop.
                if args.role == "signer":
                    from .peer import start_peer
                    start_peer(cfg)
                while True:
                    try:
                        emit({"ok": True, **inspect(cfg, args.role)})
                    except Exception as exc:
                        code = exc.code if isinstance(exc, ContractError) else "CHECK_FAILED"
                        emit({"ok": False, "code": code})
                    time.sleep(60)
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        # Never include exception text, paths, RPC errors, URLs or credentials.
        code = exc.code if isinstance(exc, ContractError) else "CHECK_FAILED"
        emit({"ok": False, "code": code})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

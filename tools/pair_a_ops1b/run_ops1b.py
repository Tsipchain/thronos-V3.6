"""Verify the offline package before loading its operational code."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parent


def verify_package():
    manifest = json.loads((ROOT / "manifest.json").read_bytes())
    if manifest["profile"] != "thronos-pair-a-ops1b-v1":
        raise ValueError("package profile")
    for name, digest in manifest["files"].items():
        p = ROOT / name
        if p.is_symlink() or p.resolve() != p or not p.is_relative_to(ROOT) or not p.is_file():
            raise ValueError("package path")
        if hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            raise ValueError("package digest")
    for p in ROOT.rglob("*.py"):
        if p.relative_to(ROOT).as_posix() not in manifest["files"]:
            raise ValueError("unlisted module")


def main():
    verify_package()
    sys.path.insert(0, str(ROOT))
    p = argparse.ArgumentParser()
    p.add_argument("operation", choices=("service", "describe-systemd", "boot-linux", "wait-peer", "enrollment", "local-core", "status", "verify-reboot", "verify-tip", "accept-host", "accept-client"))
    p.add_argument("--service", choices=("monitor", "witness"))
    p.add_argument("--unit")
    p.add_argument("--config")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--proposed")
    p.add_argument("--approval")
    p.add_argument("--role", choices=("signer", "witness"))
    p.add_argument("--candidate")
    p.add_argument("--before")
    p.add_argument("--after")
    a, rest = p.parse_known_args()
    if a.operation.startswith("accept-"):
        if a.config or a.apply or a.proposed or a.approval:
            raise ValueError("unexpected options")
        sys.argv = ["distributed.py", a.operation.removeprefix("accept-"), *rest]
        runpy.run_path(str(ROOT / "distributed.py"), run_name="__main__")
        return
    if a.operation == "verify-reboot":
        from thronos_regtest_settlement.security import strict_json
        from pair_a_ops.health import verify_reboot
        if not a.before or not a.after:
            raise ValueError("two local reports required")
        print(json.dumps(verify_reboot(strict_json(Path(a.before).read_bytes()),
                                       strict_json(Path(a.after).read_bytes())), sort_keys=True))
        return
    if a.operation == "describe-systemd":
        from pair_a_ops.enrollment_evidence import describe_systemd
        print(json.dumps(describe_systemd(a.unit), sort_keys=True))
        return
    if rest or not a.config:
        raise ValueError("configuration required")
    from thronos_regtest_settlement.security import strict_json
    from pair_a_ops.orchestration import enrollment, boot_linux, peer_ready, wait_until
    from pair_a_ops.health import check_chain
    from pair_a_ops.tip import verify_advance
    if a.operation == "boot-linux" or (a.operation == "service" and os.name != "nt"):
        from pair_a_ops.orchestration import protected_root_file
        protected_root_file(a.config)
    cfg = strict_json(Path(a.config).read_bytes())
    for name in ("EARN_BTC_EXTERNAL_CASHOUT_ENABLED", "EARN_BTC_AUTOMATIC_PAYOUT_ENABLED",
                 "BTC_DEPOSIT_DELIVERY_ENABLED", "CREDIT_ENABLED"):
        if os.environ.get(name, "0").strip().lower() not in ("0", "false", "no", ""):
            raise ValueError("financial flag")
    if a.operation == "boot-linux":
        if not a.apply or not hasattr(os, "geteuid") or os.geteuid() != 0:
            raise ValueError("privileged explicit apply required")
        boot_linux(cfg)
        result = {"ok": True, "state": "dependencies_started"}
    elif a.operation == "enrollment":
        result = enrollment(cfg)
    elif a.operation == "service":
        if (a.service, a.role) not in (("monitor", "signer"), ("witness", "witness")):
            raise ValueError("invalid service role")
        enrollment(cfg)
        from pair_a_ops.__main__ import main as service_main
        raise SystemExit(service_main([a.service, "--config", a.config, "--role", a.role]))
    elif a.operation == "status":
        if not a.role:
            raise ValueError("role required")
        from pair_a_ops.health import redacted_status
        result = redacted_status(cfg, a.role)
    elif a.operation == "local-core":
        from pair_a_ops.orchestration import verify_rpc_policy
        role = enrollment(cfg)["roles"]["windows_core" if os.name == "nt" else "debian_core"]
        verify_rpc_policy(dict(role, _cookie_file=cfg["bitcoin_cookie_file"]), ["-conf=" + role["config_file"]])
        result = {"ok": True, "policy": "read_only"}
    elif a.operation == "wait-peer":
        enrollment(cfg)
        def ready():
            check_chain(cfg)
            return peer_ready(cfg)
        cp = wait_until(ready)
        result = {"ok": True, "sequence": cp["sequence"]}
    else:
        if not a.proposed or not a.approval:
            raise ValueError("candidate and approval required")
        enrollment(cfg)
        from pair_a_ops.peer import JournalPeerClient
        proposed = strict_json(Path(a.proposed).read_bytes())
        approval = strict_json(Path(a.approval).read_bytes())
        result = verify_advance(cfg, proposed, approval, JournalPeerClient(**cfg["journal_peer"]).read_tip())
        if a.candidate:
            # Write a new protected candidate only. Never replace active config or state.
            candidate = dict(cfg)
            candidate["chain_tip"] = {"height": result["height"], "hash": result["hash"]}
            candidate["tip_control"] = dict(cfg["tip_control"],
                anchor_file=str(Path(a.proposed).resolve()), pinned_anchor_hash=proposed["hash"],
                approval_file=str(Path(a.approval).resolve()), pinned_approval_hash=approval["hash"])
            fd = os.open(a.candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(candidate, out, sort_keys=True, indent=2)
                out.write("\n")
                out.flush()
                os.fsync(out.fileno())
    print(json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"ok": False, "code": getattr(exc, "code", "OPS_CHECK_FAILED")}), file=sys.stderr)
        sys.exit(1)

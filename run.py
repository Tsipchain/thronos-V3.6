"""Isolated-mode launcher. Runtime root is supplied by the protected service definition."""
import sys
import hashlib
import json
from pathlib import Path

if len(sys.argv) < 3 or sys.argv[1] != "--runtime-root":
    raise SystemExit(2)
runtime = Path(sys.argv[2])
if not runtime.is_absolute() or not (runtime / "thronos_regtest_settlement" / "__init__.py").is_file():
    raise SystemExit(2)
try:
    pins = json.loads((Path(__file__).resolve().parent / "runtime-pins.json").read_text(encoding="utf-8"))
    for name, expected in pins.items():
        file = runtime / name
        if not file.resolve().is_relative_to(runtime.resolve()) or hashlib.sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError()
except Exception:
    print('{"ok":false,"code":"RUNTIME_PIN_MISMATCH"}', flush=True)
    raise SystemExit(1)
del sys.argv[1:3]
sys.path.insert(0, str(runtime))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pair_a_ops.__main__ import main

raise SystemExit(main())

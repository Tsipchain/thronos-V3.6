Warning: truncated output (original token count: 506694)
... 978198 bytes omitted ...

# server.py  (ThronosChain — Full, unified, quorum-enabled)
# - pledge + secure PDF (AES + QR + stego)
#
# Enable postponed evaluation for type hints used in helper functions.
from __future__ import annotations
#
# --- Imports ---
# - wallet + mining rewards
# - data volume (/app/data)
# - whitelist για free pledges
# - ασφαλές THR send με auth_secret (seed) ανά THR address
# - migration για ήδη υπάρχοντα pledges -> send_seed / send_auth_hash
# - last_block.json για σταθερό viewer/home status
# - recovery flow via steganography
# - Dynamic Difficulty & Halving
# - AI Agent Auto-Registration
# - Token Chart & Network Stats
# - Bitcoin Bridge Watcher & IoT Nodes
# - SHA256d PoW Support
# - Quantum-Secured AI Chat
# - AI Autonomous Driving Service
# - Mempool & 80/10/10 Reward Split (V3.7)
# - Quorum Attestations (BLS/MuSig2 placeholder) + aggregator job (V2.9)
# - AI Knowledge Blocks: ai_block_log.json -> mempool -> ai_knowledge TXs (V4.0)
# - AI Architect & Multi-Model Support (V3.6 Update)
# - Dynamic Fees & Burning (V4.1)
# - Swap / DeFi Interface (V4.2)
# - IoT Parking State (V4.3)
# - Crypto Hunters P2E (V4.4)
# - Real Fiat Gateway (Stripe + Bank Withdrawals) (V5.0)
# - Admin Withdrawal Panel (V5.1)

import os, json, time, hashlib, logging, secrets, random, uuid, zipfile, struct, binascii, tempfile, shutil, sqlite3, base64, hmac
import sys
import threading
import queue
import atexit
from collections import Counter
from decimal import Decimal, ROUND_DOWN
import qrcode
import io
import numpy as np
import wave
from datetime import datetime
from typing import Any, Tuple, Optional
from PIL import Image

try:
    import anthropic
except Exception:
    anthropic = None

import os
import re
import mimetypes
import json
import fcntl
import requests
import redis
from urllib.parse import urlparse
from flask import Flask, request, jsonify, send_from_directory, render_template, render_template_string, url_for, send_file, Response, make_response, redirect

try:
    from flask_cors import CORS
except ImportError:  # Railway ή env χωρίς flask_cors
    # SECURITY: CORS wildcard fallback restricted — Phase 0 hardening
    ALLOWED_ORIGINS = [
        "https://thronoschain.org",
        "https://*.thronoschain.org",
        "https://careerforge-ai.thronoschain.org",
        "https://commerce.thronoschain.org",
        "https://explorer.thronoschain.org",
        "https://api.thronoschain.org",
        "https://builder.thronoschain.org",
        "https://thronosbuilder-production.up.railway.app",
    ]

    def _origin_allowed(origin: str) -> bool:
        """Check if origin matches any allowed pattern."""
        if not origin:
            return False
        import fnmatch
        for pattern in ALLOWED_ORIGINS:
            if fnmatch.fnmatch(origin, pattern):
                return True
        return False

    def CORS(app, *args, **kwargs):
        @app.after_request
        def _cors_headers(response):
            origin = request.headers.get("Origin", "")
            if _origin_allowed(origin):
                response.headers["Access-Control-Allow-Origin"] = origin
                response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-API-Key, X-Internal-Key, X-Admin-Secret, X-Student-Token, X-Teacher-Token"
                response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
                response.headers["Access-Control-Allow-Credentials"] = "true"
            return response
        return app

from werkzeug.middleware.proxy_fix import ProxyFix

# CRITICAL FIX #1: Import secure_filename with fallback
try:
    from werkzeug.utils import secure_filename
except ImportError:
    # Fallback sanitizer if werkzeug doesn't have secure_filename
    def secure_filename(filename):
        """Minimal filename sanitizer - replace non-alphanumeric with underscore"""
        if not filename:
            return "unnamed"
        # Keep extension, sanitize base name
        import re
        name, ext = os.path.splitext(filename)
        name = re.sub(r'[^a-zA-Z0-9_.-]', '_', name)[:100]  # Max 100 chars
        ext = re.sub(r'[^a-zA-Z0-9.]', '', ext)[:10]  # Max 10 chars for extension
        return (name + ext) if name else "unnamed" + ext

from apscheduler.schedulers.background import BackgroundScheduler

# Global list to track all scheduler instances for proper shutdown
_active_schedulers = []

def _shutdown_all_schedulers():
    """Gracefully shutdown all active schedulers to prevent job submission errors during worker exit."""
    for scheduler in _active_schedulers:
        try:
            if scheduler and scheduler.running:
                scheduler.shutdown(wait=False)
                print(f"[SCHEDULER] Scheduler shut down gracefully")
        except Exception as e:
            print(f"[SCHEDULER] Error shutting down scheduler: {e}")
    _active_schedulers.clear()

# Register cleanup on normal Python exit (but not on signals - Gunicorn handles those)
# This prevents "RuntimeError: cannot schedule new futures after shutdown" during graceful exits
atexit.register(_shutdown_all_schedulers)

import os
import json
import uuid
from llm_registry import (
    AI_MODEL_REGISTRY,
    get_model_for_provider,
    get_default_model_for_mode,
    get_provider_status,
    get_default_model,
    list_enabled_model_ids,
    find_model,
    _apply_env_flags,
    discover_openai_models,
    discover_anthropic_models,
    discover_gemini_models,
)
from ai_models_config import base_model_config
# CRITICAL FIX #6: Import compute_model_stats and create_ai_transfer_from_ledger_entry from ai_interaction_ledger
from ai_interaction_ledger import compute_model_stats, create_ai_transfer_from_ledger_entry
from services.l2e_edu import l2e_edu_bp
from services.xrpl_bridge import xrpl_bridge_bp

app = Flask(__name__)
# Allow thronoschain.org (Vercel CDN + Plesk branding site) and all subdomains,
# plus the Railway/Render service URLs and localhost for development.
# Uses wildcard fallback when flask_cors is unavailable.
_CORS_ORIGINS = [
    r"https://.*\.thronoschain\.org",
    r"https://thronoschain\.org",
    # Exact basketball origin for ad inventory and click/impression reports.
    r"https://tranfermarktbasket\.com",
    r"https://www\.tranfermarktbasket\.com",
    r"https://thrchain\.up\.railway\.app",
    r"https://node-2\.up\.railway\.app",
    # ThronosBuild — mobile app build service
    r"https://builder\.thronoschain\.org",
    r"https://thronosbuilder-production\.up\.railway\.app",
    r"https://.*\.onrender\.com",
    r"https://.*\.vercel\.app",
    r"http://localhost(:\d+)?",
    r"http://127\.0\.0\.1(:\d+)?",
]
try:
    CORS(app, origins=_CORS_ORIGINS, supports_credentials=True)
except Exception:
    # SECURITY: Never fall back to allow-all origins — Phase 0 hardening
    CORS(app, origins=_CORS_ORIGINS)

app.register_blueprint(l2e_edu_bp)
app.register_blueprint(xrpl_bridge_bp)

# Background worker infrastructure for async block processing and broadcasting
_BLOCK_PROCESS_QUEUE = queue.Queue(maxsize=100)
_BROADCAST_QUEUE = queue.Queue(maxsize=100)
_BACKGROUND_WORKERS_ACTIVE = True

def _background_block_processor():
    """Process mined blocks asynchronously to avoid 499 timeouts."""
    while _BACKGROUND_WORKERS_ACTIVE:
        try:
            data, submit_time = _BLOCK_PROCESS_QUEUE.get(timeout=1)
            # Push both app context AND test request context so Flask operations work
            with app.app_context():
                with app.test_request_context():
                    _process_mining_submission(data, require_job_id=False)
            logger.info(f"Background block processor: completed block in {time.time() - submit_time:.2f}s")
        except queue.Empty:
            continue
        except Exception as e:
            logger.error(f"Background block processor error: {e}")

def _background_block_broadcaster():
    """Broadcast mined blocks to peers asynchronously to avoid 499 timeouts."""
    while _BACKGROUND_WORKERS_ACTIVE:
        try:
            block = _BROADCAST_QUEUE.get(timeout=1)
            try:
                broadcast_block(block)
            except Exception as e:
                logger.warning(f"Failed to broadcast block: {e}")
        except queue.Empty:
            continue
        except Exception as e:
            logger.error(f"Background block broadcaster error: {e}")

# Start background workers
_block_processor_thread = threading.Thread(target=_background_block_processor, daemon=True)
_block_broadcaster_thread = threading.Thread(target=_background_block_broadcaster, daemon=True)
_block_processor_thread.start()
_block_broadcaster_thread.start()

# Architecture Separation:
# - Pledge System (Phase 1-2): User deposits via Thronos UI + message signing
# - CEX LP Agent: Detects major exchange deposits → Uses native Liquidity Pool
# - Stellar Bridge: Optional background liquidity management for LP reserves

_bridge_coordinator = None
_cex_lp_agent = None
_stellar_coordinator = None  # Optional background liquidity management
_pythia_manager = None  # Pytheia AI Node Manager
_legacy_manager = None  # Digital Legacy System
_will_manager = None  # Smart Contract Will System
_distribution_manager = None  # Multi-Sig Distribution System
_pool_manager = None  # Charity Pool & Redistribution System


def _initialize_phase3_and_4():
    """Initialize CEX LP Agent, Stellar, Pythia, and Digital Legacy after logger is ready"""
    global _bridge_coordinator, _cex_lp_agent, _stellar_coordinator, _pythia_manager, _legacy_manager, _will_manager, _distribution_manager, _pool_manager
    logger = logging.getLogger("thronos")

    # Initialize Native Bridge with Liquidity Pools
    try:
        from bridge_coordinator import BridgeCoordinator
        _bridge_coordinator = BridgeCoordinator()
        logger.info("✅ Native Bridge Coordinator (Liquidity Pools) initialized")
    except ImportError:
        _bridge_coordinator = None
        print("[Bridge] BridgeCoordinator not available")
    except Exception as e:
        _bridge_coordinator = None
        logger.error(f"Failed to initialize BridgeCoordinator: {e}")

    # Initialize CEX LP Agent (uses Liquidity Pool for conversions)
    try:
        from cex_lp_agent import initialize_cex_lp_agent, start_cex_lp_agent
        _cex_lp_agent = initialize_cex_lp_agent(_bridge_coordinator)
        start_cex_lp_agent()
        logger.info("✅ CEX LP Agent initialized (detects deposits → Liquidity Pool)")
    except ImportError:
        _cex_lp_agent = None
        print("[CEX] CEX LP Agent not available")
    except Exception as e:
        _cex_lp_agent = None
        logger.error(f"Failed to initialize CEX LP Agent: {e}")

    # Optional: Stellar Bridge for background LP liquidity management
    try:
        from stellar_bridge_coordinator import initialize_coordinator
        _stellar_coordinator = initialize_coordinator()
        _stellar_coordinator.start_worker()
        logger.info("✅ Stellar Bridge (background LP liquidity management) started")
    except ImportError:
        _stellar_coordinator = None
        print("[Stellar] Stellar Bridge not available (optional)")
    except Exception as e:
        _stellar_coordinator = None
        logger.warning(f"Stellar Bridge not initialized (optional): {e}")

    # Initialize Pythia AI Node Manager (system monitoring + AMM management)
    try:
        from pythia_node_manager import PythiaNodeManager
        _pythia_manager = PythiaNodeManager()
        logger.info("✅ Pythia AI Node Manager initialized (monitoring + AMM management)")
    except ImportError:
        _pythia_manager = None
        print("[Pythia] Pythia Node Manager not available")
    except Exception as e:
        _pythia_manager = None
        logger.error(f"Failed to initialize Pythia Node Manager: {e}")

    # Initialize Digital Legacy System (inheritance & asset management)
    try:
        from digital_legacy_manager import initialize_digital_legacy
        _legacy_manager = initialize_digital_legacy()
        logger.info("🏛️ Digital Legacy System initialized (inheritance management)")
    except ImportError:
        _legacy_manager = None
        print("[Legacy] Digital Legacy System not available")
    except Exception as e:
        _legacy_manager = None
        logger.error(f"Failed to initialize Digital Legacy: {e}")

    # Initialize Smart Contract Will System (NFT-based wills)
    try:
        from digital_will_smart_contract import initialize_will_manager
        _will_manager = initialize_will_manager()
        logger.info("🔐 Smart Contract Will System initialized (NFT wills with steganography)")
    except ImportError:
        _will_manager = None
        print("[Will] Smart Contract Will System not available")
    except Exception as e:
        _will_manager = None
        logger.error(f"Failed to initialize Smart Contract Will: {e}")

    # Initialize Multi-Sig Distribution System
    try:
        from digital_distribution_manager import initialize_distribution_manager
        _distribution_manager = initialize_distribution_manager()
        logger.info("🔑 Multi-Sig Distribution Manager initialized (asset release & audit trail)")
    except ImportError:
        _distribution_manager = None
        print("[Distribution] Distribution System not available")
    except Exception as e:
        _distribution_manager = None
        logger.error(f"Failed to initialize Distribution Manager: {e}")

    # Initialize Charity Pool & Redistribution System
    try:
        from digital_pool_redistribution import initialize_pool_manager
        _pool_manager = initialize_pool_manager()
        logger.info("🌍 Charity Pool Manager initialized (unclaimed assets → schools, housing, charity)")
    except ImportError:
        _pool_manager = None
        print("[Pool] Charity Pool System not available")
    except Exception as e:
        _pool_manager = None
        logger.error(f"Failed to initialize Charity Pool: {e}")


def _reset_daily_pool_volumes():
    """Reset 24h pool volumes at midnight UTC"""
    logger = logging.getLogger("thronos")
    try:
        pools = load_pools()
        for pool in pools:
            pool["volume_24h"] = 0.0
            pool["fees_collected"] = 0.0
        save_pools(pools)
        logger.info("✅ Daily pool volumes reset")
    except Exception as e:
        logger.error(f"Error resetting daily volumes: {e}")


def _shutdown_background_workers():
    """Gracefully shutdown background workers."""
    global _BACKGROUND_WORKERS_ACTIVE
    _BACKGROUND_WORKERS_ACTIVE = False
    _block_processor_thread.join(timeout=5)
    _block_broadcaster_thread.join(timeout=5)

    # Shutdown Stellar Bridge
    try:
        if _stellar_coordinator:
            _stellar_coordinator.stop_worker()
            _log = logging.getLogger("thronos")
            _log.info("Stellar Bridge worker stopped")
    except Exception as e:
        _log = logging.getLogger("thronos")
        _log.error(f"Error stopping Stellar Bridge: {e}")

    # Shutdown CEX LP Agent
    try:
        if _cex_lp_agent:
            _cex_lp_agent.stop()
            _log = logging.getLogger("thronos")
            _log.info("CEX LP Agent stopped")
    except Exception as e:
        _log = logging.getLogger("thronos")
        _log.error(f"Error stopping CEX Agent: {e}")

atexit.register(_shutdown_background_workers)

# absolute path to /public folder next to server.py
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")


def _redir(target: str):
    qs = request.query_string.decode("utf-8")
    if qs:
        sep = "&" if "?" in target else "?"
        target = f"{target}{sep}{qs}"
    return redirect(target, code=307)


def _strip_nested(rest: str) -> str:
    rest = (rest or "").lstrip("/")

    while rest.startswith("api/v1/read/"):
        rest = rest[len("api/v1/read/"):]
    while rest.startswith("api/v1/write/"):
        rest = rest[len("api/v1/write/"):]
    if rest.startswith("api/v1/music/"):
        rest = "api/music/" + rest[len("api/v1/music/"):]

    if not rest.startswith("api/"):
        rest = "api/" + rest

    return rest


@app.route("/api/v1/read/<path:rest>", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
def compat_v1_read(rest):
    fixed = _strip_nested(rest)
    return _redir("/" + fixed)


@app.route("/api/v1/write/<path:rest>", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
def compat_v1_write(rest):
    fixed = _strip_nested(rest)
    return _redir("/" + fixed)


def _dispatch_internal(target_path: str):
    environ = request.environ.copy()
    environ["PATH_INFO"] = target_path
    environ["SCRIPT_NAME"] = ""
    return Response.from_app(app.wsgi_app, environ)


@app.route("/api/v1/read/api/<path:rest>", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
def compat_v1_read_api(rest):
    fixed = _strip_nested(f"api/{rest}")
    return _dispatch_internal("/" + fixed)


@app.route("/api/v1/write/api/<path:rest>", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
def compat_v1_write_api(rest):
    fixed = _strip_nested(f"api/{rest}")
    return _dispatch_internal("/" + fixed)


@app.route("/api/v1/music/<path:rest>", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
def compat_v1_music(rest):
    rest = (rest or "").lstrip("/")
    return _redir("/api/music/" + rest)


def _send_public_json(filename: str):
    """
    Serve JSON files from /public with strong no-cache headers
    so Node3 always fetches the latest mapping.
    """
    if not os.path.exists(os.path.join(PUBLIC_DIR, filename)):
        return jsonify({
            "ok": False,
            "error": f"Missing public file: {filename}",
            "hint": "Ensure it exists under /public and is deployed to Railway."
        }), 404

    resp = make_response(send_from_directory(PUBLIC_DIR, filename, mimetype="application/json"))
    # no-store so browser / CDN does not keep old versions
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


# Legacy route (keep /vercel.json for backward compatibility)
@app.get("/vercel.json")
def node3_manifest_legacy():
    return _send_public_json("vercel.json")


# Clear route name
@app.get("/node3_manifest.json")
def node3_manifest_v2():
    return _send_public_json("node3_manifest.json")

# FIX 9: Redirect old SESSIONS_DIR to volume-backed AI_SESSIONS_DIR (defined later at line 550)
# This ensures all sessions persist across deployments


@app.route('/chat_sessions', methods=['GET'])
def chat_sessions():
    try:
        sessions = []
        for filename in os.listdir(SESSIONS_DIR):
            if filename.endswith(".json"):
                sessions.append(filename.replace(".json", ""))
        return jsonify({"sessions": sessions})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/send_message', methods=['POST'])
def send_message():
    data = request.json
    session_id = data.get("session_id", str(uuid.uuid4()))
    user_message = data.get("message", "")
    provider = data.get("provider", "gpt")
    mode = data.get("mode", "chat")
    credits = int(data.get("credits", 0))

    session_file = os.path.join(SESSIONS_DIR, f"{session_id}.json")

    try:
        if not os.path.exists(session_file):
            with open(session_file, "w") as f:
                json.dump({"messages": []}, f)

        with open(session_file, "r") as f:
            session_data = json.load(f)

        session_data["messages"].append({"role": "user", "content": user_message})

        model = get_model_for_provider(provider, mode) or get_default_model_for_mode(mode)
        if not model:
            return jsonify({"error": "No model available for this provider/mode."}), 400

        ai_response = f"Simulated response from {model} to: {user_message}"  # Placeholder
        session_data["messages"].append({"role": "assistant", "content": ai_response})

        with open(session_file, "w") as f:
            json.dump(session_data, f)

        return jsonify({
            "session_id": session_id,
            "messages": session_data["messages"],
            "model": model
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/load_history/<session_id>', methods=['GET'])
def load_history(session_id):
    session_file = os.path.join(SESSIONS_DIR, f"{session_id}.json")
    if not os.path.exists(session_file):
        return jsonify({"messages": []})
    try:
        with open(session_file, "r") as f:
            session_data = json.load(f)
        return jsonify({"messages": session_data.get("messages", [])})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/static/<path:filename>', methods=['GET'])
def serve_static(filename):
    return send_from_directory(os.path.join(BASE_DIR, "static"), filename)

## ----------------------------------------
# Optional EVM / DEX routes (wallet, swaps, liquidity)
# ----------------------------------------
try:
    # από το thronos-V3.6: όλα τα wallet / swaps / pools κλπ.
    from evm_api_v3 import register_evm_routes
except ImportError:
    register_evm_routes = None

try:
    from evm_api_v3 import register_evm_routes
except ImportError:
    register_evm_routes = None

try:
    from legacy_api import register_legacy_routes
except ImportError:
    register_legacy_routes = None

try:
    from dormant_asset_api import register_dormant_asset_routes
except ImportError:
    register_dormant_asset_routes = None

try:
    from own_api_v1 import register_own_routes
except ImportError:
    register_own_routes = None

# Register own routes (doesn't need DATA_DIR)
if register_own_routes is not None:
    register_own_routes(app)

# Note: EVM route registration happens later after DATA_DIR and other variables are defined

# Optional Phantom + quorum imports - τυλιγμένα σε try ώστε να bootάρει το app
try:
    from phantom_gateway_mainnet import get_btc_txns
    from secure_pledge_embed import create_secure_pdf_contract
    from phantom_decode import decode_payload_from_image
    from quorum_crypto import aggregate as qc_aggregate, verify as qc_verify
except ImportError as e:
    print("CRITICAL IMPORT ERROR:", e)

    # Fallback mocks για να μη τρώμε 500άρια στο boot
    def get_btc_txns(addr, txid):
        return []

    def create_secure_pdf_contract(*args, **kwargs):
        # placeholder όταν λείπει το πραγματικό module
        return "error.pdf"

    def decode_payload_from_image(*args, **kwargs):
        return None

    def qc_aggregate(*args, **kwargs):
        return None

    def qc_verify(*args, **kwargs):
        return False

from llm_registry import AI_MODEL_REGISTRY, get_default_model_for_mode
from ai_agent_service import ThronosAI, call_llm, _resolve_model

# Optional Phantom + quorum imports - wrapped in try so app still boots if missing
from llm_registry import AI_MODEL_REGISTRY, get_default_model_for_mode
from ai_agent_service import ThronosAI, call_llm, _resolve_model

try:
    from phantom_gateway_mainnet import get_btc_txns
    from secure_pledge_embed import create_secure_pdf_contract
    from phantom_decode import decode_payload_from_image
    from quorum_crypto import aggregate as qc_aggregate, verify as qc_verify
except ImportError as e:
    # Log but do not crash the node – fall back to no-op implementations
    print("CRITICAL IMPORT ERROR:", e)

    def get_btc_txns(addr, txid):
        return []

    def create_secure_pdf_contract(*args, **kwargs):
        # placeholder filename so the rest of the flow can continue
        return "error.pdf"

    def decode_payload_from_image(*args, **kwargs):
        return None

    def qc_aggregate(*args, **kwargs):
        return None

    def qc_verify(*args, **kwargs):
        return False



import traceback
import traceback as _traceback

# ─── CONFIG ────────────────────────────────────────


app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

# ─── TEMPLATE CONTEXT PROCESSOR ────────────────────────────────────────────
@app.context_processor
def inject_build_id():
    """PR-5a: Inject build_id for cache-busting static assets"""
    # Compute build_id from git commit + file mtime
    git_commit = "unknown"
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
            cwd=os.path.dirname(os.path.abspath(__file__))
        )
        if result.returncode == 0:
            git_commit = result.stdout.strip()
    except Exception:
        pass

    build_time = os.path.getmtime(__file__) if os.path.exists(__file__) else None
    build_id = f"{git_commit}"
    if build_time:
        build_id += f"-{int(build_time)}"

    default_origin = request.host_url.rstrip("/") if request else ""
    node1_rpc_url = os.getenv("NODE1_RPC_URL", default_origin)
    node2_rpc_url = os.getenv("NODE2_RPC_URL", node1_rpc_url)

    return dict(
        build_id=build_id,
        node1_rpc_url=node1_rpc_url,
        node2_rpc_url=node2_rpc_url,
        node_role=NODE_ROLE,
        master_public_url=MASTER_PUBLIC_URL,
        read_node_url=READ_NODE_URL,
        public_url=PUBLIC_URL,
        media_url=MEDIA_URL,
        asset_cdn_base=ASSET_CDN_BASE,
        music_modal_enabled=MUSIC_MODAL_ENABLED,
    )


def _replica_sync_pending() -> bool:
    if NODE_ROLE != "replica":
        return False
    last_block = load_json(LAST_BLOCK_FILE, {})
    block_hash = last_block.get("block_hash")
    height = last_block.get("height")
    chain = load_json(CHAIN_FILE, [])
    if block_hash:
        return False
    if height not in (None, -1):
        return False
    return not bool(chain)


@app.before_request
def replica_sync_guard():
    if NODE_ROLE != "replica":
        return None
    if not request.path.startswith("/api/"):
        return None
    if request.method.upper() != "GET":
        return None
    if not _replica_sync_pending():
        return None
    return jsonify({"status": "syncing", "progress": 99}), 200

# ─── API ERROR HANDLERS ────────────────────────────────────────────────
def _api_error_response(status_code: int, message: str):
    # Return JSON for API paths and for any request that sent/expects JSON
    if (request.path.startswith("/api/")
        or request.is_json
        or "application/json" in (request.headers.get("Accept") or "")
        or request.path in ("/pledge_submit", "/send_thr")):
        return jsonify({"ok": False, "error": message, "status": status_code}), status_code
    return None


@app.errorhandler(404)
def handle_404(error):
    resp = _api_error_response(404, "not_found")
    if resp:
        return resp
    return error


@app.errorhandler(405)
def handle_405(error):
    resp = _api_error_response(405, "method_not_allowed")
    if resp:
        return resp
    return error


@app.errorhandler(500)
def handle_500(error):
    resp = _api_error_response(500, "server_error")
    if resp:
        return resp
    return error

# ─── EVM INTEGRATION ────────────────────────────────────────────────────


BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

# Unified API contract
API_BASE_PREFIX = os.getenv("API_BASE_PREFIX", "/api")
APP_VERSION     = os.getenv("APP_VERSION", "v3.6")
APP_BUILD_TIME  = os.getenv("BUILD_TIME", os.getenv("RENDER_GIT_COMMIT_TIME", ""))
APP_GIT_SHA     = (
    os.getenv("RAILWAY_GIT_COMMIT_SHA")
    or os.getenv("RENDER_GIT_COMMIT")
    or os.getenv("SOURCE_COMMIT")
    or "unknown"
)

# Build fingerprint for production verification
def _get_git_commit_short():
    """Get short git SHA from repo if available."""
    try:
        import subprocess
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            timeout=1
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except:
        pass
    return APP_GIT_SHA[:7] if APP_GIT_SHA and APP_GIT_SHA != "unknown" else "unknown"

GIT_COMMIT_SHORT = _get_git_commit_short()
BUILD_TIMESTAMP = str(int(time.time()))
BUILD_ID = f"{GIT_COMMIT_SHORT}-{BUILD_TIMESTAMP}"

AI_LOG_API_KEY = os.getenv("AI_LOG_API_KEY", os.getenv("ADMIN_SECRET", "CHANGE_ME_NOW"))

DATA_DIR = os.getenv("MUSIC_VOLUME", os.getenv("DATA_DIR", os.path.join(BASE_DIR, "data")))
os.makedirs(DATA_DIR, exist_ok=True)

# Unified media root (persists on Railway volume)
MEDIA_ROOT = os.path.join(DATA_DIR, "media")
MEDIA_DIR = MEDIA_ROOT
TOKEN_LOGOS_DIR = os.path.join(MEDIA_ROOT, "token_logos")
NFT_IMAGES_DIR = os.path.join(MEDIA_ROOT, "nft_images")
TRACKS_DIR = os.path.join(MEDIA_ROOT, "tracks")
COVERS_DIR = os.path.join(MEDIA_ROOT, "covers")
COURSE_MEDIA_DIR = os.path.join(MEDIA_ROOT, "courses")
COURSE_COVERS_DIR = os.path.join(COURSE_MEDIA_DIR, "covers")
COURSE_FILES_DIR = os.path.join(COURSE_MEDIA_DIR, "files")
MUSIC_AUDIO_DIR = os.path.join(MEDIA_DIR, "music_audio")
MUSIC_COVER_DIR = os.path.join(MEDIA_DIR, "music_covers")
L2E_ENROLLMENTS_FILE = os.path.join(DATA_DIR, "l2e_enrollments.json")
L2E_LIVE_SESSIONS_FILE = os.path.join(DATA_DIR, "l2e_live_sessions.json")

for _dir in [MEDIA_DIR, TOKEN_LOGOS_DIR, NFT_IMAGES_DIR, COURSE_MEDIA_DIR,
             TRACKS_DIR, COVERS_DIR, COURSE_COVERS_DIR, COURSE_FILES_DIR, MUSIC_AUDIO_DIR, MUSIC_COVER_DIR]:
    os.makedirs(_dir, exist_ok=True)

# Helper function to strip surrounding quotes from environment variables
# Fixes issue where Railway/Docker env vars are set as NODE_ROLE="master" (with quotes)
# MUST be defined before any usage below
def _strip_env_quotes(value: str) -> str:
    """Strip surrounding single or double quotes from environment variable values."""
    if value and len(value) >= 2:
        if (value[0] == '"' and value[-1] == '"') or (value[0] == "'" and value[-1] == "'"):
            return value[1:-1]
    return value

# AI provider/model caches
MODEL_CATALOG: dict = {}
MODEL_CATALOG_LAST_REFRESH = 0.0
MODEL_REFRESH_INTERVAL_SECONDS = float(_strip_env_quotes(os.getenv("MODEL_REFRESH_INTERVAL_SECONDS", str(30 * 24 * 3600))))
PROVIDER_HEALTH_CACHE: dict = {}
PROVIDER_HEALTH_TTL = 300  # seconds

# Lightweight caches for hot endpoints
MINING_INFO_CACHE: dict = {"ts": 0.0, "data": None}
LAST_HASH_CACHE: dict = {"ts": 0.0, "data": None}
HEALTH_CACHE: dict = {"ts": 0.0, "data": None}
MEMPOOL_COUNT_CACHE: dict = {"ts": 0.0, "count": 0}
BALANCE_CACHE: dict = {}
BALANCE_CACHE_TTL = float(_strip_env_quotes(os.getenv("BALANCE_CACHE_TTL_SECONDS", "10")))
TOKEN_PRICE_CACHE: dict = {}  # {symbol: {"ts": timestamp, "price": float, "pools_hash": str}}
TOKEN_PRICE_CACHE_TTL = float(_strip_env_quotes(os.getenv("TOKEN_PRICE_CACHE_TTL_SECONDS", "30")))  # Cache prices for 30 seconds
WALLET_DATA_CACHE: dict = {}  # {wallet_addr: {"ts": timestamp, "data": dict, "tip_hash": str}}
WALLET_DATA_CACHE_TTL = float(_strip_env_quotes(os.getenv("WALLET_DATA_CACHE_TTL_SECONDS", "10")))  # Cache wallet data for 10 seconds
LAST_BLOCK_SNAPSHOT: dict = {}
MINING_LAST_HASH_CACHE: dict = {"ts": 0.0, "data": None}
CHAIN_META = {"height": 0, "last_hash": "0" * 64, "last_block": None}

def set_chain_meta(height, last_hash, last_block):
    CHAIN_META["height"] = height if height is not None else 0
    CHAIN_META["last_hash"] = last_hash or "0" * 64
    CHAIN_META["last_block"] = last_block

# ─── PR-182: Multi-Node Role Configuration ────────────────────────────────
# Node role: "master" or "replica"
NODE_ROLE = _strip_env_quotes(os.getenv("NODE_ROLE", "master")).lower()
# Read-only mode for replica nodes
READ_ONLY = _strip_env_quotes(os.getenv("READ_ONLY", "0" if NODE_ROLE == "master" else "1")) == "1"
# Leader flag for consensus
IS_LEADER = _strip_env_quotes(os.getenv("IS_LEADER", "1" if NODE_ROLE == "master" else "0")) == "1"
# Scheduler enabled flag
SCHEDULER_ENABLED = _strip_env_quotes(os.getenv("SCHEDULER_ENABLED", "1")) == "1"
# AI mode: "production" (user-facing) or "worker" (background tasks)
THRONOS_AI_MODE = _strip_env_quotes(os.getenv("THRONOS_AI_MODE", "production" if NODE_ROLE == "master" else "worker")).lower()
MINING_WHITELIST_ONLY = _strip_env_quotes(os.getenv("MINING_WHITELIST_ONLY", "0")).lower() in ("1", "true", "yes")
MINING_WATCHDOG_WINDOW_SECONDS = int(_strip_env_quotes(os.getenv("MINING_WATCHDOG_WINDOW_SECONDS", "60")))
MINING_WATCHDOG_MAX_INVALID = int(_strip_env_quotes(os.getenv("MINING_WATCHDOG_MAX_INVALID", "12")))
MINING_WATCHDOG_MAX_REQUESTS = int(_strip_env_quotes(os.getenv("MINING_WATCHDOG_MAX_REQUESTS", "60")))
MINING_WATCHDOG_BAN_SECONDS = int(_strip_env_quotes(os.getenv("MINING_WATCHDOG_BAN_SECONDS", "300")))
HEARTBEAT_ENABLED = _strip_env_quotes(os.getenv("HEARTBEAT_ENABLED", "1")).lower() in ("1", "true", "yes")
HEARTBEAT_LOG_ERRORS = _strip_env_quotes(os.getenv("HEARTBEAT_LOG_ERRORS", "0")).lower() in ("1", "true", "yes")
MUSIC_MODAL_ENABLED = _strip_env_quotes(os.getenv("MUSIC_MODAL_ENABLED", "1")).lower() in ("1", "true", "yes")

_bootstrap_logger = logging.getLogger("thronos")

if NODE_ROLE == "replica" and not READ_ONLY:
    _bootstrap_logger.warning("[CONFIG] Forcing READ_ONLY=1 on replica node")
    READ_ONLY = True

if NODE_ROLE not in ("master", "ai_core") and SCHEDULER_ENABLED:
    _bootstrap_logger.warning("[CONFIG] Disabling SCHEDULER_ENABLED on non-master/non-ai-core node")
    SCHEDULER_ENABLED = False

# Improved fallback logic for MASTER_INTERNAL_URL
# Priority: MASTER_URL > MASTER_NODE_URL > RAILWAY_PUBLIC_DOMAIN with https > localhost:5000
_railway_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
_default_master_url = f"https://{_railway_domain}" if _railway_domain else "http://localhost:5000"
MASTER_INTERNAL_URL = os.getenv("MASTER_URL", os.getenv("MASTER_NODE_URL", _default_master_url))

# Warn if using localhost in production
if "localhost" in MASTER_INTERNAL_URL.lower() or "127.0.0.1" in MASTER_INTERNAL_URL:
    print(
        f"[CONFIG] WARNING: MASTER_INTERNAL_URL is set to localhost ({MASTER_INTERNAL_URL}). "
        "This may cause issues with media URLs and cross-node communication. "
        "Set MASTER_NODE_URL or MASTER_URL environment variable to the public Railway domain."
    )

MASTER_PUBLIC_URL = os.getenv("MASTER_PUBLIC_URL", MASTER_INTERNAL_URL)
READ_NODE_URL = os.getenv("READ_NODE_URL", MASTER_PUBLIC_URL)
PUBLIC_URL = os.getenv("PUBLIC_URL", "")
MEDIA_URL = os.getenv("MEDIA_URL", MASTER_PUBLIC_URL)
LEADER_URL = os.getenv("LEADER_URL", MASTER_INTERNAL_URL)
MINING_RPC_REPLICA = os.getenv("MINING_RPC_REPLICA", "").strip()
# Replica external URL - used for heartbeat registration (e.g., Railway URL)
REPLICA_EXTERNAL_URL = os.getenv("PUBLIC_URL", os.getenv("REPLICA_EXTERNAL_URL", os.getenv("RAILWAY_PUBLIC_DOMAIN", "")))

# Admin secret for cross-node API calls
ADMIN_SECRET = os.getenv("ADMIN_SECRET", "")

# EDU quiz identity secret — signs student/teacher tokens for server-side auth
EDU_QUIZ_SECRET = os.getenv("EDU_QUIZ_SECRET", "")

EDU_TOKEN_STATE_FILE = os.path.join(DATA_DIR, "edu_token_state.json")
EDU_WALLET_CHALLENGES_FILE = os.path.join(DATA_DIR, "edu_wallet_challenges.json")


def _load_edu_token_state():
    return load_json(EDU_TOKEN_STATE_FILE, {"nonces": {}, "revoked": []})


def _save_edu_token_state(state):
    save_json(EDU_TOKEN_STATE_FILE, state)


def _load_wallet_challenges():
    return load_json(EDU_WALLET_CHALLENGES_FILE, {})


def _save_wallet_challenges(data):
    save_json(EDU_WALLET_CHALLENGES_FILE, data)


def _cleanup_expired_nonces():
    state = _load_edu_token_state()
    now = time.time()
    nonces = state.get("nonces", {})
    revoked = set(state.get("revoked", []))
    expired = [k for k, exp in nonces.items() if now > float(exp)]
    for k in expired:
        nonces.pop(k, None)
        revoked.discard(k)
    state["nonces"] = nonces
    state["revoked"] = list(revoked)
    _save_edu_token_state(state)


def _consume_edu_token_nonce(nonce):
    state = _load_edu_token_state()
    if nonce not in state.get("nonces", {}):
        return False
    state["nonces"].pop(nonce, None)
    _save_edu_token_state(state)
    return True

# Asset CDN base for public URLs (used for token/NFT images)
ASSET_CDN_BASE = os.getenv("ASSET_CDN_BASE", "https://thrchain.vercel.app").rstrip("/")

# AI Core configuration (for future Node 4)
AI_CORE_URL = os.getenv("AI_CORE_URL", "").strip()

# Chain enable flag - AI core nodes don't need chain functionality
ENABLE_CHAIN = _strip_env_quotes(os.getenv("ENABLE_CHAIN", "1")) == "1"

# ─── BOOTSTRAP / SERVICE DISCOVERY CONSTANTS ──────────────────────────────
_BOOTSTRAP_PRIMARY   = os.getenv("BOOTSTRAP_PRIMARY",   "https://api.thronoschain.org")
_BOOTSTRAP_READONLY  = os.getenv("BOOTSTRAP_READONLY",  "https://node2.thronoschain.org")
_BOOTSTRAP_EXPLORER  = os.getenv("BOOTSTRAP_EXPLORER",  "https://explorer.thronoschain.org")
_BOOTSTRAP_VERIFYID  = os.getenv("BOOTSTRAP_VERIFYID",  "https://verifyid.thronoschain.org")
_BOOTSTRAP_VERIFYID_API = os.getenv("BOOTSTRAP_VERIFYID_API", "https://api.thronoschain.org/api/verifyid")
_BOOTSTRAP_AI_CORE   = os.getenv("BOOTSTRAP_AI_CORE",   "https://ai.thronoschain.org")
_BOOTSTRAP_SENTINEL  = os.getenv("BOOTSTRAP_SENTINEL",  "https://sentinel.thronoschain.org")
_BOOTSTRAP_BTC_API   = os.getenv("BOOTSTRAP_BTC_API",   "https://btc-api.thronoschain.org")
_BOOTSTRAP_BUILDER   = os.getenv("BOOTSTRAP_BUILDER",   "https://builder.thronoschain.org")
_BOOTSTRAP_MAP_FILE = os.path.join(DATA_DIR, "subdomain_service_map.json")


def _bootstrap_service_map() -> dict:
    defaults = {
        "api": _BOOTSTRAP_PRIMARY,
        "ro_api": _BOOTSTRAP_READONLY,
        "verifyid": _BOOTSTRAP_VERIFYID,
        "verifyid_api": _BOOTSTRAP_VERIFYID_API,
        "ai": _BOOTSTRAP_AI_CORE,
        "explorer": _BOOTSTRAP_EXPLORER,
        "sentinel": _BOOTSTRAP_SENTINEL,
        "btc_api": _BOOTSTRAP_BTC_API,
        "builder": _BOOTSTRAP_BUILDER,
    }
    custom = load_json(_BOOTSTRAP_MAP_FILE, {})
    if isinstance(custom, dict):
        for k in list(defaults.keys()):
            v = custom.get(k)
            if isinstance(v, str) and v.strip():
                defaults[k] = v.strip().rstrip("/")
    return defaults

# Redis cache configuration (optional)
REDIS_CACHE_ENABLED = _strip_env_quotes(os.getenv("REDIS_CACHE_ENABLED", "1")).lower() in ("1", "true", "yes")
REDIS_URL = os.getenv("REDIS_URL", "").strip()
REDIS_HOST = os.getenv("REDIS_HOST", "").strip()
REDIS_PORT = int(_strip_env_quotes(os.getenv("REDIS_PORT", "6379")))
REDIS_DB = int(_strip_env_quotes(os.getenv("REDIS_DB", "0")))
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", "").strip()

# ─── Role-based helper functions ────────────────────────────────────────────
def is_master() -> bool:
    """Check if current node is master"""
    return NODE_ROLE == "master"

def is_replica() -> bool:
    """Check if current node is replica"""
    return NODE_ROLE == "replica"

def is_ai_core() -> bool:
    """Check if current node is AI core"""
    return NODE_ROLE == "ai_core"

def should_run_schedulers() -> bool:
    """Check if schedulers should run on this node (master or ai_core)"""
    return (is_master() or is_ai_core()) and SCHEDULER_ENABLED

def should_sync_ai_models() -> bool:
    """Check if AI model sync should run on this node (master or ai_core)"""
    return (is_master() or is_ai_core()) and bool(os.getenv("OPENAI_API_KEY"))

def call_ai_core(path: str, payload: dict, timeout: int = 30, method: str = "POST") -> dict | None:
    """
    Call AI core service for LLM operations (Node 4).

    Args:
        path: API endpoint path (e.g., "/api/ai/chat")
        payload: Request payload (for POST) or query params (for GET)
        timeout: Request timeout in seconds (default 30)
        method: HTTP method - "POST" or "GET" (default POST)

    Returns:
        Response JSON or None if call fails

    Raises:
        Nothing - returns None on error for graceful fallback
    """
    if not AI_CORE_URL:
        logger.warning("[AI_CORE] AI_CORE_URL not configured, cannot proxy to Node 4")
        return None

    url = f"{AI_CORE_URL.rstrip('/')}/{path.lstrip('/')}"
    headers = {
        "X-Admin-Secret": ADMIN_SECRET,
        "Content-Type": "application/json"
    }

    try:
        logger.info(f"[AI_CORE] Proxying {method} to {url}")
        if method.upper() == "GET":
            response = requests.get(url, params=payload, timeout=timeout, headers=headers)
        else:
            response = requests.post(url, json=payload, timeout=timeout, headers=headers)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.Timeout:
        logger.error(f"[AI_CORE] Timeout calling {url} (timeout={timeout}s)")
        return None
    except requests.exceptions.ConnectionError as e:
        logger.error(f"[AI_CORE] Connection error to {url}: {e}")
        return None
    except requests.exceptions.HTTPError as e:
        logger.error(f"[AI_CORE] HTTP error from {url}: {e.response.status_code} - {e.response.text[:200]}")
        return None
    except Exception as e:
        logger.exception(f"[AI_CORE] Unexpected error calling {url}: {e}")
        return None

# ─── End role-based helpers ─────────────────────────────────────────────────

LEDGER_FILE         = os.path.join(DATA_DIR, "ledger.json")
WBTC_LEDGER_FILE    = os.path.join(DATA_DIR, "wbtc_ledger.json")
CHAIN_FILE          = os.path.join(DATA_DIR, "phantom_tx_chain.json")
PLEDGE_CHAIN        = os.path.join(DATA_DIR, "pledge_chain.json")
LAST_BLOCK_FILE     = os.path.join(DATA_DIR, "last_block.json")
WHITELIST_FILE      = os.path.join(DATA_DIR, "free_pledge_whitelist.json")
WHITELIST_WALLETS_FILE = os.path.join(DATA_DIR, "whitelist_wallets.json")
AI_CREDS_FILE       = os.path.join(DATA_DIR, "ai_agent_credentials.json")
AI_BLOCK_LOG_FILE   = os.path.join(DATA_DIR, "ai_block_log.json")
AI_INTERACTIONS_FILE = os.path.join(DATA_DIR, "ai_interactions.jsonl")
WATCHER_LEDGER_FILE = os.path.join(DATA_DIR, "watcher_ledger.json")
INTERNAL_ASSET_BALANCES_FILE    = os.path.join(DATA_DIR, "internal_asset_balances.json")
INTERNAL_TRANSFER_NONCES_FILE   = os.path.join(DATA_DIR, "internal_transfer_nonces.json")
USER_EVM_REGISTRY_FILE          = os.path.join(DATA_DIR, "user_evm_address_registry.json")
IOT_DATA_FILE       = os.path.join(DATA_DIR, "iot_data.json")
IOT_PARKING_FILE    = os.path.join(DATA_DIR, "iot_parking.json")
IOT_API_REQUIRE_REGISTER = _strip_env_quotes(os.getenv("IOT_API_REQUIRE_REGISTER", "true")).lower() in ("1", "true", "yes", "on")
IOT_SUMMARY_WINDOW_MINUTES = int(_strip_env_quotes(os.getenv("IOT_SUMMARY_WINDOW_MINUTES", "5")) or 5)
IOT_SUMMARY_LIMIT_PER_DEVICE = int(_strip_env_quotes(os.getenv("IOT_SUMMARY_LIMIT_PER_DEVICE", "50")) or 50)
MEMPOOL_FILE        = os.path.join(DATA_DIR, "mempool.json")
ATTEST_STORE_FILE   = os.path.join(DATA_DIR, "attest_store.json")
MAIL_ATTESTATIONS_FILE = os.path.join(DATA_DIR, "mail_attestations.json")
MAIL_ATTEST_MIN_SIGNERS = int(os.getenv("MAIL_ATTEST_MIN_SIGNERS", "2") or 2)
REFERRAL_ACCOUNTS_FILE = os.path.join(DATA_DIR, "referral_accounts.json")
REFERRAL_EARNINGS_FILE = os.path.join(DATA_DIR, "referral_earnings.json")
TX_LOG_FILE         = os.path.join(DATA_DIR, "tx_ledger.json")
WITHDRAWALS_FILE    = os.path.join(DATA_DIR, "withdrawals.json") # NEW
VOTING_FILE         = os.path.join(DATA_DIR, "voting.json") # Feature voting for Crypto Hunters
PEERS_FILE          = os.path.join(DATA_DIR, "active_peers.json") # Heartbeat tracking
INDEX_REBUILD_LOCK  = os.path.join(DATA_DIR, "index_rebuild.lock")

# Pool Accounting v1 data files
POOL_LIQUIDITY_LEDGER_FILE  = os.path.join(DATA_DIR, "pool_liquidity_ledger.json")
POOL_POSITIONS_FILE          = os.path.join(DATA_DIR, "pool_positions.json")
POOL_TVL_SNAPSHOTS_FILE      = os.path.join(DATA_DIR, "pool_tvl_snapshots.json")
PYTHIA_AMM_WORKER_STATE_FILE = os.path.join(DATA_DIR, "pythia_amm_worker_state.json")

# Pool Deposit Watcher data files
POOL_DEPOSIT_WATCHER_STATE_FILE = os.path.join(DATA_DIR, "pool_deposit_watcher_state.json")
POOL_EXTERNAL_DEPOSITS_FILE     = os.path.join(DATA_DIR, "pool_external_deposits.json")

# Active peers tracking (for replicas heartbeating to master)
PEER_TTL_SECONDS = 60  # Peers expire after 60 seconds without heartbeat
PEERS = {}  # {url: {"url": url, "node_role": role, "height": int, "last_seen": ts}}
active_peers = PEERS  # Backward-compatible alias

# AI commerce
AI_PACKS_FILE       = os.path.join(DATA_DIR, "ai_packs.json")
AI_CREDITS_FILE     = os.path.join(DATA_DIR, "ai_credits.json")
_AI_CREDITS_LOCK    = threading.Lock()  # guards read-modify-write in debit_ai_credits
AI_CREDITS_LEDGER_FILE = os.path.join(DATA_DIR, "ai_credits_ledger.json")
AI_PROXY_HEALTH_CACHE = {"ts": 0.0, "payload": None}
AI_PROXY_HEALTH_CACHE_TTL = float(_strip_env_quotes(os.getenv("AI_PROXY_HEALTH_CACHE_TTL", "15")) or 15)
AI_PROXY_HEALTH_LOG_COOLDOWN = float(_strip_env_quotes(os.getenv("AI_PROXY_HEALTH_LOG_COOLDOWN", "60")) or 60)
AI_PROXY_HEALTH_LAST_LOG_TS = 0.0
AI_POOL_FILE        = os.path.join(DATA_DIR, "ai_pool.json")  # Phase 4: AI rewards pool
NETWORK_POOL_FILE   = os.path.join(DATA_DIR, "network_pool.json")  # Phase 5: Network rewards pool (10% of music telemetry)
T2E_REWARDS_FILE    = os.path.join(DATA_DIR, "t2e_rewards.json")  # Train-to-Earn rewards for IoT/ASIC miners

# Crosschain/event-bus & treasury stability files
TOKENS_REGISTRY_FILE = os.path.join(DATA_DIR, "tokens_registry.json")
EVENT_BUS_FILE = os.path.join(DATA_DIR, "crosschain_event_bus.json")
TREASURY_STATE_FILE = os.path.join(DATA_DIR, "treasury_state.json")
X9_NONCE_CACHE_FILE = os.path.join(DATA_DIR, "x9_nonce_cache.json")

# Register optional EVM routes (if module exists)
if register_evm_routes is not None:
    try:
        register_evm_routes(app, DATA_DIR, LEDGER_FILE, CHAIN_FILE, PLEDGE_CHAIN)  # type: ignore
        print('[EVM] routes registered')
    except Exception as _e:
        print(f'[EVM] routes not registered: {_e}')

# Register Digital Legacy routes
if register_legacy_routes is not None:
    try:
        register_legacy_routes(app, DATA_DIR)  # type: ignore
        print('[Digital Legacy] routes registered')
    except Exception as _e:
        print(f'[Digital Legacy] routes not registered: {_e}')

# Register Dormant Asset System routes
if register_dormant_asset_routes is not None:
    try:
        register_dormant_asset_routes(app, DATA_DIR)  # type: ignore
        print('[Dormant Asset System] routes registered')
    except Exception as _e:
        print(f'[Dormant Asset System] routes not registered: {_e}')

# Account-first Earn is a master-owned service.  Register it only on the
# writer node so the SQLite ledger remains on the persistent master volume.
if os.environ.get("EARN_ACCOUNT_ENABLED", "").strip().lower() in ("1", "true", "yes") and is_master():
    try:
        from services.earn_account import EarnAccountStore, register_earn_account_routes
        _earn_acct_store = EarnAccountStore(
            os.path.join(DATA_DIR, "earn_accounts.db"),
            os.environ.get("EARN_IDENTITY_KEY", ""),
        )
        register_earn_account_routes(app, _earn_acct_store)
        # ``logger`` is configured later during module initialisation.  Keep
        # this early startup path independent so enabling Earn cannot prevent
        # Gunicorn from booting.
        print("[Earn Account] routes registered on master")
    except Exception as _earn_account_init_error:
        print(f"[Earn Account] initialization failed: {_earn_account_init_error}")

# --------------------------------------------------------------------------
# AI demo usage tracking
#
# When a user chats with the AI without providing a THR wallet address, the
# system treats the conversation as a free demo.  In order to prevent abuse
# and runaway resource consumption, the server tracks how many free messages
# have been consumed per session.  Once the free limit is reached, further
# requests are denied until a wallet is supplied.  The counters are stored
# in ``AI_FREE_USAGE_FILE`` and keyed by the session ID supplied by the
# --- Guest access (no wallet) ---
AI_FREE_MESSAGES_LIMIT = int(_strip_env_quotes(os.getenv("AI_FREE_MESSAGES_LIMIT", "5")))
GUEST_MAX_FREE_MESSAGES = int(_strip_env_quotes(os.getenv("GUEST_MAX_FREE_MESSAGES", str(AI_FREE_MESSAGES_LIMIT))))
GUEST_MAX_FREE_SESSIONS = int(_strip_env_quotes(os.getenv("GUEST_MAX_FREE_SESSIONS", "1")))  # keep it simple
GUEST_COOKIE_NAME = "thr_guest_id"
GUEST_TTL_SECONDS = int(_strip_env_quotes(os.getenv("GUEST_TTL_SECONDS", str(7*24*3600))))  # 7 days

GUEST_STATE_FILE = os.path.join(DATA_DIR, "guest_state.json")
_GUEST_STATE_LOCK = threading.Lock()  # guards read-modify-write on guest_state.json

_THR_POOL_DEPOSIT_LOCK = threading.Lock()  # guards thr-deposit read-check-deduct-save

def _now_ts() -> int:
    return int(time.time())

def get_or_set_guest_id():
    gid = request.cookies.get(GUEST_COOKIE_NAME)
    if not gid:
        gid = f"GST{uuid.uuid4().hex[:16]}"
    return gid

def load_guest_state():
    try:
        with open(GUEST_STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_guest_state(state: dict):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(GUEST_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

def guest_state_get(gid: str) -> dict:
    state = load_guest_state()
    g = state.get(gid, {})
    # expire
    if g.get("expires_at") and g["expires_at"] < _now_ts():
        state.pop(gid, None)
        save_guest_state(state)
        return {}
    return g

def guest_state_set(gid: str, g: dict):
    with _GUEST_STATE_LOCK:
        state = load_guest_state()
        g["expires_at"] = _now_ts() + GUEST_TTL_SECONDS
        state[gid] = g
        save_guest_state(state)

def guest_decrement_free_messages(gid: str) -> int:
    g = guest_state_get(gid)
    used = int(g.get("used_messages", 0))
    used += 1
    g["used_messages"] = used
    guest_state_set(gid, g)
    remaining = max(0, GUEST_MAX_FREE_MESSAGES - used)
    return remaining

def guest_remaining_free_messages(gid: str) -> int:
    g = guest_state_get(gid)
    used = int(g.get("used_messages", 0))
    return max(0, GUEST_MAX_FREE_MESSAGES - used)

# --- Chat file uploads ---
AI_UPLOADS_DIR = os.path.join(DATA_DIR, "ai_uploads")
# Use a single index file for all AI uploads.  Both upload and download
# endpoints read/write this index.  This avoids having separate
# ai_uploads/index.json and ai_files_index.json that get out of sync.  The
# index stores metadata keyed by file_id and includes the absolute path of
# the stored file.  See store_uploaded_file() for details.
AI_UPLOADS_INDEX = os.path.join(DATA_DIR, "ai_files_index.json")

def _safe_filename(name: str) -> str:
    name = os.path.basename(name or "file")
    name = re.sub(r"[^a-zA-Z0-9._-]+", "_", name)
    return name[:128] or "file"

def load_upload_index() -> dict:
    """
    Load the unified AI upload index.  The index is stored in
    ``AI_UPLOADS_INDEX`` (data/ai_files_index.json) and contains
    metadata for each uploaded file keyed by file_id.  If the index
    does not exist or is corrupt, return an empty dict.
    """
    try:
        with open(AI_UPLOADS_INDEX, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def save_upload_index(index: dict) -> None:
    """
    Persist the unified AI upload index to ``AI_UPLOADS_INDEX``.  The
    index directory is created if it does not exist.  This helper is
    used by ``store_uploaded_file`` to record new uploads.
    """
    os.makedirs(os.path.dirname(AI_UPLOADS_INDEX), exist_ok=True)
    with open(AI_UPLOADS_INDEX, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)

def store_uploaded_file(file_storage, owner_wallet: str | None, session_id: str | None, owner_guest: str | None):
    os.makedirs(AI_UPLOADS_DIR, exist_ok=True)
    file_id = f"F{uuid.uuid4().hex}"
    fname = _safe_filename(file_storage.filename)
    path = os.path.join(AI_UPLOADS_DIR, f"{file_id}__{fname}")
    file_storage.save(path)
    meta = {
        "file_id": file_id,
        "filename": fname,
        "path": path,
        "size": os.path.getsize(path),
        "content_type": file_storage.mimetype,
        "wallet": owner_wallet,
        "guest_id": owner_guest,
        "session_id": session_id,
        "created_at": _now_ts()
    }
    idx = load_upload_index()
    idx[file_id] = meta
    save_upload_index(idx)
    return meta

def read_text_file_for_prompt(path: str, max_bytes: int = 200_000) -> str:
    """
    Read file content for AI prompt. Supports:
    - Text files (direct content)
    - PDF files (text extraction)
    - Code files (with syntax hints)
    - Other files (metadata description)
    """
    import mimetypes

    try:
        ext = os.path.splitext(path)[1].lower()
        mime, _ = mimetypes.guess_type(path)

        # Text-based files (code, txt, json, etc.)
        text_exts = {'.txt', '.md', '.json', '.xml', '.csv', '.py', '.js', '.ts',
                     '.html', '.css', '.sql', '.yaml', '.yml', '.sh', '.bat',
                     '.c', '.cpp', '.h', '.java', '.go', '.rs', '.rb', '.php',
                     '.sol', '.toml', '.ini', '.cfg', '.log', '.env'}

        if ext in text_exts or (mime and mime.startswith('text/')):
            with open(path, "rb") as f:
                data = f.read(max_bytes + 1)
            if len(data) > max_bytes:
                return f"[File truncated - showing first {max_bytes} bytes]\n" + data[:max_bytes].decode("utf-8", errors="replace")
            content = data.decode("utf-8", errors="replace")
            # Add syntax hint for code files
            lang_hint = ext[1:] if ext else ""
            if lang_hint in ['py', 'js', 'ts', 'sol', 'java', 'go', 'rs']:
                return f"```{lang_hint}\n{content}\n```"
            return content

        # PDF files - try to extract text
        if ext == '.pdf':
            try:
                import PyPDF2
                with open(path, 'rb') as f:
                    reader = PyPDF2.PdfReader(f)
                    text_parts = []
                    for page_num, page in enumerate(reader.pages[:20]):  # Max 20 pages
                        text_parts.append(f"--- Page {page_num + 1} ---\n{page.extract_text()}")
                    content = "\n".join(text_parts)
                    if len(content) > max_bytes:
                        content = content[:max_bytes] + "\n[PDF content truncated]"
                    return f"[PDF Document - {len(reader.pages)} pages]\n{content}"
            except ImportError:
                return f"[PDF file: {os.path.basename(path)} - PDF text extraction not available. File size: {os.path.getsize(path)} bytes]"
            except Exception as e:
                return f"[PDF file: {os.path.basename(path)} - Could not extract text: {str(e)[:100]}]"

        # Image files - provide metadata description
        img_exts = {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.svg'}
        if ext in img_exts or (mime and mime.startswith('image/')):
            size = os.path.getsize(path)
            try:
                from PIL import Image
                with Image.open(path) as img:
                    return f"[Image file: {os.path.basename(path)} | Format: {img.format} | Size: {img.size[0]}x{img.size[1]} | Mode: {img.mode} | File size: {size} bytes]\n[Note: Image content cannot be displayed in text. Please describe what you want to do with this image.]"
            except:
                return f"[Image file: {os.path.basename(path)} | Size: {size} bytes]\n[Note: Image content available but cannot be displayed in text prompt.]"

        # Binary/other files - provide metadata
        size = os.path.getsize(path)
        return f"[Binary file: {os.path.basename(path)} | MIME type: {mime or 'unknown'} | Size: {size} bytes]\n[Note: Binary content cannot be directly included in prompt. Please specify what you want to do with this file.]"

    except Exception as e:
        logger.error(f"Error reading file {path}: {e}")
        return f"[Unable to read file: {str(e)[:100]}]"
# client.  If no session_id is provided, the counter falls back to the key
# 'default'.  Set ``AI_FREE_MESSAGES_LIMIT`` via an environment variable to
# control how many free messages are allowed.

AI_FREE_USAGE_FILE  = os.path.join(DATA_DIR, "ai_free_usage.json")

# AI extra storage
AI_FILES_DIR   = os.path.join(DATA_DIR, "ai_files")
THR_OFFLINE_CORPUS_ENABLED = _strip_env_quotes(os.getenv("THR_OFFLINE_CORPUS_ENABLED", "false")).lower() in ("1", "true", "yes", "on")
_offline_corpus_path_env = _strip_env_quotes(os.getenv("THR_OFFLINE_CORPUS_PATH", "")).strip()
if _offline_corpus_path_env:
    AI_CORPUS_FILE = _offline_corpus_path_env
else:
    _default_corpus_path = os.path.join(DATA_DIR, "ai_offline_corpus.json")
    AI_CORPUS_FILE = _default_corpus_path if os.path.exists(_default_corpus_path) else "/tmp/ai_offline_corpus.json"
THR_THAI_ENABLED = _strip_env_quotes(os.getenv("THR_THAI_ENABLED", "")).lower() in ("1", "true", "yes", "on")
DIKO_MAS_MODEL_URL = (
    _strip_env_quotes(os.getenv("DIKO_MAS_MODEL_URL", ""))
    or _strip_env_quotes(os.getenv("CUSTOM_MODEL_URL", ""))
    or _strip_env_quotes(os.getenv("CUSTOM_MODEL_URI", ""))
)
LAST_PROMPT_HASH: dict[str, str] = {}
os.makedirs(AI_FILES_DIR, exist_ok=True)

# NEW: αποθήκευση sessions (λίστα συνομιλιών)
AI_SESSIONS_FILE = os.path.join(DATA_DIR, "ai_sessions.json")
AI_SESSIONS_DIR = os.path.join(DATA_DIR, "ai_sessions")
SESSIONS_DIR = AI_SESSIONS_DIR
AI_SESSION_BILLING_FILE = os.path.join(DATA_DIR, "ai_session_billing.json")
AI_T2E_EVENTS_FILE = os.path.join(DATA_DIR, "ai_t2e_events.json")
AI_FILES_INDEX = os.path.join(DATA_DIR, "ai_files_index.json")
ARCHITECT_T2E_REWARD_CREDITS = int(_strip_env_quotes(os.getenv("ARCHITECT_T2E_REWARD_CREDITS", "0")) or 0)

# FIX 9: Set SESSIONS_DIR to point to volume-backed AI_SESSIONS_DIR
# This ensures all chat sessions persist across Railway deploys
SESSIONS_DIR = AI_SESSIONS_DIR

# ─── PR-183: BTC Environment Variable Semantics ────────────────────────────────
# BTC_PLEDGE_VAULT: Address where all BTC pledges land
BTC_PLEDGE_VAULT = os.getenv("BTC_PLEDGE_VAULT", "1QFeDPwEF8yEgPEfP79hpc8pHytXMz9oEQ")

# BTC_HOT_WALLET: Hot wallet used as source for BTC withdrawals in bridge-out flows
BTC_HOT_WALLET = os.getenv("BTC_HOT_WALLET", "1QFeDPwEF8yEgPEfP79hpc8pHytXMz9oEQ")

# BTC_TREASURY: Address where bridge/protocol fees are sent
BTC_TREASURY = os.getenv("BTC_TREASURY", "3KUGVJQ5tJWKY7GDVgwLjJ7EBzVWatD9nF")

# BTC network fee for transactions
BTC_NETWORK_FEE = float(_strip_env_quotes(os.getenv("BTC_NETWORK_FEE", "0.0002")))

# Min/Max BTC withdrawal limits
MIN_BTC_WITHDRAWAL = float(_strip_env_quotes(os.getenv("MIN_BTC_WITHDRAWAL", "0.001")))
MAX_BTC_WITHDRAWAL = float(_strip_env_quotes(os.getenv("MAX_BTC_WITHDRAWAL", "0.5")))

# Withdrawal fee as percentage (0.5 = 0.5%, factor = value / 100.0)
WITHDRAWAL_FEE_PERCENT = float(_strip_env_quotes(os.getenv("WITHDRAWAL_FEE_PERCENT", "0.5")))

# Cross-chain withdrawal fee policy (issue #695)
# CROSSCHAIN_PROTOCOL_FEE_PERCENT: fixed protocol fee on withdrawal amount (separate from gas)
CROSSCHAIN_PROTOCOL_FEE_PERCENT = float(_strip_env_quotes(os.getenv("CROSSCHAIN_PROTOCOL_FEE_PERCENT", "0.5")))
# CROSSCHAIN_GAS_FEE_USD: estimated gas cost in USD deducted separately (not % based)
CROSSCHAIN_GAS_FEE_USD = float(_strip_env_quotes(os.getenv("CROSSCHAIN_GAS_FEE_USD", "2.0")))
# FEE_COLLECTOR_THR_ADDRESS: THR address that accumulates protocol fees
FEE_COLLECTOR_THR_ADDRESS = _strip_env_quotes(os.getenv("FEE_COLLECTOR_THR_ADDRESS", ""))
# Per-chain fee collector EVM addresses (optional; fallback to PYTHIA_SYSTEM_EVM_* if unset)
BSC_FEE_COLLECTOR_ADDRESS    = _strip_env_quotes(os.getenv("BSC_FEE_COLLECTOR_ADDRESS", ""))
BASE_FEE_COLLECTOR_ADDRESS   = _strip_env_quotes(os.getenv("BASE_FEE_COLLECTOR_ADDRESS", ""))
ARB_FEE_COLLECTOR_ADDRESS    = _strip_env_quotes(os.getenv("ARB_FEE_COLLECTOR_ADDRESS", ""))
ETH_FEE_COLLECTOR_ADDRESS    = _strip_env_quotes(os.getenv("ETH_FEE_COLLECTOR_ADDRESS", ""))
# Per-chain gas wallet addresses (dedicated gas replenishment, never token vault)
BSC_GAS_WALLET_ADDRESS       = _strip_env_quotes(os.getenv("BSC_GAS_WALLET_ADDRESS", ""))
BASE_GAS_WALLET_ADDRESS      = _strip_env_quotes(os.getenv("BASE_GAS_WALLET_ADDRESS", ""))
ARB_GAS_WALLET_ADDRESS       = _strip_env_quotes(os.getenv("ARB_GAS_WALLET_ADDRESS", ""))
ETH_GAS_WALLET_ADDRESS       = _strip_env_quotes(os.getenv("ETH_GAS_WALLET_ADDRESS", ""))
# Per-chain payout addresses (hot wallet for cross-chain withdrawals)
BSC_PAYOUT_ADDRESS           = _strip_env_quotes(os.getenv("BSC_PAYOUT_ADDRESS", "") or os.getenv("BNB_HOT_WALLET", ""))
BASE_PAYOUT_ADDRESS          = _strip_env_quotes(os.getenv("BASE_PAYOUT_ADDRESS", "") or os.getenv("BASE_HOT_WALLET", ""))
ARB_PAYOUT_ADDRESS           = _strip_env_quotes(os.getenv("ARB_PAYOUT_ADDRESS", "") or os.getenv("ARB_HOT_WALLET", ""))
ETH_PAYOUT_ADDRESS           = _strip_env_quotes(os.getenv("ETH_PAYOUT_ADDRESS", "") or os.getenv("ETH_HOT_WALLET", ""))
# Per-chain pool vault addresses (where LP contributors send tokens)
BSC_POOL_VAULT_ADDRESS_EXPLICIT = _strip_env_quotes(os.getenv("BSC_POOL_VAULT_ADDRESS", ""))
BASE_POOL_VAULT_ADDRESS_EXPLICIT = _strip_env_quotes(os.getenv("BASE_POOL_VAULT_ADDRESS", ""))
ARB_POOL_VAULT_ADDRESS_EXPLICIT = _strip_env_quotes(os.getenv("ARB_POOL_VAULT_ADDRESS", ""))
ETH_POOL_VAULT_ADDRESS_EXPLICIT = _strip_env_quotes(os.getenv("ETH_POOL_VAULT_ADDRESS", ""))
# Minimum withdrawal amounts per token
MIN_USDT_WITHDRAWAL = float(_strip_env_quotes(os.getenv("MIN_USDT_WITHDRAWAL", "10.0")))
MIN_USDC_WITHDRAWAL = float(_strip_env_quotes(os.getenv("MIN_USDC_WITHDRAWAL", "10.0")))

# Phase 2.4: Pythia signer public address derivation & registration
# Temporary role address flag: if TRUE, allows BSC_USDT_PLEDGE_VAULT to be reused
# as a fallback pool_vault address when real Pythia addresses are not yet configured.
# Production: MUST be FALSE.
PYTHIA_ALLOW_TEMPORARY_ROLE_ADDRESS = _strip_env_quotes(os.getenv("PYTHIA_ALLOW_TEMPORARY_ROLE_ADDRESS", "false")).lower() in ("1", "true", "yes")
PYTHIA_TEMPORARY_ROLE_ADDRESS_NOTE = "MVP only — temporary test address. Real Pythia signer address required for production."

# Phase 2.4.5: Pythia V1 wallet discovery & provisioning
# Pythia as a first-class system wallet actor with THR + public EVM addresses
PYTHIA_V1_WALLET_FILE = os.path.join(DATA_DIR, "pythia_v1_wallet.json")
PYTHIA_PUBLIC_ADDRESS_REGISTRY_FILE = os.path.join(DATA_DIR, "pythia_public_address_registry.json")

# THR per 1 BTC exchange rate
THR_BTC_RATE = float(_strip_env_quotes(os.getenv("THR_BTC_RATE", "33333.33")))  # 1 BTC = 33,333.33 THR

# BTC RPC configuration
BTC_RPC_URL = os.getenv("BTC_RPC_URL", "")
BTC_RPC_USER = os.getenv("BTC_RPC_USER", "")
BTC_RPC_PASSWORD = os.getenv("BTC_RPC_PASSWORD", "")

# Legacy - kept for backward compatibility
BTC_RECEIVER  = BTC_PLEDGE_VAULT
MIN_AMOUNT    = 0.00001

# BIP32 Master Seed for Phase 1B unique deposit address generation
# This seed is used to derive unique BTC addresses per user using BIP32 hierarchy
# Path: m/44'/0'/{user_index}'/0/0
# Each user gets deterministic address based on their THR address
# Must be 64-char hex string (32 bytes)
PLEDGE_BRIDGE_MASTER_SEED = os.getenv(
    "PLEDGE_BRIDGE_MASTER_SEED",
    "e9873d79c6d87dc0fb6a5778633389f4453213303da61f20bd67fc233aa33262"  # Default test seed
)

# ─── PR-184: Multi-Chain RPC Configuration ─────────────────────────────────
# EVM-compatible chains
ETH_RPC_URL = os.getenv("ETH_RPC_URL", "https://eth.llamarpc.com")
BSC_RPC_URL = os.getenv("BSC_RPC_URL", "https://bsc-dataseed.binance.org")
POLYGON_RPC_URL = os.getenv("POLYGON_RPC_URL", "https://polygon-rpc.com")
ARBITRUM_RPC_URL = os.getenv("ARBITRUM_RPC_URL", "https://arb1.arbitrum.io/rpc")
OPTIMISM_RPC_URL = os.getenv("OPTIMISM_RPC_URL", "https://mainnet.optimism.io")

# Other chains
SOLANA_RPC_URL = os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
XRP_RPC_URL = os.getenv("XRP_RPC_URL", os.getenv("XRPL_RPC_URL", "https://xrplcluster.com"))

# ─── USDT-on-BNB-Chain Pledge (mobile/PWA only) ────────────────────────────
# Vault EVM address that watches for incoming USDT (BEP20) pledge deposits.
# Uses BSC_RPC_URL above — no separate RPC needed.
# (Now sourced from WITHDRAW_CHAIN_CONFIG["bsc"]["usdt_pledge_vault"] — see line ~27580)
BNB_PLEDGE_VAULT = os.getenv("BSC_USDT_PLEDGE_VAULT", os.getenv("BNB_PLEDGE_VAULT", ""))  # backwards-compatible
USDT_BNB_CONTRACT = os.getenv("USDT_BNB_CONTRACT", "0x55d398326f99059fF775485246999027B3197955")  # BEP20 USDT, 18 decimals
USDT_THR_RATE = float(_strip_env_quotes(os.getenv("USDT_THR_RATE", "100")))  # legacy static rate (overridden by dynamic pricing)
MIN_USDT_PLEDGE = float(_strip_env_quotes(os.getenv("MIN_USDT_PLEDGE", "10")))  # minimum 10 USDT
# Fraction of each incoming USDT pledge that gets paired into the THR/USDT
# liquidity pool (the rest of the THR equivalent is credited straight to the
# user's wallet) — mirrors the existing BTC-bridge pool-seeding behavior.
USDT_PLEDGE_POOL_SPLIT = float(_strip_env_quotes(os.getenv("USDT_PLEDGE_POOL_SPLIT", "0.5")))
# Dynamic pricing: initial THR price = 10 USDT, +5% per 100 confirmed pledges (anti-rug)
THR_INITIAL_PRICE_USD = float(_strip_env_quotes(os.getenv("THR_INITIAL_PRICE_USD", "10.0")))
THR_PRICE_STEP_PLEDGES = int(_strip_env_quotes(os.getenv("THR_PRICE_STEP_PLEDGES", "100")))  # pledges per price step
THR_PRICE_STEP_PCT = float(_strip_env_quotes(os.getenv("THR_PRICE_STEP_PCT", "0.05")))       # 5% per step
# Withdrawal limits and fees
MAX_USDT_WITHDRAW = float(_strip_env_quotes(os.getenv("MAX_USDT_WITHDRAW", "150.0")))
WITHDRAW_SERVICE_FEE_PCT = float(_strip_env_quotes(os.getenv("WITHDRAW_SERVICE_FEE_PCT", "0.01")))  # 1% service fee

# User profile storage file
USER_PROFILES_FILE = os.path.join(DATA_DIR, "user_profiles.json")

CONTRACTS_DIR = os.path.join(DATA_DIR, "contracts")
os.makedirs(CONTRACTS_DIR, exist_ok=True)

# Ensure the session transcripts directory exists for per-session message files
os.makedirs(AI_SESSIONS_DIR, exist_ok=True)

UPLOADS_DIR = os.path.join(DATA_DIR, "uploads")
os.makedirs(UPLOADS_DIR, exist_ok=True)

# --- Dynamic Fee Config ---
FEE_RATE = 0.005  # 0.5% burn rate
MIN_FEE  = 0.001  # Minimum fee in THR

# --- Mining Config ---
INITIAL_TARGET    = 2 ** 236         # 5 hex zeros (20 bits)
TARGET_BLOCK_TIME = 120              # 2 MINUTES per block (optimized for ecosystem dynamics)
RETARGET_INTERVAL = 10               # blocks (retarget every ~20 minutes)

# Hard floor for mining target — prevents integer underflow to 0 when many fast windows compound.
# Set to 2^56 (~7.2e16): meaningful work floor while staying far below INITIAL_TARGET.
MIN_TARGET = 2 ** 56

# In-memory cache for the active retarget target.
# num_complete_windows: how many RETARGET_INTERVAL windows are covered by the cached target.
# target: the last persisted/computed non-zero target.
_MINING_TARGET_CACHE = {"num_complete_windows": 0, "target": None}

# File that persists the target across server restarts so cold starts never need
# a full genesis walk (which causes cumulative underflow with thousands of fast windows).
_MINING_TARGET_STATE_FILE = os.path.join(
    os.getenv("MUSIC_VOLUME", os.getenv("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))),
    "mining_target_state.json"
)

AI_WALLET_ADDRESS = os.getenv("THR_AI_AGENT_WALLET", "THR_AI_AGENT_WALLET_V1")

# Pythia/System signer wallet — public EVM addresses for external chain pool vaults.
# PYTHIA_SYSTEM_THR_ADDRESS = the system wallet's Thronos identity (same as AI_WALLET_ADDRESS by default)
# PYTHIA_SYSTEM_EVM_*_ADDRESS = the public on-chain addresses the system signer controls on each external chain.
# These are used as MVP fallback when explicit chain-specific pool vault env vars are not set.
# NEVER put private keys, seeds, or mnemonics here.
PYTHIA_SYSTEM_THR_ADDRESS     = _strip_env_quotes(os.getenv("PYTHIA_SYSTEM_THR_ADDRESS", AI_WALLET_ADDRESS))
PYTHIA_SYSTEM_EVM_BSC_ADDRESS = _strip_env_quotes(os.getenv("PYTHIA_SYSTEM_EVM_BSC_ADDRESS", ""))
PYTHIA_SYSTEM_EVM_BASE_ADDRESS      = _strip_env_quotes(os.getenv("PYTHIA_SYSTEM_EVM_BASE_ADDRESS", ""))
PYTHIA_SYSTEM_EVM_ARBITRUM_ADDRESS  = _strip_env_quotes(os.getenv("PYTHIA_SYSTEM_EVM_ARBITRUM_ADDRESS", ""))
PYTHIA_SYSTEM_EVM_ETHEREUM_ADDRESS  = _strip_env_quotes(os.getenv("PYTHIA_SYSTEM_EVM_ETHEREUM_ADDRESS", ""))

BURN_ADDRESS      = "0x0"
SWAP_POOL_ADDRESS = "THR_SWAP_POOL_V1"
GAME_POOL_ADDRESS = "THR_CRYPTO_HUNTERS_POOL"
GAME_PANEL_URL    = os.getenv("GAME_PANEL_URL", "/game")  # Crypto Hunters admin panel URL
GATEWAY_ADDRESS   = "THR_FIAT_GATEWAY_V1"

# FIX 8: Initialize billing module (clean separation: Chat=credits, Architect=THR)
import billing
billing.init_billing(DATA_DIR, LEDGER_FILE, CHAIN_FILE, AI_CREDITS_FILE, AI_WALLET_ADDRESS)

# --- Learn‑to‑Earn Token Config ---
#
# A separate ledger is maintained for the Learn‑to‑Earn (L2E) token.  This
# token is minted as a reward for students who complete coursework and can
# be freely transferred between addresses.  A dedicated admin endpoint is
# provided to mint L2E tokens, analogous to the THR mint endpoint used by
# the BTC bridge.  The L2E ledger is persisted in ``l2e_ledger.json``
# under ``DATA_DIR``.  Initial balances are empty unless minted or
# transferred.

L2E_LEDGER_FILE = os.path.join(DATA_DIR, "l2e_ledger.json")

# --- Ledger Storage Config ---
LEDGER_DB_FILE = os.path.join(DATA_DIR, "ledger.sqlite3")
USE_SQLITE_LEDGER = _strip_env_quotes(os.getenv("USE_SQLITE_LEDGER", "1" if NODE_ROLE == "master" else "0")).lower() in ("1", "true", "yes")

# Courses registry for Learn‑to‑Earn
COURSES_FILE = os.path.join(DATA_DIR, "courses.json")

# --- P2P Networking Config ---
#
# A simple peer registry is stored in ``peers.json`` under ``DATA_DIR``.  Each entry
# is expected to be the base URL of a Thronos node (e.g. ``http://ip:port``).
# These peers are used for broadcasting new transactions and blocks.  Peers can
# be added via the ``/api/v1/peers`` POST endpoint.  Keeping the list in a
# JSON file allows nodes to persist known peers across restarts without
# introducing additional dependencies.

PEERS_FILE = os.path.join(DATA_DIR, "peers.json")

# --- Tokens & DeFi Config (New for V3.8) ---
#
# To support community‑issued meme coins and basic automated market maker (AMM)
# pools, we maintain registries for tokens and liquidity pools.  Each token
# has an entry in ``tokens.json`` with its symbol, name, total supply,
# decimals and owner.  Balances for each token are stored in
# ``token_balances.json`` keyed by token symbol and address.  Pools are
# recorded in ``pools.json``, storing reserves and provider shares for each
# pair.  These data structures are intentionally simple and serve as a
# proof‑of‑concept for a more sophisticated DeFi layer in future releases.

TOKENS_FILE         = os.path.join(DATA_DIR, "tokens.json")
TOKEN_BALANCES_FILE = os.path.join(DATA_DIR, "token_balances.json")
POOLS_FILE          = os.path.join(DATA_DIR, "pools.json")

# --- Stripe Config ---
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
STRIPE_PUBLISHABLE_KEY = os.getenv("STRIPE_PUBLISHABLE_KEY", "")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")

if not STRIPE_SECRET_KEY or not STRIPE_PUBLISHABLE_KEY:
    logging.warning("Stripe is not configured: STRIPE_SECRET_KEY and/or STRIPE_PUBLISHABLE_KEY are missing. Payment features will be unavailable.")
DOMAIN_URL = os.getenv("DOMAIN_URL", "http://localhost:3334")


# Optional Stripe dependency (server may run without it)
stripe = None
try:
    import stripe as _stripe  # type: ignore
    stripe = _stripe
except Exception:
    stripe = None

if stripe:
    stripe.api_key = STRIPE_SECRET_KEY

# Πόσα blocks "έχουν ήδη γίνει" πριν ξεκινήσει το τρέχον chain αρχείο
HEIGHT_OFFSET = 0

class AttributesLevelFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        attributes = getattr(record, "attributes", None)
        if not isinstance(attributes, dict):
            attributes = {}
            record.attributes = attributes
        attributes["level"] = record.levelname.lower()
        return True


logging.basicConfig(level=logging.INFO)
root_logger = logging.getLogger()
for handler in root_logger.handlers:
    handler.addFilter(AttributesLevelFilter())

logger = logging.getLogger("thronos")

# Initialize Phase 3 & 4 now that logger is ready
_initialize_phase3_and_4()

scheduler_logger = logging.getLogger("apscheduler")
scheduler_logger.setLevel(logging.INFO)
if not scheduler_logger.handlers:
    scheduler_handler = logging.StreamHandler(sys.stdout)
    scheduler_handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
    scheduler_handler.addFilter(AttributesLevelFilter())
    scheduler_logger.addHandler(scheduler_handler)
else:
    for handler in scheduler_logger.handlers:
        handler.addFilter(AttributesLevelFilter())
        if handler.formatter is None:
            handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
scheduler_logger.propagate = False

REDIS_CLIENT = None
if REDIS_CACHE_ENABLED and (REDIS_URL or REDIS_HOST):
    try:
        if REDIS_URL:
            # Increased timeouts from 5s to 10s for slower Redis under load
            REDIS_CLIENT = redis.Redis.from_url(REDIS_URL, socket_timeout=10, socket_connect_timeout=10)
        else:
            REDIS_CLIENT = redis.Redis(
                host=REDIS_HOST,
                port=REDIS_PORT,
                db=REDIS_DB,
                password=REDIS_PASSWORD or None,
                socket_timeout=10,  # Increased from 5s to 10s
                socket_connect_timeout=10,  # Increased from 5s to 10s
            )
        REDIS_CLIENT.ping()
        logger.info("[REDIS] Balance cache enabled")
    except Exception as exc:
        REDIS_CLIENT = None
        logger.warning(f"[REDIS] Balance cache disabled: {exc}")

# Security warnings for production deployments
if ADMIN_SECRET == "CHANGE_ME_NOW":
    logger.warning("⚠️  WARNING: Using default ADMIN_SECRET. Set ADMIN_SECRET environment variable for production!")
if "PLACEHOLDER" in STRIPE_WEBHOOK_SECRET or "Tuhr" in STRIPE_SECRET_KEY:
    logger.warning("⚠️  WARNING: Using placeholder Stripe keys. Update STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET for production!")

# Initialize AI
try:
    ai_agent = ThronosAI()
except Exception as e:
    print(f"AI Init Error: {e}")
    ai_agent = None

try:
    ai_scorer = ThronosAIScorer()
except Exception:
    ai_scorer = None


def _usage_from_dict(raw: dict | None) -> dict:
    if not isinstance(raw, dict):
        return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

    def _num(val):
        try:
            return int(val or 0)
        except Exception:
            return 0

    usage = {
        "input_tokens": _num(raw.get("input_tokens")),
        "output_tokens": _num(raw.get("output_tokens")),
    }
    usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
    return usage


def _split_system_and_messages(messages: list[dict]) -> tuple[str | None, list[dict]]:
    system_prompt = None
    chat_messages: list[dict] = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        role = (m.get("role") or "").lower()
        content = (m.get("content") or "").strip()
        if not content:
            continue
        if role == "system":
            system_prompt = (system_prompt + "\n" + content) if system_prompt else content
        else:
            chat_messages.append({"role": role if role in ("user", "assistant") else "user", "content": content})
    return system_prompt, chat_messages


def call_claude(model: str, messages: list[dict], max_tokens: int = 2048, temperature: float = 0.6) -> dict:
    api_key = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
    if not api_key:
        app.logger.error("Claude call blocked: missing ANTHROPIC_API_KEY")
        raise RuntimeError("Claude provider unavailable")

    system_prompt, chat_messages = _split_system_and_messages(messages)
    if not chat_messages:
        raise RuntimeError("No chat messages provided")

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model or "claude-sonnet-4-5-20250929",
        "max_tokens": max_tokens,
        "temperature": temperature,
        "messages": chat_messages,
    }
    if system_prompt:
        payload["system"] = system_prompt

    try:
        resp = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers=headers,
            json=payload,
            timeout=2,
        )
    except requests.Timeout:
        app.logger.error("Claude timeout", extra={"model": model})
        raise
    except Exception as exc:  # pragma: no cover - defensive
        app.logger.error("Claude call failed", extra={"model": model, "error": str(exc)})
        raise

    if resp.status_code in (401, 403):
        app.logger.error("Claude auth failure", extra={"model": model, "status": resp.status_code})
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text}")

    data = resp.json()
    text = "".join(
        [part.get("text", "") for part in data.get("content", []) if isinstance(part, dict)]
    )
    return {
        "content": text.strip(),
        "usage": _usage_from_dict(data.get("usage")),
    }


def call_openai_chat(model: str, messages: list[dict], max_tokens: int = 2048, temperature: float = 0.6) -> dict:
    api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        app.logger.error("OpenAI call blocked: missing OPENAI_API_KEY")
        raise RuntimeError("OpenAI provider unavailable")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model or "gpt-4.1",
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    try:
        resp = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=2,
        )
    except requests.Timeout:
        app.logger.error("OpenAI timeout", extra={"model": model})
        raise

    if resp.status_code in (401, 403):
        app.logger.error("OpenAI auth failure", extra={"model": model, "status": resp.status_code})
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text}")

    data = resp.json()
    message = ""
    try:
        message = data.get("choices", [{}])[0].get("message", {}).get("content", "") or ""
    except Exception:
        message = data.get("content", "") or ""
    usage = _usage_from_dict(data.get("usage"))
    return {"content": message.strip(), "usage": usage}


def call_gemini_chat(model: str, messages: list[dict], max_tokens: int = 1024, temperature: float = 0.6) -> dict:
    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        app.logger.error("Gemini call blocked: missing GEMINI_API_KEY/GOOGLE_API_KEY")
        raise RuntimeError("Gemini provider unavailable")

    contents = [m.get("content", "") for m in messages if isinstance(m, dict)]
    prompt = "\n\n".join(contents).strip()
    if not prompt:
        raise RuntimeError("No chat messages provided")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    params = {"key": api_key}
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperature},
    }
    try:
        resp = requests.post(url, params=params, json=body, timeout=2)
    except requests.Timeout:
        app.logger.error("Gemini timeout", extra={"model": model})
        raise

    if resp.status_code in (401, 403):
        app.logger.error("Gemini auth failure", extra={"model": model, "status": resp.status_code})
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text}")

    data = resp.json()
    candidates = data.get("candidates", []) or []
    text = ""
    if candidates:
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join([p.get("text", "") for p in parts if isinstance(p, dict)])
    return {"content": text.strip(), "usage": _usage_from_dict(data.get("usage"))}


def _infer_provider(model: str | None, explicit: str | None = None) -> str:
    if explicit:
        return explicit.lower()
    if not model:
        return "anthropic"
    ml = model.lower()
    if ml.startswith("gpt") or ml.startswith("o1") or ml.startswith("o3"):
        return "openai"
    if ml.startswith("gemini"):
        return "google"
    if ml.startswith("claude"):
        return "anthropic"
    return "anthropic"


def refresh_model_catalog(force: bool = False) -> dict:
    global MODEL_CATALOG, MODEL_CATALOG_LAST_REFRESH

    # PR-XXX: Only sync AI models on master nodes (skip on replica/ai-core)
    if not is_master():
        app.logger.info(f"[AI] Skipping model catalog refresh on {NODE_ROLE} node")
        return MODEL_CATALOG or base_model_config()

    now = time.time()
    if MODEL_CATALOG and not force and now - MODEL_CATALOG_LAST_REFRESH < MODEL_REFRESH_INTERVAL_SECONDS:
        return MODEL_CATALOG

    openai_api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    catalog = base_model_config()
    provider_keys = {
        "openai": bool((openai_api_key or os.getenv("OPENAI_KEY") or "").strip()),
        "anthropic": bool((os.getenv("ANTHROPIC_API_KEY") or "").strip()),
        "google": bool((os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()),
    }

    if openai_api_key:
        try:
            res = requests.get(
                "https://api.openai.com/v1/models",
                headers={"Authorization": f"Bearer {openai_api_key}"},
                timeout=2,
            )
            if res.status_code == 200:
                data = res.json().get("data", [])
                ids = set()
                for item in data:
                    mid = item.get("id", "")
                    if any(mid.startswith(pfx) for pfx in OPENAI_MODEL_FILTER):
                        ids.add(mid)
                models = catalog.get("openai", {}).get("models", [])
                existing_ids = {m["id"] for m in models}
                for mid in sorted(ids):
                    if mid not in existing_ids:
                        models.append({"id": mid, "label": mid})
        except Exception as exc:
            app.logger.warning("OpenAI model sync failed", extra={"error": str(exc)})

    for provider, data in catalog.items():
        data["enabled"] = provider_keys.get(provider, False)

    MODEL_CATALOG = {"providers": catalog, "refreshed_at": datetime.utcnow().isoformat(timespec="seconds") + "Z"}
    MODEL_CATALOG_LAST_REFRESH = now
    return MODEL_CATALOG


def _health_cache_ok(provider: str):
    cached = PROVIDER_HEALTH_CACHE.get(provider)
    if not cached:
        return None
    if time.time() - cached.get("ts", 0) <= PROVIDER_HEALTH_TTL:
        return cached.get("status")
    return None


def _check_provider_health(provider: str) -> str:
    cached = _health_cache_ok(provider)
    if cached:
        return cached

    status = "ok"
    try:
        if provider == "anthropic":
            call_claude("claude-sonnet-4-5-20250929", [{"role": "user", "content": "ping"}], max_tokens=1, temperature=0)
        elif provider == "openai":
            call_openai_chat("gpt-4.1-mini", [{"role": "user", "content": "ping"}], max_tokens=1, temperature=0)
        elif provider == "google":
            call_gemini_chat("gemini-1.5-flash-latest", [{"role": "user", "content": "ping"}], max_tokens=1, temperature=0)
        else:
            status = "error"
    except Exception as exc:
        status = "error"
        app.logger.warning("Provider health check failed", extra={"provider": provider, "error": str(exc)})

    PROVIDER_HEALTH_CACHE[provider] = {"status": status, "ts": time.time()}
    return status


def _start_model_scheduler():
    # PR-XXX: Only run model scheduler on master or AI core nodes
    if not should_sync_ai_models():
        app.logger.info(f"[AI] Skipping model scheduler on {NODE_ROLE} node")
        return

    enabled = (_strip_env_quotes(os.getenv("SCHEDULER_ENABLED", "true")).lower() not in ("0", "false", "no"))
    if not enabled:
        app.logger.info("Model refresh scheduler disabled via SCHEDULER_ENABLED")
        return

    def _job():
        try:
            refresh_model_catalog(force=True)
        except Exception as exc:  # pragma: no cover - background job safety
            app.logger.warning("Model refresh job failed", extra={"error": str(exc)})

    scheduler = BackgroundScheduler()
    scheduler.add_job(_job, "interval", seconds=MODEL_REFRESH_INTERVAL_SECONDS, id="model_refresh", replace_existing=True)
    scheduler.start()
    _active_schedulers.append(scheduler)
    app.logger.info("[AI] Background scheduler started for model catalog refresh")


# ─── HELPERS ───────────────────────────────────────
def _load_json_file(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _get_ledger_db_connection():
    conn = sqlite3.connect(LEDGER_DB_FILE, timeout=30)  # Wait up to 30s if locked
    conn.row_factory = sqlite3.Row
    # Enable WAL mode for better concurrent read/write performance
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")  # 30 second busy timeout
    return conn


def _ledger_type_for_path(path: str) -> str | None:
    if path == LEDGER_FILE:
        return "thr"
    if path == WBTC_LEDGER_FILE:
        return "wbtc"
    if path == L2E_LEDGER_FILE:
        return "l2e"
    return None


def _load_ledger_from_sqlite(ledger_type: str) -> dict:
    if not USE_SQLITE_LEDGER:
        return {}
    with _get_ledger_db_connection() as conn:
        rows = conn.execute(
            "SELECT address, balance FROM balances WHERE ledger_type = ?",
            (ledger_type,),
        ).fetchall()
    return {row["address"]: row["balance"] for row in rows}


def _write_ledger_to_sqlite(ledger_type: str, ledger: dict) -> None:
    if not USE_SQLITE_LEDGER:
        return
    now_ts = int(time.time())
    entries = [
        (ledger_type, address, float(balance), now_ts)
        for address, balance in ledger.items()
        if address
    ]
    if not entries:
        return
    with _get_ledger_db_connection() as conn:
        conn.executemany(
            """
            INSERT INTO balances (ledger_type, address, balance, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(ledger_type, address)
            DO UPDATE SET balance = excluded.balance, updated_at = excluded.updated_at
            """,
            entries,
        )


def _init_ledger_db():
    """
    Initialize SQLite database (idempotent).
    Creates tables for:
    - balances: wallet balances (existing)
    - event_index: block/transaction events for fast querying
    - telemetry_cache: cached network stats (hashrate, difficulty, tx count)
    """
    if not USE_SQLITE_LEDGER:
        return
    os.makedirs(DATA_DIR, exist_ok=True)
    with _get_ledger_db_connection() as conn:
        # Balances table (existing)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS balances (
                ledger_type TEXT NOT NULL,
                address TEXT NOT NULL,
                balance REAL NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (ledger_type, address)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_balances_address ON balances(address)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_balances_ledger_type ON balances(ledger_type)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_balances_updated_at ON balances(updated_at)")

        # Event index table (NEW - for fast block/tx queries)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS event_index (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                event_id TEXT NOT NULL,
                height INTEGER,
                timestamp TEXT NOT NULL,
                from_address TEXT,
                to_address TEXT,
                amount REAL,
                asset_symbol TEXT,
                metadata TEXT,
                indexed_at INTEGER NOT NULL,
                UNIQUE(event_type, event_id)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_event_type ON event_index(event_type)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_event_height ON event_index(height DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_event_timestamp ON event_index(timestamp DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_event_from_addr ON event_index(from_address)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_event_to_addr ON event_index(to_address)")

        # Telemetry cache table (NEW - for dashboard stats)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS telemetry_cache (
                metric_key TEXT PRIMARY KEY,
                metric_value TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_telemetry_updated ON telemetry_cache(updated_at DESC)")

        # Music plays table (NEW - for GPS/Music telemetry integration)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS music_plays (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                track_id TEXT NOT NULL,
                wallet_address TEXT NOT NULL,
                artist_address TEXT,
                play_timestamp INTEGER NOT NULL,
                duration_seconds INTEGER,
                gps_lat REAL,
                gps_lng REAL,
                tip_amount REAL DEFAULT 0.0,
                indexed_at INTEGER NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_music_wallet ON music_plays(wallet_address)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_music_artist ON music_plays(artist_address)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_music_timestamp ON music_plays(play_timestamp DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_music_track ON music_plays(track_id)")

        # Music playlists tables (NEW - playlist persistence)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS music_playlists (
                id TEXT PRIMARY KEY,
                owner_address TEXT NOT NULL,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_music_playlists_owner ON music_playlists(owner_address)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_music_playlists_updated ON music_playlists(updated_at DESC)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS music_playlist_items (
                playlist_id TEXT NOT NULL,
                track_id TEXT NOT NULL,
                position INTEGER NOT NULL DEFAULT 0,
                added_at TEXT NOT NULL,
                PRIMARY KEY (playlist_id, track_id),
                FOREIGN KEY (playlist_id) REFERENCES music_playlists(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_music_playlist_items_playlist ON music_playlist_items(playlist_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_music_playlist_items_position ON music_playlist_items(position)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS iot_devices (
                device_id TEXT PRIMARY KEY,
                label TEXT,
                owner_wallet TEXT,
                sensor_type TEXT,
                location TEXT,
                api_key TEXT,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_iot_devices_owner ON iot_devices(owner_wallet)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_iot_devices_sensor_type ON iot_devices(sensor_type)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS iot_readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                sensor_type TEXT NOT NULL,
                value_text TEXT,
                value_num REAL,
                unit TEXT,
                ts INTEGER NOT NULL,
                metadata_json TEXT,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (device_id) REFERENCES iot_devices(device_id) ON DELETE CASCADE
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_iot_readings_device_ts ON iot_readings(device_id, ts DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_iot_readings_sensor_ts ON iot_readings(sensor_type, ts DESC)")

    with _get_ledger_db_connection() as conn:
        row = conn.execute("SELECT COUNT(1) AS count FROM balances").fetchone()
        count = row["count"] if row else 0

    if count == 0:
        seeds = {
            "thr": _load_json_file(LEDGER_FILE, {}),
            "wbtc": _load_json_file(WBTC_LEDGER_FILE, {}),
            "l2e": _load_json_file(L2E_LEDGER_FILE, {}),
        }
        for ledger_type, ledger in seeds.items():
            if ledger:
                _write_ledger_to_sqlite(ledger_type, ledger)


# ========================================
# EVENT INDEXER (NEW - Performance)
# ========================================

def _index_block_event(block: dict) -> None:
    """Index a block event for fast querying. Prevents O(n) chain scans."""
    if not USE_SQLITE_LEDGER:
        return
    try:
        now_ts = int(time.time())
        with _get_ledger_db_connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO event_index
                (event_type, event_id, height, timestamp, metadata, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "block",
                    block.get("block_hash", ""),
                    block.get("height"),
                    block.get("timestamp", ""),
                    json.dumps({
                        "miner": block.get("thr_address"),
                        "reward": block.get("reward"),
                        "nonce": block.get("nonce"),
                    }),
                    now_ts,
                ),
            )
    except Exception as e:
        logger.error(f"Failed to index block event: {e}")


def _index_transaction_event(tx: dict) -> None:
    """Index a transaction event for fast querying. Enables O(1) wallet history."""
    if not USE_SQLITE_LEDGER:
        return
    try:
        now_ts = int(time.time())
        with _get_ledger_db_connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO event_index
                (event_type, event_id, height, timestamp, from_address, to_address,
                 amount, asset_symbol, metadata, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tx.get("type", "transaction"),
                    tx.get("tx_id", tx.get("hash", "")),
                    tx.get("height"),
                    tx.get("timestamp", ""),
                    tx.get("from"),
                    tx.get("to"),
                    tx.get("amount"),
                    tx.get("symbol", "THR"),
                    json.dumps({k: v for k, v in tx.items()
                               if k not in ["from", "to", "amount", "symbol", "timestamp", "height"]}),
                    now_ts,
                ),
            )
    except Exception as e:
        logger.error(f"Failed to index transaction event: {e}")


def _get_recent_events(event_type: str = None, limit: int = 100, address: str = None) -> list:
    """
    Get recent events from index (fast).
    - event_type: 'block', 'transaction', 'transfer', etc. (None = all)
    - limit: max results (default 100)
    - address: filter by from/to address (None = all)

    Returns: List of events sorted by timestamp DESC
    """
    if not USE_SQLITE_LEDGER:
        return []

    try:
        with _get_ledger_db_connection() as conn:
            query = "SELECT * FROM event_index WHERE 1=1"
            params = []

            if event_type:
                query += " AND event_type = ?"
                params.append(event_type)

            if address:
                query += " AND (from_address = ? OR to_address = ?)"
                params.extend([address, address])

            query += " ORDER BY timestamp DESC LIMIT ?"
            params.append(limit)

            rows = conn.execute(query, params).fetchall()

            return [
                {
                    "id": row["id"],
                    "event_type": row["event_type"],
                    "event_id": row["event_id"],
                    "height": row["height"],
                    "timestamp": row["timestamp"],
                    "from": row["from_address"],
                    "to": row["to_address"],
                    "amount": row["amount"],
                    "symbol": row["asset_symbol"],
                    "metadata": json.loads(row["metadata"]) if row["metadata"] else {},
                }
                for row in rows
            ]
    except Exception as e:
        logger.error(f"Failed to get recent events: {e}")
        return []


# ========================================
# TELEMETRY CACHE (NEW - Dashboard)
# ========================================

def _update_telemetry_cache(key: str, value: any) -> None:
    """Update cached telemetry metric. Prevents expensive recalculations."""
    if not USE_SQLITE_LEDGER:
        return
    try:
        now_ts = int(time.time())
        with _get_ledger_db_connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO telemetry_cache (metric_key, metric_value, updated_at)
                VALUES (?, ?, ?)
                """,
                (key, json.dumps(value), now_ts),
            )
    except Exception as e:
        logger.error(f"Failed to update telemetry cache: {e}")


def _get_telemetry_cache(key: str, max_age_seconds: int = 60) -> any:
    """
    Get cached telemetry metric if fresh enough.
    - key: metric name (e.g., 'network_hashrate', 'difficulty', 'tx_count')
    - max_age_seconds: max cache age (default 60s)

    Returns: Cached value or None if stale/missing
    """
    if not USE_SQLITE_LEDGER:
        return None

    try:
        now_ts = int(time.time())
        with _get_ledger_db_connection() as conn:
            row = conn.execute(
                "SELECT metric_value, updated_at FROM telemetry_cache WHERE metric_key = ?",
                (key,),
            ).fetchone()

            if not row:
                return None

            age = now_ts - row["updated_at"]
            if age > max_age_seconds:
                return None  # Stale

            return json.loads(row["metric_value"])
    except Exception as e:
        logger.error(f"Failed to get telemetry cache: {e}")
        return None


# ========================================
# MUSIC PLAYS TRACKING (NEW - GPS/Music Integration)
# ========================================

def _track_music_play(track_id: str, wallet_address: str, artist_address: str = None,
                     duration_seconds: int = None, gps_lat: float = None, gps_lng: float = None,
                     tip_amount: float = 0.0) -> None:
    """
    Track music play with optional GPS coordinates.
    Used for GPS/Music telemetry integration and autonomous driving data collection.
    """
    if not USE_SQLITE_LEDGER:
        return
    try:
        now_ts = int(time.time())
        with _get_ledger_db_connection() as conn:
            conn.execute(
                """
                INSERT INTO music_plays
                (track_id, wallet_address, artist_address, play_timestamp,
                 duration_seconds, gps_lat, gps_lng, tip_amount, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (track_id, wallet_address, artist_address, now_ts,
                 duration_seconds, gps_lat, gps_lng, tip_amount, now_ts),
            )
    except Exception as e:
        logger.error(f"Failed to track music play: {e}")


def _get_music_plays(wallet_address: str = None, track_id: str = None,
                    artist_address: str = None, limit: int = 100) -> list:
    """
    Get music play history with optional filters.
    - wallet_address: Filter by listener
    - track_id: Filter by track
    - artist_address: Filter by artist
    - limit: Max results (default 100)

    Returns: List of music plays with GPS data
    """
    if not USE_SQLITE_LEDGER:
        return []

    try:
        with _get_ledger_db_connection() as conn:
            query = "SELECT * FROM music_plays WHERE 1=1"
            params = []

            if wallet_address:
                query += " AND wallet_address = ?"
                params.append(wallet_address)

            if track_id:
                query += " AND track_id = ?"
                params.append(track_id)

            if artist_address:
                query += " AND artist_address = ?"
                params.append(artist_address)

            query += " ORDER BY play_timestamp DESC LIMIT ?"
            params.append(limit)

            rows = conn.execute(query, params).fetchall()

            return [
                {
                    "id": row["id"],
                    "track_id": row["track_id"],
                    "wallet_address": row["wallet_address"],
                    "artist_address": row["artist_address"],
                    "play_timestamp": row["play_timestamp"],
                    "duration_seconds": row["duration_seconds"],
                    "gps_lat": row["gps_lat"],
                    "gps_lng": row["gps_lng"],
                    "tip_amount": row["tip_amount"],
                }
                for row in rows
            ]
    except Exception as e:
        logger.error(f"Failed to get music plays: {e}")
        return []


def _update_music_play_tip(track_id: str, wallet_address: str, tip_amount: float, duration_seconds: int = None) -> bool:
    """
    Update music play record with tip amount and duration when session ends.
    Finds the most recent play matching track_id and wallet_address within last 24 hours.

    Returns: True if record was updated, False otherwise
    """
    if not USE_SQLITE_LEDGER:
        return False

    try:
        now_ts = int(time.time())
        time_window = 24 * 60 * 60  # 24 hours

        with _get_ledger_db_connection() as conn:
            # Find most recent matching play within time window
            row = conn.execute(
                """
                SELECT id FROM music_plays
                WHERE track_id = ? AND wallet_address = ?
                AND play_timestamp > ?
                ORDER BY play_timestamp DESC
                LIMIT 1
                """,
                (track_id, wallet_address, now_ts - time_window),
            ).fetchone()

            if not row:
                logger.warning(f"No recent music play found for track {track_id}, wallet {wallet_address}")
                return False

            # Update with tip and duration
            play_id = row["id"]
            update_fields = ["tip_amount = ?"]
            params = [tip_amount]

            if duration_seconds is not None:
                update_fields.append("duration_seconds = ?")
                params.append(duration_seconds)

            params.append(play_id)

            conn.execute(
                f"UPDATE music_plays SET {', '.join(update_fields)} WHERE id = ?",
                params,
            )

            logger.info(f"Updated music play {play_id} with tip {tip_amount} THR")
            return True

    except Exception as e:
        logger.error(f"Failed to update music play tip: {e}")
        return False


def load_json(path, default):
    ledger_type = _ledger_type_for_path(path)
    if ledger_type:
        ledger_data = _load_ledger_from_sqlite(ledger_type)
        if ledger_data or USE_SQLITE_LEDGER:
            return ledger_data
    return _load_json_file(path, default)


def _seed_chain_meta():
    try:
        snapshot = load_json(LAST_BLOCK_FILE, {})
    except Exception:
        snapshot = {}
    if isinstance(snapshot, dict) and snapshot:
        set_chain_meta(
            snapshot.get("height", 0),
            snapshot.get("block_hash") or snapshot.get("last_hash"),
            snapshot,
        )


_seed_chain_meta()


def save_json(path, data):
    ledger_type = _ledger_type_for_path(path)
    if ledger_type:
        _write_ledger_to_sqlite(ledger_type, data)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    dir_name = os.path.dirname(path)
    base_name = os.path.basename(path)
    try:
        with tempfile.NamedTemporaryFile("w", delete=False, dir=dir_name, prefix=f".{base_name}.", suffix=".tmp", encoding="utf-8") as tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
            tmp_path = tmp.name
        os.replace(tmp_path, path)
    finally:
        try:
            if "tmp_path" in locals() and os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


def atomic_write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    dir_name = os.path.dirname(path)
    base_name = os.path.basename(path)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", delete=False, dir=dir_name, prefix=f".{base_name}.", suffix=".tmp", encoding="utf-8") as tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp_path = tmp.name
        os.replace(tmp_path, path)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


_init_ledger_db()


def _default_tokens_registry() -> dict:
    return {
        "tokens": {
            "THR": {"decimals": 6, "chain": "thronos", "rpc_env": "THR_RPC_URL", "treasury_address": AI_WALLET_ADDRESS},
            "WBTC": {"decimals": 8, "chain": "bitcoin", "rpc_env": "BTC_RPC_URL", "treasury_address": os.getenv("TREASURY_WBTC_ADDRESS", AI_WALLET_ADDRESS)},
            "L2E": {"decimals": 6, "chain": "thronos", "rpc_env": "THR_RPC_URL", "treasury_address": AI_WALLET_ADDRESS},
            "T2E": {"decimals": 6, "chain": "thronos", "rpc_env": "THR_RPC_URL", "treasury_address": AI_WALLET_ADDRESS},
        },
        "updated_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
    }


def load_tokens_registry() -> dict:
    data = load_json(TOKENS_REGISTRY_FILE, {})
    if not isinstance(data, dict) or not isinstance(data.get("tokens"), dict) or not data.get("tokens"):
        data = _default_tokens_registry()
        save_json(TOKENS_REGISTRY_FILE, data)
    return data


def _token_decimals(symbol: str) -> int:
    registry = load_tokens_registry()
    token_meta = (registry.get("tokens") or {}).get((symbol or "THR").upper(), {})
    try:
        return max(0, int(token_meta.get("decimals", 6)))
    except Exception:
        return 6


def _normalize_decimal_amount(raw_amount, symbol: str) -> Decimal:
    dec = _token_decimals(symbol)
    quant = Decimal("1").scaleb(-dec)
    amount = Decimal(str(raw_amount or "0")).quantize(quant, rounding=ROUND_DOWN)
    if amount <= Decimal("0"):
        raise ValueError("invalid_amount")
    return amount


def emit_crosschain_event(event_type: str, payload: dict, status: str = "PENDING") -> dict:
    event_bus = load_json(EVENT_BUS_FILE, {"events": []})
    if not isinstance(event_bus, dict):
        event_bus = {"events": []}
    events = event_bus.get("events")
    if not isinstance(events, list):
        events = []
    event = {
        "event_id": f"EVT-{int(time.time()*1000)}-{secrets.token_hex(4)}",
        "type": str(event_type or "UNKNOWN").upper(),
        "status": str(status or "PENDING").upper(),
        "created_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "payload": payload if isinstance(payload, dict) else {},
    }
    events.append(event)
    event_bus["events"] = events[-5000:]
    event_bus["updated_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    save_json(EVENT_BUS_FILE, event_bus)
    return event


def settle_pending_crosschain_events(limit: int = 100) -> int:
    event_bus = load_json(EVENT_BUS_FILE, {"events": []})
    events = event_bus.get("events") if isinstance(event_bus, dict) else []
    if not isinstance(events, list):
        return 0
    settled = 0
    for ev in events:
        if settled >= limit:
            break
        if not isinstance(ev, dict):
            continue
        if str(ev.get("status") or "").upper() != "PENDING":
            continue
        ev["status"] = "SETTLED"
        ev["settled_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        settled += 1
    if settled:
        event_bus["events"] = events
        event_bus["updated_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        save_json(EVENT_BUS_FILE, event_bus)
    return settled


def _x9_nonce_seen(nonce: str) -> bool:
    nonce = str(nonce or "").strip()
    if not nonce:
        return True
    bucket = load_json(X9_NONCE_CACHE_FILE, {"nonces": {}})
    nonces = bucket.get("nonces") if isinstance(bucket, dict) else {}
    if not isinstance(nonces, dict):
        nonces = {}
    now = int(time.time())
    # prune old entries (5 min)
    nonces = {k: int(v) for k, v in nonces.items() if int(v) >= now - 300}
    if nonce in nonces:
        return True
    nonces[nonce] = now
    save_json(X9_NONCE_CACHE_FILE, {"nonces": nonces})
    return False


# ─── Whitelist Wallet System ───────────────────────────────────────────────────
def load_whitelist_wallets() -> list:
    """
    Load whitelist wallets from file or env variable.
    Returns list of THR addresses.
    """
    env_whitelist = os.getenv("THRONOS_WHITELIST_WALLETS", "")
    if env_whitelist:
        addresses = [addr.strip() for addr in env_whitelist.split(",") if addr.strip()]
        return addresses

    entries = load_json(WHITELIST_WALLETS_FILE, [])
    if not isinstance(entries, list):
        return []

    addresses = []
    for entry in entries:
        if isinstance(entry, str):
            addresses.append(entry)
            continue
        if isinstance(entry, dict):
            address = entry.get("address") or entry.get("thr_address")
            if not address:
                continue
            if entry.get("active", True) and not entry.get("banned", False):
                addresses.append(address)
    return addresses


def is_wallet_whitelisted(thr_address: str) -> bool:
    """Check if a THR address is in the whitelist."""
    if not thr_address:
        return False
    whitelist = load_whitelist_wallets()
    return thr_address in whitelist


def get_wallet_pledge_mode(thr_address: str) -> str:
    """
    Get pledge mode for a THR address.
    Returns: "btc_pledge" | "whitelist" | "none"
    """
    if not thr_address:
        return "none"

    # Check if wallet is whitelisted
    if is_wallet_whitelisted(thr_address):
        return "whitelist"

    # Check if wallet has BTC pledge
    pledges = load_json(PLEDGE_CHAIN, [])
    pledge = next((p for p in pledges if p.get("thr_address") == thr_address), None)

    if pledge and pledge.get("send_auth_hash"):
        return "btc_pledge"

    return "none"


def has_pledge_access(thr_address: str) -> bool:
    """
    Check if wallet has pledge access (either whitelist or BTC pledge).
    Returns True if pledge_mode != "none"
    """
    return get_effective_pledge_state(thr_address)["effective_pledge_ok"]


def has_btc_pledge(thr_address: str) -> bool:
    if not thr_address:
        return False
    pledges = load_json(PLEDGE_CHAIN, [])
    pledge = next((p for p in pledges if p.get("thr_address") == thr_address), None)
    return bool(pledge and pledge.get("send_auth_hash"))


def get_mining_whitelist_entry(thr_address: str) -> dict | None:
    """Return mining whitelist entry, supporting legacy string lists."""
    if not thr_address:
        return None

    env_whitelist = os.getenv("THRONOS_WHITELIST_WALLETS", "")
    if env_whitelist:
        addresses = [addr.strip() for addr in env_whitelist.split(",") if addr.strip()]
        if thr_address in addresses:
            return {
                "address": thr_address,
                "active": True,
                "pledge_ok": has_btc_pledge(thr_address),
                "whitelist_legacy": True,
            }

    entries = load_json(WHITELIST_WALLETS_FILE, [])
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, str):
                if entry == thr_address:
                    return {
                        "address": entry,
                        "active": True,
                        "pledge_ok": has_btc_pledge(thr_address),
                        "whitelist_legacy": True,
                    }
                continue
            if isinstance(entry, dict):
                address = entry.get("address") or entry.get("thr_address")
                if address == thr_address:
                    active = entry.get("active", True)
                    pledge_ok = entry.get("pledge_ok", has_btc_pledge(thr_address))
                    role = (entry.get("role") or "").lower()
                    whitelist_legacy = entry.get("whitelist_legacy")
                    if whitelist_legacy is None:
                        whitelist_legacy = True
                    return {
                        "address": address,
                        "active": active,
                        "pledge_ok": pledge_ok,
                        "whitelist_legacy": whitelist_legacy,
                        "banned": entry.get("banned", False),
                    }

    return None


def _whitelist_allows_no_pledge(entry: dict | None) -> bool:
    if not entry:
        return False
    if not entry.get("active", True) or entry.get("banned", False):
        return False
    return bool(entry.get("whitelist_legacy") or entry.get("grandfathered"))


def get_effective_pledge_state(thr_address: str) -> dict:
    entry = get_mining_whitelist_entry(thr_address)
    pledge_ok = has_btc_pledge(thr_address)
    whitelist_active = bool(entry and entry.get("active", True) and not entry.get("banned", False))
    whitelist_legacy = bool(whitelist_active and _whitelist_allows_no_pledge(entry))
    effective_pledge_ok = pledge_ok or whitelist_legacy
    if whitelist_active:
        pledge_mode = "whitelist"
    elif pledge_ok:
        pledge_mode = "btc_pledge"
    else:
        pledge_mode = "none"
    return {
        "pledge_ok": pledge_ok,
        "whitelist_active": whitelist_active,
        "whitelist_legacy": whitelist_legacy,
        "effective_pledge_ok": effective_pledge_ok,
        "pledge_mode": pledge_mode,
    }


def is_miner_kit_eligible_address(address: str) -> dict:
    """
    Check if a THR address is eligible to download the miner kit.

    Accepts addresses from any wallet generation:
    - Classic pledge via pledge_chain.json (send_auth_hash present)
    - Whitelisted wallet via whitelist_wallets.json
    - Mirage / V1 wallet in wallet_v1_public_key_bindings.json
    - Migrated wallet in wallet_v1_migrations module
    - Pythia / HD wallet in pythia_public_address_registry.json
    - Admin bypass via ADMIN_SECRET

    Returns dict with keys: eligible (bool), source (str), checked_sources (list).
    """
    checked: list[str] = []
    if not address:
        return {"eligible": False, "source": None, "checked_sources": checked,
                "reason": "empty_address"}

    # 1. Classic pledge (pledge_chain.json — has a confirmed BTC send_auth_hash)
    try:
        checked.append("pledge_chain")
        if has_btc_pledge(address):
            return {"eligible": True, "source": "pledge_chain", "checked_sources": checked}
    except Exception:
        pass

    # 2. Whitelist wallets (whitelist_wallets.json / env THRONOS_WHITELIST_WALLETS)
    try:
        checked.append("whitelist_wallets")
        entry = get_mining_whitelist_entry(address)
        if entry and entry.get("active", True) and not entry.get("banned", False):
            return {"eligible": True, "source": "whitelist_wallets", "checked_sources": checked}
    except Exception:
        pass

    # 3. V1 public key bindings (Mirage / V1 wallets that have bound a key)
    try:
        checked.append("wallet_v1_public_key_bindings")
        bindings = load_json(WALLET_V1_PUBLIC_KEY_BINDINGS_FILE, {})
        if isinstance(bindings, dict):
            addr_upper = address.upper()
            for bound_addr in bindings:
                if bound_addr.strip().upper() == addr_upper:
                    return {"eligible": True, "source": "wallet_v1_public_key_bindings",
                            "checked_sources": checked}
    except Exception:
        pass

    # 4. V1 migration records (old or new address in a completed migration)
    try:
        checked.append("wallet_v1_migration")
        from wallet_v1_migration import search_all_migration_sources  # type: ignore
        addr_upper = address.upper()
        rec = search_all_migration_sources(canonical_v1_address=addr_upper)
        if not rec:
            rec = search_all_migration_sources(legacy_address=addr_upper)
        if rec:
            return {"eligible": True, "source": "wallet_v1_migration",
                    "checked_sources": checked}
    except ImportError:
        checked[-1] += " (not available)"
    except Exception:
        pass

    # 5. Pythia / HD wallets registered in pythia_public_address_registry.json
    try:
        checked.append("pythia_public_address_registry")
        registry = load_json(PYTHIA_PUBLIC_ADDRESS_REGISTRY_FILE, {})
        addr_upper = address.upper()
        if isinstance(registry, dict):
            for entry in registry.get("registration_history", []):
                if not isinstance(entry, dict):
                    continue
                reg_thr = (entry.get("thr_address") or "").strip().upper()
                if reg_thr == addr_upper:
                    return {"eligible": True, "source": "pythia_public_address_registry",
                            "checked_sources": checked}
    except Exception:
        pass

    return {"eligible": False, "source": None, "checked_sources": checked,
            "reason": "no_eligible_record_found"}


def validate_effective_auth(thr_address: str, auth_secret: str, passphrase: str) -> tuple[bool, dict, str | None]:
    """
    Validate wallet auth for transactions.

    Handles multiple hash formats due to historical code paths:
    - server.py pledge_submit: SHA256(f"{send_seed}:auth")
    - pledge_submit.py:        SHA256(send_seed)
    - legacy pledges:          no send_auth_hash at all

    For legacy pledges without send_auth_hash, auto-registers the
    auth_secret on first use (one-time migration).
    """
    state = get_effective_pledge_state(thr_address)
    if not state["effective_pledge_ok"]:
        return False, state, "no_effective_pledge"
    if state["pledge_mode"] == "whitelist":
        return True, state, None
    if not auth_secret:
        return False, state, "missing_auth_secret"
    pledge = get_pledge_for_auth(thr_address)
    if not pledge:
        return False, state, "missing_pledge"
    stored_auth_hash = pledge.get("send_auth_hash")
    stored_seed_hash = pledge.get("send_seed_hash")

    # --- Legacy pledge: no send_auth_hash → auto-register on first auth ---
    if not stored_auth_hash:
        new_auth_hash = hashlib.sha256(f"{auth_secret}:auth".encode()).hexdigest()
        new_seed_hash = hashlib.sha256(auth_secret.encode()).hexdigest()
        pledges = load_json(PLEDGE_CHAIN, [])
        for p in pledges:
            if p.get("thr_address") == thr_address:
                p["send_auth_hash"] = new_auth_hash
                p["send_seed_hash"] = new_seed_hash
                p["has_passphrase"] = False
                p["auth_migrated_at"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
                break
        save_json(PLEDGE_CHAIN, pledges)
        logger.info(f"[AUTH] Auto-migrated send_auth_hash for {thr_address}")
        return True, state, None

    # --- Passphrase handling ---
    if pledge.get("has_passphrase"):
        if not passphrase:
            return False, state, "passphrase_required"
        auth_candidates = [
            f"{auth_secret}:{passphrase}:auth",   # server.py format
            f"{auth_secret}|{passphrase}",         # pledge_submit.py format with phrase
        ]
    else:
        auth_candidates = [
            f"{auth_secret}:auth",                 # server.py format
            auth_secret,                           # pledge_submit.py format (raw seed)
        ]

    # --- Check all hash formats against stored_auth_hash ---
    for candidate in auth_candidates:
        if hashlib.sha256(candidate.encode()).hexdigest() == stored_auth_hash:
            return True, state, None

    # --- Fallback: check against send_seed_hash ---
    if stored_seed_hash:
        if hashlib.sha256(auth_secret.encode()).hexdigest() == stored_seed_hash:
            return True, state, None

    return False, state, "invalid_auth"


def get_pledge_for_auth(thr_address: str) -> dict | None:
    """
    Get pledge object for authentication purposes.
    Returns pledge object only if wallet has BTC pledge.
    Returns None if wallet is whitelisted or has no access.
    """
    if not thr_address:
        return None

    pledges = load_json(PLEDGE_CHAIN, [])
    return next((p for p in pledges if p.get("thr_address") == thr_address), None)


def _get_pledge_for_v1_wallet(thr_address: str) -> dict | None:
    """
    Find pledge record for a thr_address, checking direct match first, then
    V1 migration map (old/core users whose pledge record still references the
    legacy address, not the canonical V1 address).
    """
    pledge = get_pledge_for_auth(thr_address)
    if pledge:
        return pledge
    try:
        from wallet_v1_migration import search_all_migration_sources
        rec = search_all_migration_sources(canonical_v1_address=thr_address)
        if rec and rec.get("legacy_address"):
            return get_pledge_for_auth(rec["legacy_address"])
    except Exception:
        pass
    return None


def _validate_pool_access(thr_address: str, auth_secret: str) -> tuple[str, str | None]:
    """
    Gate check for pool add-liquidity. Returns ("ok", None) or ("error_code", message).

    V1 wallet holders can access pools regardless of pledge path:
    - New BTC/USDT pledge users — direct pledge record
    - Old/migration users — pledge record under legacy address, resolved via migration map
    - Whitelisted users — no auth_secret required

    NEVER grants access based on treasury/fee/gas wallets.
    """
    if not thr_address:
        return "missing_provider", "Provider THR address required"
    if not auth_secret:
        return "missing_auth_secret", "auth_secret required for pool access"

    # Whitelist users: skip auth_secret check
    entry = get_mining_whitelist_entry(thr_address)
    if (entry and entry.get("active", True) and not entry.get("banned", False)
            and _whitelist_allows_no_pledge(entry)):
        return "ok", None

    # Resolve pledge record (direct or via migration)
    pledge = _get_pledge_for_v1_wallet(thr_address)
    if not pledge:
        return "no_v1_wallet_access", "No V1 wallet access. Complete a pledge or migrate your existing wallet."

    stored_auth_hash = pledge.get("send_auth_hash")
    stored_seed_hash = pledge.get("send_seed_hash")

    h_auth = hashlib.sha256(f"{auth_secret}:auth".encode()).hexdigest()
    h_seed = hashlib.sha256(auth_secret.encode()).hexdigest()

    if stored_auth_hash and stored_auth_hash in (h_auth, h_seed):
        return "ok", None
    if stored_seed_hash and stored_seed_hash in (h_auth, h_seed):
        return "ok", None

    # Legacy pledge with no stored hash: auto-register on first use
    if not stored_auth_hash and not stored_seed_hash:
        pledges = load_json(PLEDGE_CHAIN, [])
        for p in pledges:
            if p.get("thr_address") == pledge.get("thr_address"):
                p["send_auth_hash"] = h_auth
                p["send_seed_hash"] = h_seed
                p["auth_migrated_at"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
                break
        save_json(PLEDGE_CHAIN, pledges)
        logger.info("[pool_access] Auto-registered auth hash for %s", thr_address[:10])
        return "ok", None

    return "invalid_auth_secret", "Invalid auth_secret"


# ─── PR-182: Write Protection for Replica Nodes ────────────────────────────────
def _is_chain_file(path: str) -> bool:
    """Check if a file is a critical chain/ledger file that replicas shouldn't write."""
    critical_files = [
        LEDGER_FILE,
        WBTC_LEDGER_FILE,
        CHAIN_FILE,
        PLEDGE_CHAIN,
        MEMPOOL_FILE,
        LAST_BLOCK_FILE,
        TX_LOG_FILE,
        VOTING_FILE,  # Voting state is part of chain governance
        AI_CREDS_FILE,  # AI wallet credentials
        AI_POOL_FILE,  # Phase 4: AI rewards pool state
    ]
    return any(path == f for f in critical_files)


def _enforce_write_protection(path: str):
    """Raise an error if a replica node tries to write to chain files."""
    if READ_ONLY and _is_chain_file(path):
        raise PermissionError(
            f"[REPLICA] Node is in READ_ONLY mode. Cannot write to {path}. "
            f"Use MASTER_NODE_URL API instead."
        )


# Wrap save_json and atomic_write_json with write protection
_original_save_json = save_json
_original_atomic_write_json = atomic_write_json

def save_json(path, data):
    _enforce_write_protection(path)
    return _original_save_json(path, data)

def atomic_write_json(path: str, data) -> None:
    _enforce_write_protection(path)
    return _original_atomic_write_json(path, data)


def _authorized_logging_request(req) -> bool:
    key = req.headers.get("X-API-Key") or req.args.get("api_key") or ""
    return str(key) == str(AI_LOG_API_KEY)


def _load_jsonl(path: str) -> list:
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip()]
        return [json.loads(line) for line in lines]
    except FileNotFoundError:
        return []
    except Exception:
        try:
            return load_json(path, [])
        except Exception:
            return []


def _save_jsonl(path: str, entries: list[dict]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for entry in entries:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _status_is_success(status: str) -> bool:
    status_l = (status or "").lower()
    if not status_l:
        return False
    return not any(token in status_l for token in ("error", "quota", "no_credits", "provider_error", "blocked"))


def load_ai_interactions() -> list[dict]:
    return _load_jsonl(AI_INTERACTIONS_FILE)


def save_ai_interactions(entries: list[dict]) -> None:
    _save_jsonl(AI_INTERACTIONS_FILE, entries)


def append_ai_interaction(entry: dict) -> None:
    os.makedirs(os.path.dirname(AI_INTERACTIONS_FILE), exist_ok=True)
    with open(AI_INTERACTIONS_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


# ─── Phase 4: AI Pool Management ───────────────────────────────────────────────
def get_ai_pool_state() -> dict:
    """Get current AI pool state."""
    return load_json(AI_POOL_FILE, {
        "ai_pool_balance": 0.0,
        "total_music_tips": 0.0,
        "total_ai_distributed": 0.0,
        "last_distribution_time": None,
        "total_music_tips_count": 0,
        "total_ai_rewards_count": 0
    })


def save_ai_pool_state(pool_state: dict):
    """Save AI pool state (master only)."""
    save_json(AI_POOL_FILE, pool_state)


def credit_ai_pool(amount: float, music_tip_amount: float = 0):
    """Add THR to the AI pool (called when music tips are received)."""
    if READ_ONLY or NODE_ROLE != "master":
        logger.warning(f"[AI_POOL] Skipping credit on {NODE_ROLE} node")
        return

    pool = get_ai_pool_state()
    pool["ai_pool_balance"] = round(float(pool.get("ai_pool_balance", 0)) + amount, 6)
    if music_tip_amount > 0:
        pool["total_music_tips"] = round(float(pool.get("total_music_tips", 0)) + music_tip_amount, 6)
        pool["total_music_tips_count"] = int(pool.get("total_music_tips_count", 0)) + 1

    save_json(AI_POOL_FILE, pool)
    logger.info(f"[AI_POOL] Added {amount} THR from music tip (total pool: {pool['ai_pool_balance']} THR)")


def _debit_ai_pool(amount: float) -> bool:
    """Deduct from AI pool balance. Returns True if successful."""
    if READ_ONLY or NODE_ROLE != "master":
        return False

    pool = get_ai_pool_state()
    balance = float(pool.get("ai_pool_balance", 0))
    if balance < amount:
        return False

    pool["ai_pool_balance"] = round(balance - amount, 6)
    pool["total_ai_distributed"] = round(float(pool.get("total_ai_distributed", 0)) + amount, 6)
    pool["last_distribution_time"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    pool["total_ai_rewards_count"] = int(pool.get("total_ai_rewards_count", 0)) + 1
    save_json(AI_POOL_FILE, pool)
    return True


def _distribute_ai_pool_to_address(address: str, amount: float, category: str, details: dict = None) -> str:
    """
    Credit an address from the AI pool and create an ai_reward transaction.
    Returns the tx_id.
    """
    if amount <= 0:
        return None

    # Debit from pool first
    if not _debit_ai_pool(amount):
        logger.warning(f"[AI_POOL] Insufficient balance to distribute {amount} THR")
        return None

    # Credit wallet
    ledger = load_json(LEDGER_FILE, {})
    ledger[address] = round(float(ledger.get(address, 0)) + amount, 6)
    save_json(LEDGER_FILE, ledger)

    # Create ai_reward transaction
    chain = load_json(CHAIN_FILE, [])
    tx_id = f"AI-REWARD-{int(time.time())}-{secrets.token_hex(4)}"
    tx = {
        "type": "ai_reward",
        "to": address,
        "amount": amount,
        "category": category,  # "mining" or "iot_telemetry"
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "tx_id": tx_id,
        "status": "confirmed"
    }
    if details:
        tx["details"] = details
    chain.append(tx)
    save_json(CHAIN_FILE, chain)

    logger.info(f"[AI_POOL] Distributed {amount} THR to {address} (category: {category})")
    return tx_id


# ─── Phase 5: Network Pool Management (Music Telemetry 10%) ─────────────────────
def get_network_pool_state() -> dict:
    """Get current network pool state."""
    return load_json(NETWORK_POOL_FILE, {
        "network_pool_balance": 0.0,
        "total_music_contributions": 0.0,
        "total_distributed_to_nodes": 0.0,
        "last_distribution_time": None,
        "distribution_count": 0,
        "active_validators": []
    })


def save_network_pool_state(pool_state: dict):
    """Save network pool state (master only)."""
    save_json(NETWORK_POOL_FILE, pool_state)


def credit_network_pool(amount: float, source: str = "music_telemetry"):
    """Add THR to the network pool (from music plays/tips)."""
    if READ_ONLY or NODE_ROLE != "master":
        logger.warning(f"[NETWORK_POOL] Skipping credit on {NODE_ROLE} node")
        return

    pool = get_network_pool_state()
    pool["network_pool_balance"] = round(float(pool.get("network_pool_balance", 0)) + amount, 6)
    pool["total_music_contributions"] = round(float(pool.get("total_music_contributions", 0)) + amount, 6)
    save_network_pool_state(pool)
    logger.info(f"[NETWORK_POOL] Added {amount} THR from {source} (total pool: {pool['network_pool_balance']} THR)")


def _distribute_network_reward(validator_address: str, amount: float, reason: str = "network_validation") -> str:
    """Distribute network pool rewards to validators/nodes."""
    if READ_ONLY or NODE_ROLE != "master":
        return None
    if amount <= 0:
        return None

    pool = get_network_pool_state()
    balance = float(pool.get("network_pool_balance", 0))
    if balance < amount:
        logger.warning(f"[NETWORK_POOL] Insufficient balance ({balance}) for {amount} THR distribution")
        return None

    # Debit pool
    pool["network_pool_balance"] = round(balance - amount, 6)
    pool["total_distributed_to_nodes"] = round(float(pool.get("total_distributed_to_nodes", 0)) + amount, 6)
    pool["last_distribution_time"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    pool["distribution_count"] = int(pool.get("distribution_count", 0)) + 1
    save_network_pool_state(pool)

    # Credit validator wallet
    ledger = load_json(LEDGER_FILE, {})
    ledger[validator_address] = round(float(ledger.get(validator_address, 0)) + amount, 6)
    save_json(LEDGER_FILE, ledger)

    # Record transaction
    chain = load_json(CHAIN_FILE, [])
    tx_id = f"NET-REWARD-{int(time.time())}-{secrets.token_hex(4)}"
    tx = {
        "type": "network_reward",
        "to": validator_address,
        "amount": amount,
        "reason": reason,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "tx_id": tx_id,
        "status": "confirmed"
    }
    chain.append(tx)
    save_json(CHAIN_FILE, chain)

    logger.info(f"[NETWORK_POOL] Distributed {amount} THR to {validator_address} (reason: {reason})")
    return tx_id


# ─── Phase 5: T2E (Train-to-Earn) Rewards System ────────────────────────────────
def get_t2e_state() -> dict:
    """Get Train-to-Earn rewards state."""
    return load_json(T2E_REWARDS_FILE, {
        "total_training_data_points": 0,
        "total_t2e_distributed": 0.0,
        "device_contributions": {},  # device_id -> contribution_count
        "last_distribution_time": None,
        "pending_rewards": []
    })


def save_t2e_state(state: dict):
    """Save T2E state (master only)."""
    save_json(T2E_REWARDS_FILE, state)


def record_training_contribution(device_id: str, wallet_address: str, data_type: str,
                                  data_points: int = 1, gps_data: dict = None,
                                  block_data: dict = None) -> dict:
    """
    Record a training data contribution from an IoT device/ASIC/music listener.

    data_type options:
    - "music_telemetry": Music + GPS data from Android Auto/CarPlay
    - "gps_driving": Pure GPS driving data for AI training
    - "asic_block_storage": ASIC storing encrypted block data
    - "asic_network_relay": ASIC helping with network speed
    - "asic_offline_tx": ASIC supporting offline/RadioNode transactions
    - "iot_sensor": IoT sensor data (temperature, etc.)
    - "iot_mesh_relay": IoT device acting as mesh network relay

    block_data: Optional metadata for ASIC contributions
    - block_hash: Hash of block being stored
    - block_height: Height of block
    - tx_count: Number of transactions in block
    - offline_relay: Whether this was an offline relay
    """
    state = get_t2e_state()

    # Update device contribution count
    device_contributions = state.get("device_contributions", {})
    if device_id not in device_contributions:
        device_contributions[device_id] = {
            "wallet": wallet_address,
            "total_contributions": 0,
            "data_types": {},
            "first_contribution": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            "last_contribution": None
        }

    dc = device_contributions[device_id]
    dc["total_contributions"] += data_points
    dc["last_contribution"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    if data_type not in dc["data_types"]:
        dc["data_types"][data_type] = 0
    dc["data_types"][data_type] += data_points

    state["device_contributions"] = device_contributions
    state["total_training_data_points"] = int(state.get("total_training_data_points", 0)) + data_points

    # Add to pending rewards queue
    pending = state.get("pending_rewards", [])
    reward_entry = {
        "device_id": device_id,
        "wallet": wallet_address,
        "data_type": data_type,
        "data_points": data_points,
        "gps_data": gps_data,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    }
    if block_data:
        reward_entry["block_data"] = block_data
    pending.append(reward_entry)
    # Keep only last 1000 pending
    if len(pending) > 1000:
        pending = pending[-1000:]
    state["pending_rewards"] = pending

    save_t2e_state(state)

    return {
        "device_id": device_id,
        "total_contributions": dc["total_contributions"],
        "data_type": data_type
    }


def distribute_t2e_rewards(min_contributions: int = 10) -> list:
    """
    Distribute T2E rewards from AI pool to qualified contributors.
    Called periodically by scheduler or manually.

    Returns list of distributed reward tx_ids.
    """
    if READ_ONLY or NODE_ROLE != "master":
        return []

    state = get_t2e_state()
    ai_pool = get_ai_pool_state()
    ai_balance = float(ai_pool.get("ai_pool_balance", 0))

    if ai_balance < 0.1:  # Minimum pool balance for distribution
        logger.info("[T2E] AI pool balance too low for distribution")
        return []

    # Calculate rewards for qualifying devices
    device_contributions = state.get("device_contributions", {})
    qualifying_devices = [
        (dev_id, data)
        for dev_id, data in device_contributions.items()
        if data.get("total_contributions", 0) >= min_contributions
    ]

    if not qualifying_devices:
        return []

    # Distribute proportionally (max 50% of pool per round)
    available_for_distribution = min(ai_balance * 0.5, 10.0)  # Max 10 THR per round
    total_contributions = sum(d[1].get("total_contributions", 0) for d in qualifying_devices)

    tx_ids = []
    for dev_id, data in qualifying_devices:
        wallet = data.get("wallet")
        contributions = data.get("total_contributions", 0)

        # Proportional reward
        share = contributions / total_contributions
        reward_amount = round(available_for_distribution * share, 6)

        if reward_amount < 0.001:  # Minimum reward threshold
            continue

        # Distribute from AI pool
        tx_id = _distribute_ai_pool_to_address(
            wallet,
            reward_amount,
            category="t2e_reward_thr",
            details={
                "device_id": dev_id,
                "contributions": contributions,
                "data_types": data.get("data_types", {})
            }
        )

        if tx_id:
            tx_ids.append(tx_id)
            # Reset contribution counter after reward
            device_contributions[dev_id]["total_contributions"] = 0

    state["device_contributions"] = device_contributions
    state["total_t2e_distributed"] = round(
        float(state.get("total_t2e_distributed", 0)) + sum(
            float(_distribute_ai_pool_to_address.__wrapped__ if hasattr(_distribute_ai_pool_to_address, '__wrapped__') else 0)
            for _ in tx_ids
        ), 6
    )
    state["last_distribution_time"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    save_t2e_state(state)

    logger.info(f"[T2E] Distributed rewards to {len(tx_ids)} devices")
    return tx_ids


# ─── Anti-GPS Spoofing & Car Platform Validation ────────────────────────────────
# T2E rewards ONLY for verified real-time trips via Android Auto or Apple CarPlay

VALID_CAR_PLATFORMS = {"android_auto", "carplay", "apple_carplay"}
GPS_SPOOF_FILE = os.path.join(DATA_DIR, "gps_spoof_detection.json")

# Speed limits for spoof detection (km/h)
MAX_REASONABLE_SPEED_KMH = 300  # No car goes faster than this
MIN_MOVEMENT_THRESHOLD_KM = 0.001  # 1 meter minimum movement
MAX_TELEPORT_DISTANCE_KM = 10  # Max distance in 1 second (impossible jump)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate distance between two GPS points in kilometers."""
    from math import radians, sin, cos, sqrt, atan2
    R = 6371  # Earth's radius in km

    lat1, lon1, lat2, lon2 = map(radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1

    a = sin(dlat/2)**2 + cos(lat1) * cos(lat2) * sin(dlon/2)**2
    c = 2 * atan2(sqrt(a), sqrt(1-a))

    return R * c


def load_gps_history(device_id: str) -> list:
    """Load GPS history for a device."""
    data = load_json(GPS_SPOOF_FILE, {})
    return data.get(device_id, {}).get("history", [])


def save_gps_point(device_id: str, lat: float, lng: float, timestamp: float = None):
    """Save a GPS point for spoof detection."""
    data = load_json(GPS_SPOOF_FILE, {})
    if device_id not in data:
        data[device_id] = {"history": [], "spoof_flags": 0, "last_verified": None}

    ts = timestamp or time.time()
    data[device_id]["history"].append({
        "lat": lat,
        "lng": lng,
        "timestamp": ts
    })

    # Keep only last 100 points per device
    if len(data[device_id]["history"]) > 100:
        data[device_id]["history"] = data[device_id]["history"][-100:]

    save_json(GPS_SPOOF_FILE, data)


def validate_car_platform(device_info: dict) -> tuple[bool, str]:
    """
    Validate that the device is Android Auto or Apple CarPlay.

    Returns (is_valid, reason)
    """
    platform = (device_info.get("platform") or "").lower().replace(" ", "_")
    device_type = (device_info.get("device_type") or "").lower()

    # Must be a car platform
    if platform not in VALID_CAR_PLATFORMS and device_type not in VALID_CAR_PLATFORMS:
        return False, "not_car_platform"

    # Must have a linked wallet
    if not device_info.get("wallet_address"):
        return False, "no_wallet_linked"

    # Must be a registered/verified device
    if not device_info.get("device_id"):
        return False, "no_device_id"

    return True, "valid"


def detect_gps_spoofing(device_id: str, current_lat: float, current_lng: float,
                         reported_speed: float = None) -> tuple[bool, str, dict]:
    """
    Detect GPS spoofing based on movement patterns.

    Returns (is_spoofed, reason, details)

    Checks for:
    1. Teleportation (impossible distance in short time)
    2. Impossible speed
    3. Static location while reporting movement
    4. Erratic patterns (constant jumps)
    """
    history = load_gps_history(device_id)

    if not history:
        # First point, can't detect spoofing yet
        save_gps_point(device_id, current_lat, current_lng)
        return False, "first_point", {}

    last_point = history[-1]
    last_lat = last_point["lat"]
    last_lng = last_point["lng"]
    last_ts = last_point["timestamp"]
    current_ts = time.time()

    time_diff_seconds = max(current_ts - last_ts, 0.1)  # Avoid division by zero
    distance_km = _haversine_km(last_lat, last_lng, current_lat, current_lng)

    # Calculate implied speed
    implied_speed_kmh = (distance_km / time_diff_seconds) * 3600

    details = {
        "distance_km": round(distance_km, 4),
        "time_diff_seconds": round(time_diff_seconds, 2),
        "implied_speed_kmh": round(implied_speed_kmh, 2),
        "reported_speed_kmh": reported_speed
    }

    # Check 1: Teleportation (moved too far too fast)
    if time_diff_seconds < 5 and distance_km > MAX_TELEPORT_DISTANCE_KM:
        return True, "teleportation_detected", details

    # Check 2: Impossible speed
    if implied_speed_kmh > MAX_REASONABLE_SPEED_KMH:
        return True, "impossible_speed", details

    # Check 3: Speed mismatch (reported vs calculated)
    if reported_speed is not None:
        speed_diff = abs(implied_speed_kmh - reported_speed)
        if speed_diff > 50 and reported_speed > 10:  # Allow some variance at low speeds
            details["speed_mismatch"] = round(speed_diff, 2)
            return True, "speed_mismatch", details

    # Check 4: Stationary spoof (same location repeated while claiming movement)
    if len(history) >= 5:
        recent_points = history[-5:]
        unique_locations = set()
        for p in recent_points:
            # Round to ~10m precision
            loc_key = (round(p["lat"], 4), round(p["lng"], 4))
            unique_locations.add(loc_key)

        if len(unique_locations) == 1 and reported_speed and reported_speed > 5:
            return True, "stationary_while_moving", details

    # Save this point for future checks
    save_gps_point(device_id, current_lat, current_lng, current_ts)

    return False, "valid", details


def validate_t2e_eligibility(device_info: dict, gps_data: dict) -> tuple[bool, str, dict]:
    """
    Full validation for T2E reward eligibility.

    Requirements:
    1. Must be Android Auto or Apple CarPlay device
    2. Must have wallet linked
    3. GPS must not be spoofed
    4. Must be a real-time trip

    Returns (is_eligible, reason, details)
    """
    # Step 1: Validate car platform
    platform_valid, platform_reason = validate_car_platform(device_info)
    if not platform_valid:
        return False, f"platform_invalid:{platform_reason}", {
            "required": "android_auto or carplay",
            "provided": device_info.get("platform")
        }

    # Step 2: Validate GPS data exists
    if not gps_data or gps_data.get("lat") is None or gps_data.get("lng") is None:
        return False, "no_gps_data", {}

    lat = float(gps_data["lat"])
    lng = float(gps_data["lng"])
    speed = gps_data.get("speed")

    # Step 3: Check for GPS spoofing
    device_id = device_info.get("device_id")
    is_spoofed, spoof_reason, spoof_details = detect_gps_spoofing(
        device_id, lat, lng, speed
    )

    if is_spoofed:
        # Flag the device
        data = load_json(GPS_SPOOF_FILE, {})
        if device_id in data:
            data[device_id]["spoof_flags"] = data[device_id].get("spoof_flags", 0) + 1
            save_json(GPS_SPOOF_FILE, data)

        return False, f"gps_spoofed:{spoof_reason}", spoof_details

    # Step 4: All checks passed
    return True, "eligible", {
        "device_id": device_id,
        "platform": device_info.get("platform"),
        "wallet": device_info.get("wallet_address"),
        "gps_valid": True
    }


# ─── Music / Tip Fee Philosophy ──────────────────────────────────────────────────
# Tips: Artist gets 100% of tip.  Sender pays network fee ON TOP.
# Fee split: 50% burned (deflationary), 50% to AI Agent wallet (IoT miner rewards).
# Music plays: Artist royalty paid from AI Agent pool (funded by fees).
MUSIC_TIP_FEE_RATE          = 0.005   # 0.5% network fee on tips (same as send_thr)
MUSIC_TIP_MIN_FEE           = 0.001   # Minimum fee in THR
FEE_AGENT_SHARE             = 0.50    # 50% of all network fees → AI Agent wallet
FEE_BURN_SHARE              = 0.50    # 50% of all network fees → burned (deflation)
# Legacy constants kept for backward compat in music telemetry session splits
MUSIC_REWARD_ARTIST_PERCENT = 0.80   # 80% to artist (from play telemetry sessions)
MUSIC_REWARD_NETWORK_PERCENT = 0.10  # 10% to network pool
MUSIC_REWARD_AI_PERCENT = 0.10       # 10% to AI/T2E pool

def distribute_music_reward(total_amount: float, artist_address: str, listener_address: str,
                            track_id: str, track_title: str = None, gps_data: dict = None,
                            duration_seconds: int = None, device_id: str = None) -> dict:
    """
    Distribute music play/tip rewards according to 80/10/10 split.

    - 80% to artist
    - 10% to network (validators/nodes)
    - 10% to AI pool (T2E for IoT miners, ASICs, data trainers)

    Also records training data contribution for T2E if GPS data provided.
    """
    if READ_ONLY or NODE_ROLE != "master":
        return {"ok": False, "error": "read_only_node"}

    if total_amount <= 0:
        return {"ok": False, "error": "invalid_amount"}

    # Calculate splits
    artist_amount = round(total_amount * MUSIC_REWARD_ARTIST_PERCENT, 6)
    network_amount = round(total_amount * MUSIC_REWARD_NETWORK_PERCENT, 6)
    ai_amount = round(total_amount * MUSIC_REWARD_AI_PERCENT, 6)

    # Ensure rounding doesn't lose/gain THR
    actual_total = artist_amount + network_amount + ai_amount
    if actual_total != total_amount:
        artist_amount = round(total_amount - network_amount - ai_amount, 6)

    ledger = load_json(LEDGER_FILE, {})
    chain = load_json(CHAIN_FILE, [])
    tx_id = f"MUSIC-TELEMETRY-{int(time.time())}-{secrets.token_hex(4)}"

    # Credit artist (80%)
    ledger[artist_address] = round(float(ledger.get(artist_address, 0)) + artist_amount, 6)

    # Credit network pool (10%)
    credit_network_pool(network_amount, source="music_play")

    # Credit AI pool (10%) for T2E distribution
    credit_ai_pool(ai_amount, music_tip_amount=total_amount)

    save_json(LEDGER_FILE, ledger)

    # Create unified transaction record
    tx = {
        "type": "music_play_reward",
        "category": "music_stream",
        "track_id": track_id,
        "track_title": track_title or track_id,
        "listener": listener_address,
        "artist": artist_address,
        "total_amount": total_amount,
        "reward_split": {
            "artist": artist_amount,
            "network": network_amount,
            "ai_t2e": ai_amount
        },
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "tx_id": tx_id,
        "status": "confirmed",
        "gps_recorded": bool(gps_data),
        "duration_seconds": duration_seconds
    }

    if gps_data:
        tx["gps_data"] = gps_data

    chain.append(tx)
    save_json(CHAIN_FILE, chain)

    # Record T2E training contribution if GPS data provided (driver training)
    if gps_data and listener_address:
        effective_device_id = device_id or f"LISTENER-{listener_address[:16]}"
        record_training_contribution(
            device_id=effective_device_id,
            wallet_address=listener_address,
            data_type="music_telemetry",
            data_points=1,
            gps_data=gps_data
        )

    logger.info(f"[MUSIC_REWARD] Distributed {total_amount} THR: "
                f"artist={artist_amount}, network={network_amount}, ai={ai_amount} "
                f"for track {track_id}")

    return {
        "ok": True,
        "tx_id": tx_id,
        "total_amount": total_amount,
        "splits": {
            "artist": artist_amount,
            "network": network_amount,
            "ai_t2e": ai_amount
        },
        "artist_address": artist_address,
        "t2e_recorded": bool(gps_data)
    }


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def record_ai_interaction(
    session_id: str | None,
    user_wallet: str | None,
    provider: str,
    model: str,
    prompt: str,
    output: str,
    tokens_input: int,
    tokens_output: int,
    cost_usd: float,
    latency_ms: int,
    ai_credits_spent: float,
    feedback: dict | None = None,
    metadata: dict | None = None,
    success: bool | None = None,
    task_type: str | None = None,
    routing: dict | None = None,
    hallucination_flags: list | None = None,
    user_rating: float | None = None,
) -> dict:
    ts_ms = int(time.time() * 1000)
    entry = {
        "id": str(uuid.uuid4()),
        "timestamp": ts_ms,
        "session_id": session_id,
        "user_wallet": user_wallet,
        "provider": provider,
        "model": model,
        "input_hash": _sha256_hex(prompt or ""),
        "output_hash": _sha256_hex(output or ""),
        "tokens_input": int(tokens_input or 0),
        "tokens_output": int(tokens_output or 0),
        "cost_usd": float(cost_usd or 0.0),
        "latency_ms": int(latency_ms or 0),
        "ai_credits_spent": float(ai_credits_spent or 0.0),
        "feedback": feedback
        if feedback is not None
        else {"score": None, "tags": []},
        "eval": {"auto_score": None, "notes": None},
        "metadata": metadata or {},
        "success": bool(success) if success is not None else _status_is_success((metadata or {}).get("status")),
        "task_type": task_type,
        "routing": routing or {},
        "hallucination_flags": hallucination_flags or (metadata or {}).get("hallucination_flags") or [],
        "user_rating": user_rating if user_rating is not None else (feedback or {}).get("score"),
    }

    preview = (output or "")[:80]
    if preview:
        entry["preview"] = preview

    append_ai_interaction(entry)
    try:
        if "create_ai_transfer_from_ledger_entry" in globals():
            create_ai_transfer_from_ledger_entry(entry)
        else:
            logger.warning("AI transfer handler missing; skipping entry", extra={"provider": provider, "model": model})
    except Exception:
        logger.exception("Failed to create AI transfer entry", extra={"provider": provider, "model": model})
    return entry


def _filter_ai_interactions(
    interactions: list[dict],
    provider: str | None = None,
    model: str | None = None,
    wallet: str | None = None,
    from_ts: int | None = None,
    to_ts: int | None = None,
) -> list[dict]:
    filtered = []
    for entry in interactions:
        if provider and str(entry.get("provider", "")) != provider:
            continue
        if model and str(entry.get("model", "")) != model:
            continue
        if wallet and str(entry.get("user_wallet", "")) != wallet:
            continue
        ts_raw = entry.get("timestamp")
        try:
            ts_val = int(ts_raw)
        except Exception:
            ts_val = None

        if from_ts is not None and ts_val is not None and ts_val < from_ts:
            continue
        if to_ts is not None and ts_val is not None and ts_val > to_ts:
            continue
        filtered.append(entry)
    return filtered


def _summarize_ai_metrics(interactions: list[dict]) -> dict:
    summary: dict[str, dict] = {}
    for entry in interactions:
        key = f"{entry.get('provider', 'unknown')}:{entry.get('model', 'unknown')}"
        bucket = summary.setdefault(
            key,
            {
                "calls": 0,
                "avg_latency_ms": 0.0,
                "avg_cost_usd": 0.0,
                "avg_feedback_score": None,
                "success_rate": 0.0,
            },
        )

        bucket["calls"] += 1
        bucket["avg_latency_ms"] += float(entry.get("latency_ms") or 0.0)
        bucket["avg_cost_usd"] += float(entry.get("cost_usd") or 0.0)
        bucket["success_rate"] += 1.0 if entry.get("success") else 0.0

        fb_score = None
        fb = entry.get("feedback") or {}
        try:
            fb_score = int(fb.get("score"))
        except Exception:
            fb_score = None

        if fb_score is not None:
            if bucket["avg_feedback_score"] is None:
                bucket["avg_feedback_score"] = 0.0
            bucket["avg_feedback_score"] += float(fb_score)

    for bucket in summary.values():
        calls = max(1, bucket["calls"])
        bucket["avg_latency_ms"] = bucket["avg_latency_ms"] / calls
        bucket["avg_cost_usd"] = bucket["avg_cost_usd"] / calls
        bucket["success_rate"] = bucket["success_rate"] / calls
        if bucket["avg_feedback_score"] is not None:
            bucket["avg_feedback_score"] = bucket["avg_feedback_score"] / calls

    return {"by_model": summary}


def _aggregate_model_metrics(interactions: list[dict]) -> dict:
    metrics: dict[str, dict] = {}

    for entry in interactions:
        key = f"{entry.get('provider', 'unknown')}:{entry.get('model', 'unknown')}"
        bucket = metrics.setdefault(
            key,
            {
                "calls": 0,
                "successes": 0,
                "latency_total": 0.0,
                "cost_total": 0.0,
                "hallucination_flags": Counter(),
                "rating_total": 0.0,
                "rating_count": 0,
            },
        )

        bucket["calls"] += 1
        bucket["latency_total"] += float(entry.get("latency_ms") or 0.0)
        bucket["cost_total"] += float(entry.get("cost_usd") or 0.0)
        if entry.get("success") is True or _status_is_success((entry.get("metadata") or {}).get("status")):
            bucket["successes"] += 1

        for flag in entry.get("hallucination_flags") or []:
            bucket["hallucination_flags"][str(flag)] += 1

        rating_val = entry.get("user_rating")
        if rating_val is None:
            fb = entry.get("feedback") or {}
            try:
                rating_val = float(fb.get("score")) if fb.get("score") is not None else None
            except Exception:
                rating_val = None
        if rating_val is not None:
            bucket["rating_total"] += float(rating_val)
            bucket["rating_count"] += 1

    result: dict[str, dict] = {}
    for key, bucket in metrics.items():
        calls = max(bucket.get("calls", 0), 1)
        hallucination_flags = bucket.get("hallucination_flags", Counter())
        result[key] = {
            "success_rate": bucket.get("successes", 0) / calls,
            "avg_cost": bucket.get("cost_total", 0.0) / calls,
            "avg_latency": bucket.get("latency_total", 0.0) / calls,
            "hallucination_flags": dict(hallucination_flags),
            "user_rating": (bucket.get("rating_total", 0.0) / bucket.get("rating_count", 1))
            if bucket.get("rating_count")
            else None,
            "calls": bucket.get("calls", 0),
        }

    return result


# ─── LIGHTWEIGHT CHAIN CACHE ────────────────────────────────────────────────
# Mining/miner support endpoints are latency-sensitive and should not block on
# repeated full-chain reads.  Keep a simple mtime-based cache for the chain and
# re-use derived views (e.g., reward-bearing blocks).
CHAIN_CACHE = {
    "mtime": 0.0,
    "chain": [],
    "reward_blocks": [],
}


def load_chain_cached():
    try:
        mtime = os.path.getmtime(CHAIN_FILE)
    except OSError:
        mtime = 0
    if CHAIN_CACHE["chain"] and CHAIN_CACHE["mtime"] == mtime:
        return CHAIN_CACHE["chain"]

    chain = load_json(CHAIN_FILE, [])
    reward_blocks = [b for b in chain if isinstance(b, dict) and b.get("reward") is not None]
    CHAIN_CACHE.update({"mtime": mtime, "chain": chain, "reward_blocks": reward_blocks})
    return chain


def get_reward_blocks():
    if CHAIN_CACHE["reward_blocks"]:
        return CHAIN_CACHE["reward_blocks"]
    load_chain_cached()
    return CHAIN_CACHE["reward_blocks"]

def load_mempool():
    return load_json(MEMPOOL_FILE, [])

def save_mempool(pool):
    save_json(MEMPOOL_FILE, pool)


def get_mempool_len_cached() -> int:
    now = time.time()
    if now - MEMPOOL_COUNT_CACHE.get("ts", 0.0) < 2.0:
        return int(MEMPOOL_COUNT_CACHE.get("count", 0))
    count = len(load_mempool())
    MEMPOOL_COUNT_CACHE.update({"ts": now, "count": count})
    return count


def load_tx_log():
    """Load the normalized transaction ledger (persistent across resets)."""
    return load_json(TX_LOG_FILE, [])


def save_tx_log(txs):
    save_json(TX_LOG_FILE, txs)


def _canonical_kind(kind_raw: str) -> str:
    """Map heterogeneous kind/type values to a canonical taxonomy.

    Default THR value uses ``thr_transfer`` instead of the generic ``transfer``
    so filters can distinguish native sends from token transfers without
    heuristics.
    """

    lookup = {
        "transfer": "thr_transfer",
        "thr_transfer": "thr_transfer",
        "block": "block",
        "block_mined": "block",
        "mining": "mining_reward",
        "mining_reward": "mining_reward",
        "mined": "mining_reward",
        "block_reward": "mining_reward",
        "pool_swap": "swap",
        "swap": "swap",
        "token_transfer": "token_transfer",
        "send_token": "token_transfer",
        "receive_token": "token_transfer",
        "bridge": "bridge",
        "bridge_withdraw_request": "bridge",
        "bridge_deposit_detected": "bridge",
        "bridge_deposit": "bridge",
        "bridge_withdraw": "bridge",
        "bridge_in": "bridge",
        "bridge_out": "bridge",
        "crosschain": "bridge",
        "l2e_reward": "l2e",
        "l2e": "l2e",
        "credits_consume": "ai_credits",
        "service_payment": "ai_credits",
        "ai_knowledge": "ai_credits",
        "ai_credit": "ai_credits",
        "ai_credits": "ai_credits",
        "ai_credits_earned": "ai_credits",
        "ai_credits_spent": "ai_credits",
        "ai_credits_refund": "ai_credits",
        "mail_attestation": "mail_attestation",
        "referral_earning": "referral_earning",
        "ai_job_created": "architect_ai_jobs",
        "ai_job_progress": "architect_ai_jobs",
        "ai_job_completed": "architect_ai_jobs",
        "ai_job_reward": "architect_ai_jobs",
        "architect_payment": "architect_ai_jobs",  # PR-4: Normalize architect taxonomy
        "architect_ai_jobs": "architect_ai_jobs",  # PR-4: Normalize architect taxonomy
        "iot": "iot",
        "iot_parking": "parking",
        "iot_parking_reservation": "parking",
        "iot_autopilot": "autopilot",
        "token_mint": "mint",
        "token_burn": "burn",
        "music_offline_tip": "music",
        "music_tip": "music",
        "music_play_reward": "music_stream",
        "music_stream": "music_stream",
        "music_royalty": "music_royalty",
        "music_track_add": "music",  # PR-5: Music/Playlists canonical kinds
        "playlist_create": "music",  # PR-5: Music/Playlists canonical kinds
        "playlist_add_track": "music",  # PR-5: Music/Playlists canonical kinds
        "playlist_remove_track": "music",  # PR-5: Music/Playlists canonical kinds
        "playlist_reorder": "music",  # PR-5: Music/Playlists canonical kinds
        "t2e_reward": "t2e_reward_thr",  # Phase 5: Train-to-Earn rewards (THR)
        "train_reward": "t2e_reward_thr",  # Phase 5: Train-to-Earn alias
        "network_reward": "network_reward",  # Phase 5: Network pool rewards
        "validator_reward": "network_reward",  # Phase 5: Validator rewards alias
        "ai_reward": "ai_reward",  # AI pool distribution
        "nft_mint": "nft_mint",
        "nft_sale": "nft_sale",
        "nft_burn": "nft_burn",
        "pool_create": "liquidity",
        "pool_add_liquidity": "liquidity",
        "pool_remove_liquidity": "liquidity",
        "liquidity_add": "liquidity",
        "liquidity_remove": "liquidity",
        # Fiat gateway operations
        "fiat_buy": "fiat_onramp",
        "fiat_deposit": "fiat_onramp",
        "fiat_onramp": "fiat_onramp",
        "fiat_sell_request": "fiat_offramp",
        "fiat_withdrawal": "fiat_offramp",
        "fiat_offramp": "fiat_offramp",
        "gateway": "gateway",
        "iot_purchase": "gateway",
    }
    kind = (kind_raw or "thr_transfer").lower()
    return lookup.get(kind, kind or "thr_transfer")


def _sanitize_asset_symbol(symbol: str, fallback: str = "THR") -> str:
    sym = (symbol or "").upper().strip()
    if not sym or sym == "TOKEN":
        return fallback
    return sym


def _resolve_token_meta(symbol: str) -> dict:
    """Return canonical token metadata with decimals and supply hints."""
    sym = _sanitize_asset_symbol(symbol)
    catalog = get_all_tokens()
    for t in catalog:
        if (t.get("symbol") or "").upper() == sym:
            meta = {
                "symbol": sym,
                "decimals": t.get("decimals", 6),
                "decimals_is_default": t.get("decimals") is None,
                "total_supply": t.get("total_supply"),
                "name": t.get("name") or sym,
                "creator": t.get("creator") or t.get("owner"),
                "created_at": t.get("created_at"),
                "holders_count": t.get("holders_count"),
            }
            if meta["decimals"] is None:
                meta["decimals"] = 6
                meta["decimals_is_default"] = True
            return meta

    return {"symbol": sym, "decimals": 6, "decimals_is_default": True}


def _normalize_tx_for_display(tx: dict) -> dict | None:
    """Normalize heterogeneous TX records for viewer/wallet consumption.

    Returns a dict with a stable schema: tx_id, kind, asset, amount, from, to,
    fee_burned, status, note, meta, timestamp. Compatibility aliases (type,
    token_symbol, amount_out, token_out) are preserved for existing templates.
    """
    if not isinstance(tx, dict):
        return None

    tx_type_raw = (tx.get("type") or tx.get("kind") or "transfer").lower()
    status = tx.get("status") or "confirmed"
    timestamp = tx.get("timestamp") or ""
    tx_id = tx.get("tx_id") or tx.get("hash") or tx.get("id") or tx.get("bridge_id")

    amount_raw = tx.get("amount_raw")
    if isinstance(amount_raw, str):
        try:
            amount_raw = float(amount_raw)
        except Exception:
            pass
    amount = float(tx.get("amount", 0.0) or 0.0)
    asset_symbol = _sanitize_asset_symbol(tx.get("token_symbol") or tx.get("symbol") or tx.get("asset") or "THR")
    token_meta = _resolve_token_meta(asset_symbol)
    decimals = token_meta.get("decimals", 6)
    fee = float(tx.get("fee_burned", 0.0) or tx.get("fee", 0.0) or 0.0)

    parties: set[str] = set()
    for key in (
        "from",
        "to",
        "trader",
        "payer",
        "receiver",
        "address",
        "wallet",
        "student",
        "user",
        "sender",
        "driver",
        "owner",
    ):
        val = tx.get(key)
        if val:
            parties.add(val)

    kind = _canonical_kind(tx_type_raw)

    meta: dict[str, Any] = {}
    reject_reason = tx.get("reject_reason") or tx.get("reason")
    if reject_reason:
        meta["reject_reason"] = reject_reason
    pool_event = tx.get("pool_event") or tx.get("event") if isinstance(tx.get("pool_event") or tx.get("event"), dict) else None
    if pool_event:
        meta["pool_event"] = pool_event
        meta["event_type"] = tx.get("event_type")

    norm = {
        "tx_id": tx_id or "",  # will be filled later if missing
        "kind": kind,
        "type": kind,  # backward compatible alias for templates
        "from": tx.get("from")
        or tx.get("trader")
        or tx.get("payer")
        or tx.get("address")
        or tx.get("sender")
        or tx.get("driver")
        or tx.get("owner"),
        "to": tx.get("to") or tx.get("receiver") or tx.get("wallet") or tx.get("destination"),
        "amount_raw": amount_raw if amount_raw is not None else None,
        "amount": amount,
        "fee_burned": fee,
        "timestamp": timestamp,
        "status": status,
        "note": tx.get("note") or tx.get("preview") or tx.get("description"),
        "token_symbol": asset_symbol,
        "asset": asset_symbol,
        "meta": meta,
        "reject_reason": reject_reason,
        "parties": sorted(parties),
        "decimals": decimals,
        "decimals_is_default": token_meta.get("decimals_is_default", False),
        "display_amount": amount,
        "asset_symbol": asset_symbol,
    }

    if kind == "transfer" and asset_symbol == "THR":
        norm["token_symbol"] = None
        norm["asset"] = "THR"
        norm["asset_symbol"] = "THR"

    # Apply decimals to the display amount if we have a raw value
    if amount_raw is not None:
        try:
            norm["display_amount"] = float(amount_raw) / (10 ** decimals)
            norm["amount"] = norm["display_amount"]
        except Exception:
            pass

    # Token transfers
    if tx_type_raw in ("token_transfer", "send_token", "receive_token"):
        norm["kind"] = norm["type"] = "token_transfer"
        norm["token_symbol"] = _sanitize_asset_symbol(tx.get("token_symbol") or tx.get("symbol") or asset_symbol)
        norm["asset"] = norm["token_symbol"]
        norm["fee_burned"] = float(tx.get("fee_burned_thr", fee) or 0.0)
        token_meta = _resolve_token_meta(norm["asset"])
        norm["decimals"] = token_meta.get("decimals", decimals)
        norm["decimals_is_default"] = token_meta.get("decimals_is_default", False)
        norm["asset_symbol"] = norm["asset"]
        if norm.get("amount_raw") is not None:
            try:
                norm["display_amount"] = float(norm["amount_raw"]) / (10 ** norm["decimals"])
                norm["amount"] = norm["display_amount"]
            except Exception:
                pass
        cross_chain = bool(tx.get("cross_chain") or tx.get("is_cross_chain") or tx.get("bridge_tx") or tx.get("origin_chain") or tx.get("chain"))
        chain_name = tx.get("chain") or tx.get("origin_chain") or tx.get("source_chain") or "thronos"
        norm.setdefault("meta", {})
        if isinstance(norm["meta"], dict):
            norm["meta"].setdefault("token_symbol", norm["asset"])
            norm["meta"].setdefault("decimals", norm["decimals"])
            norm["meta"].setdefault("cross_chain", cross_chain)
            norm["meta"].setdefault("chain", chain_name)
            if token_meta.get("logo_url"):
                norm["meta"].setdefault("logo_url", token_meta.get("logo_url"))
        norm.setdefault("note", f"Token transfer {norm.get('display_amount', norm.get('amount', 0))} {norm['asset']}")

    # Swap / pool swap
    if tx_type_raw in ("pool_swap", "swap"):
        event_payload = meta.get("pool_event") or {}
        amount_in = float(event_payload.get("in_amount", tx.get("amount_in", tx.get("amount", 0.0))) or 0.0)
        amount_out = float(event_payload.get("out_amount", tx.get("amount_out", tx.get("received_amount", 0.0))) or 0.0)
        token_in = _sanitize_asset_symbol(event_payload.get("in_token") or tx.get("token_in") or tx.get("token_symbol") or tx.get("symbol") or "THR")
        token_out = _sanitize_asset_symbol(event_payload.get("out_token") or tx.get("token_out") or tx.get("to_symbol") or "WBTC")

        norm.update({
            "kind": "swap",
            "type": "swap",
            "subtype": "swap",
            "token_symbol": token_in,
            "asset": token_in,
            "amount": amount_in,
            "amount_out": amount_out,
            "amounts": [
                {"symbol": token_in, "amount": amount_in},
                {"symbol": token_out, "amount": amount_out},
            ],
            "token_out": token_out,
            "symbol_in": token_in,
            "symbol_out": token_out,
            "note": norm.get("note") or f"Swap {amount_in:.6f} {token_in} → {amount_out:.6f} {token_out}",
            "display_amount": amount_in,
            "asset_symbol": token_in,
        })
        out_meta = _resolve_token_meta(token_out)
        out_decimals = out_meta.get("decimals", decimals)
        norm["meta"].update({
            "pool_id": tx.get("pool_id"),
            "amount_in": amount_in,
            "amount_out": amount_out,
            "token_in": token_in,
            "token_out": token_out,
            "pair": f"{token_in}/{token_out}",
            "amount_out_raw": tx.get("amount_out_raw"),
            "amounts": [
                {"symbol": token_in, "amount": amount_in},
                {"symbol": token_out, "amount": amount_out},
            ],
            "fee": event_payload.get("fee", tx.get("fee")),
            "price_impact": event_payload.get("price_impact", tx.get("price_impact")),
            "reserves_after": event_payload.get("reserves_after"),
            "symbol_in": token_in,
            "symbol_out": token_out,
        })
        if tx.get("amount_out_raw") is not None:
            try:
                norm["meta"]["amount_out_display"] = float(tx.get("amount_out_raw")) / (10 ** out_decimals)
            except Exception:
                pass
        if tx.get("trader"):
            norm["from"] = tx.get("trader")
            norm["to"] = tx.get("trader")

    if tx_type_raw in ("pool_add_liquidity", "pool_remove_liquidity", "liquidity_add", "liquidity_remove"):
        event_payload = meta.get("pool_event") or {}
        if tx_type_raw in ("pool_add_liquidity", "liquidity_add"):
            amount_in = float(event_payload.get("amountA", tx.get("amount_in", tx.get("added_a", 0.0))) or 0.0)
            amount_out = float(event_payload.get("amountB", tx.get("amount_out", tx.get("added_b", 0.0))) or 0.0)
            shares = float(event_payload.get("lp_minted", tx.get("shares_minted", 0.0)) or 0.0)
        else:
            amount_in = float(event_payload.get("outA", tx.get("amount_in", tx.get("withdrawn_a", 0.0))) or 0.0)
            amount_out = float(event_payload.get("outB", tx.get("amount_out", tx.get("withdrawn_b", 0.0))) or 0.0)
            shares = float(event_payload.get("lp_burned", tx.get("shares_burned", 0.0)) or 0.0)
        token_in = _sanitize_asset_symbol(tx.get("symbol_in") or tx.get("token_a") or event_payload.get("tokenA") or "THR")
        token_in2 = _sanitize_asset_symbol(tx.get("symbol_in2") or tx.get("token_b") or event_payload.get("tokenB") or "TOKEN")
        amounts = tx.get("amounts") or event_payload.get("amounts") or [
            {"symbol": token_in, "amount": amount_in},
            {"symbol": token_in2, "amount": amount_out},
        ]
        norm["amount"] = amount_in
        norm["amount_out"] = amount_out
        norm["amounts"] = amounts
        norm["subtype"] = "add_liq" if tx_type_raw in ("pool_add_liquidity", "liquidity_add") else "remove_liq"
        norm["meta"].update({
            "pool_id": tx.get("pool_id"),
            "amount_in": amount_in,
            "amount_out": amount_out,
            "amount_a": amount_in,
            "amount_b": amount_out,
            "shares": shares,
            "token_in": token_in,
            "token_out": token_in2,
            "amounts": amounts,
            "pair": event_payload.get("pair") or f"{token_in}/{token_in2}",
            "reserves": event_payload.get("reserves"),
            "reserves_after": event_payload.get("reserves_after"),
        })

    # Bridge transfers
    if tx_type_raw.startswith("bridge") or tx_type_raw == "bridge":
        norm["kind"] = norm["type"] = "bridge"
        norm["asset"] = (tx.get("token") or asset_symbol or "THR").upper()
        norm["token_symbol"] = norm["asset"]
        norm["meta"].update({
            "btc_amount": tx.get("btc_amount") or tx.get("btc"),
            "thr_amount": tx.get("thr_amount") or tx.get("thr"),
        })

    # L2E rewards
    if tx_type_raw.startswith("l2e"):
        norm["kind"] = norm["type"] = "l2e"
        norm["asset"] = "L2E"
        norm["token_symbol"] = "L2E"
        norm["display_amount"] = amount or tx.get("reward", 0)

    if tx_type_raw == "mail_attestation":
        details_payload = tx.get("details") if isinstance(tx.get("details"), dict) else {}
        tenant_id = tx.get("tenantId") or details_payload.get("tenantId")
        order_id = tx.get("orderId") or details_payload.get("orderId")
        mail_subject = tx.get("subject") or details_payload.get("subject")
        mail_hash = tx.get("mail_attestation_hash")

        norm["kind"] = norm["type"] = "mail_attestation"
        norm["asset"] = "MAIL"
        norm["token_symbol"] = "MAIL"
        norm["is_system"] = True
        norm["meta"].update({
            "tenantId": tenant_id,
            "orderId": order_id,
            "subject": mail_subject,
            "mailHash": mail_hash,
        })
        norm["tenantId"] = tenant_id
        norm["orderId"] = order_id
        norm["subject"] = mail_subject
        norm["mailHash"] = mail_hash
        norm["display_amount"] = 0.0

    if tx_type_raw == "referral_earning" or kind == "referral_earning" or (tx.get("kind") or "").lower() == "referral_earning":
        details_payload = tx.get("details") if isinstance(tx.get("details"), dict) else {}
        norm["kind"] = norm["type"] = "referral_earning"
        norm["asset"] = "REF"
        norm["token_symbol"] = "REF"
        norm["is_system"] = True
        norm["amount"] = 0.0
        norm["display_amount"] = 0.0
        norm["meta"].update({
            "tenantId": details_payload.get("tenantId") or tx.get("tenantId"),
            "refCode": details_payload.get("refCode") or tx.get("refCode"),
            "amountFiat": details_payload.get("amountFiat"),
            "currency": details_payload.get("currency"),
            "source": details_payload.get("source"),
            "externalId": details_payload.get("externalId"),
        })

    # AI credits / services
    if tx_type_raw in ("credits_consume", "service_payment", "ai_knowledge", "ai_credit", "ai_credits", "ai_credits_earned", "ai_credits_spent", "ai_credits_refund") and (tx.get("kind") or "").lower() != "referral_earning":
        norm["kind"] = norm["type"] = "ai_credits"
        norm["asset"] = norm.get("token_symbol") or asset_symbol
        norm["display_amount"] = amount
        norm["meta"].update({
            "credits_delta": tx.get("credits_delta", amount),
            "session_id": tx.get("session_id"),
            "reason": tx.get("reason"),
            "model": tx.get("model"),
            "tokens_used": tx.get("tokens_used"),
            "job_id": tx.get("job_id"),
            "message_id": tx.get("message_id"),
        })

    if tx_type_raw in ("ai_job_created", "ai_job_progress", "ai_job_completed", "ai_job_reward"):
        norm["kind"] = norm["type"] = tx_type_raw
        norm["meta"].update({
            "job_id": tx.get("job_id"),
            "files_count": tx.get("files_count"),
            "bytes_total": tx.get("bytes_total") or tx.get("bytes"),
            "bytes_done": tx.get("bytes_done"),
            "pct": tx.get("pct"),
            "reward_thr": tx.get("reward_thr"),
            "pricing_meta": tx.get("pricing_meta"),
            "client_address": tx.get("client_address"),
            "artifacts": tx.get("artifacts"),
            "file_hash": tx.get("file_hash"),
        })

    # Coinbase fallback id
    if not tx_id and tx_type_raw == "coinbase":
        norm["tx_id"] = f"COINBASE-{tx.get('height')}"

    # Fill missing parties from known participants if they were captured
    if not norm.get("from") and parties:
        norm["from"] = next(iter(parties))
    if not norm.get("to") and parties:
        norm["to"] = next(reversed(sorted(parties))) if len(parties) > 1 else norm.get("from")

    if not norm.get("tx_id"):
        payload = f"{kind}:{norm.get('from','')}-{norm.get('to','')}-{timestamp}-{amount}"
        norm["tx_id"] = hashlib.sha256(payload.encode()).hexdigest()[:16]

    return norm


def _apply_legacy_ai_job_backfill(raw: dict) -> dict:
    if not isinstance(raw, dict):
        return raw
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    note = (raw.get("note") or raw.get("description") or "").lower()
    tx_id = str(raw.get("tx_id") or "")
    raw_type = (raw.get("type") or raw.get("kind") or "").lower()
    has_job_id = bool(meta.get("job_id") or raw.get("job_id"))
    is_architect = bool(meta.get("architect") is True)
    is_ai_prefixed = tx_id.startswith("AI-")
    is_ai_wallet = raw.get("to") == AI_WALLET_ADDRESS and "architect" in note
    if has_job_id or is_architect or is_ai_prefixed or is_ai_wallet:
        meta = {**meta}
        if raw.get("job_id") and not meta.get("job_id"):
            meta["job_id"] = raw.get("job_id")
        meta.setdefault("architect", True)
        if raw_type not in {"ai_job_created", "ai_job_progress", "ai_job_completed", "ai_job_reward"}:
            raw = {**raw, "type": "ai_job_reward", "kind": "ai_job_reward"}
        raw = {**raw, "meta": meta}
    return raw


def _apply_legacy_liquidity_backfill(raw: dict) -> dict:
    if not isinstance(raw, dict):
        return raw
    raw_type = (raw.get("type") or raw.get("kind") or "").lower()
    if raw_type not in {"pool_add_liquidity", "pool_remove_liquidity", "liquidity_add", "liquidity_remove"}:
        return raw
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    if raw.get("amounts") or meta.get("amounts"):
        return raw
    token_a = _sanitize_asset_symbol(raw.get("token_a") or raw.get("symbol_in") or meta.get("tokenA") or "THR")
    token_b = _sanitize_asset_symbol(raw.get("token_b") or raw.get("symbol_in2") or meta.get("tokenB") or "TOKEN")
    if raw_type in ("pool_add_liquidity", "liquidity_add"):
        amount_a = float(raw.get("added_a") or raw.get("amount_in") or meta.get("amountA") or 0.0)
        amount_b = float(raw.get("added_b") or raw.get("amount_in2") or meta.get("amountB") or 0.0)
    else:
        amount_a = float(raw.get("withdrawn_a") or raw.get("amount_in") or meta.get("outA") or 0.0)
        amount_b = float(raw.get("withdrawn_b") or raw.get("amount_in2") or meta.get("outB") or 0.0)
    amounts = [
        {"symbol": token_a, "amount": amount_a},
        {"symbol": token_b, "amount": amount_b},
    ]
    meta = {**meta, "amounts": amounts, "tokenA": token_a, "tokenB": token_b}
    raw = {**raw, "amounts": amounts, "meta": meta}
    return raw


def _seed_tx_log_from_chain() -> list[dict]:
    """Ensure the tx ledger contains legacy chain entries (deduped)."""

    ledger = load_tx_log()
    seen = {entry.get("tx_id") or entry.get("hash") for entry in ledger if isinstance(entry, dict)}
    chain = load_json(CHAIN_FILE, [])

    updated = False
    for raw in chain:
        raw = _apply_legacy_ai_job_backfill(raw)
        raw = _apply_legacy_liquidity_backfill(raw)
        norm = _normalize_tx_for_display(raw)
        if not norm:
            continue
        tx_id = norm.get("tx_id")
        if tx_id and tx_id in seen:
            continue
        ledger.append(norm)
        if tx_id:
            seen.add(tx_id)
        updated = True

    if updated:
        ledger.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
        save_tx_log(ledger)

    return ledger


def persist_normalized_tx(raw_tx: dict, status_override: str | None = None):
    """Store or update a normalized tx record in the persistent log."""

    norm = _normalize_tx_for_display(raw_tx)
    if not norm:
        return

    if status_override:
        norm["status"] = status_override

    ledger = load_tx_log()
    replaced = False
    for idx, existing in enumerate(ledger):
        if existing.get("tx_id") == norm.get("tx_id"):
            merged = existing.copy()
            merged.update(norm)
            ledger[idx] = merged
            replaced = True
            break

    if not replaced:
        ledger.append(norm)

    ledger.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
    save_tx_log(ledger)


def _pick_fiat_validator() -> dict:
    """
    Select an active miner/ASIC from recent blocks to act as validator
    for fiat gateway transactions.  This ensures all fiat on-chain entries
    carry a miner witness signature for security and auditability.

    Returns a dict with validator address, block height and a deterministic
    signature (HMAC-SHA256 over tx metadata keyed by ADMIN_SECRET).
    Falls back to a stable GATEWAY_ADDRESS if no recent miners exist.
    """
    try:
        chain = load_json(CHAIN_FILE, [])
        # Scan the last 50 entries for recent miner addresses
        recent_blocks = [
            b for b in chain[-50:]
            if isinstance(b, dict) and b.get("reward") is not None
        ]
        miner_addresses = [
            b.get("thr_address") or b.get("miner_address")
            for b in recent_blocks
            if b.get("thr_address") or b.get("miner_address")
        ]
        if miner_addresses:
            # Pick deterministically from timestamp so it's reproducible
            idx = int(time.time() // 60) % len(miner_addresses)
            validator_addr = miner_addresses[idx]
            validator_height = recent_blocks[idx].get("height") or len(chain)
        else:
            validator_addr = GATEWAY_ADDRESS
            validator_height = len(chain)
    except Exception:
        validator_addr = GATEWAY_ADDRESS
        validator_height = 0

    return {
        "validator": validator_addr,
        "validator_height": validator_height,
        "validator_type": "miner_asic" if validator_addr != GATEWAY_ADDRESS else "gateway_node",
    }


def _sign_fiat_tx(tx: dict) -> str:
    """
    Produce a deterministic HMAC-SHA256 witness signature for a fiat
    transaction.  The signature covers tx_id + amount + wallet + timestamp
    keyed by ADMIN_SECRET, giving miners/ASICs a verifiable stamp.
    """
    payload = ":".join([
        str(tx.get("tx_id", "")),
        str(tx.get("amount", "")),
        str(tx.get("fiat_amount", "")),
        str(tx.get("to") or tx.get("from", "")),
        str(tx.get("timestamp", "")),
    ])
    return hmac.new(
        ADMIN_SECRET.encode(),
        payload.encode(),
        hashlib.sha256,
    ).hexdigest()


# ─── Token & Pool Helpers ────────────────────────────────────────────

def load_tokens():
    """Load the list of issued tokens from ``TOKENS_FILE``."""
    return load_json(TOKENS_FILE, [])

def save_tokens(tokens):
    """Persist the list of tokens to ``TOKENS_FILE``."""
    save_json(TOKENS_FILE, tokens)

def load_token_balances():
    """Load token balances per address per symbol."""
    return load_json(TOKEN_BALANCES_FILE, {})

def save_token_balances(balances):
    save_json(TOKEN_BALANCES_FILE, balances)

def load_pools():
    """Load all Thronos-native AMM pools from ``POOLS_FILE`` (pools.json).

    NOTE — the codebase has **two** distinct pool ledgers, by design:

    * ``POOLS_FILE`` (``pools.json``) — legacy Thronos-native AMM. Pairs live
      on-chain via ledger accounting: THR ↔ JAM, THR ↔ WBTC, THR ↔ USDT native.
      Used by the legacy pool UI (JAM/THR card, WBTC/THR card).
    * ``POOL_LIQUIDITY_LEDGER_FILE`` (``pool_liquidity_ledger.json``) — new
      Pythia cross-chain AMM. Pairs sit half on Thronos (THR side) and half
      on an external chain (USDT-on-BSC, USDC-on-Base), matched by the
      pool deposit watcher. Used by the Pythia AMM section of the pool UI.

    These serve different domains and are NOT interchangeable. When adding
    a feature, pick the ledger that matches the pool's chain topology.
    """
    return load_json(POOLS_FILE, [])

def save_pools(pools):
    """Persist to ``POOLS_FILE`` — legacy Thronos-native AMM. See ``load_pools``."""
    save_json(POOLS_FILE, pools)


def get_all_pools():
    return load_pools()


SWAP_BLOCKED_SYMBOLS = {"GENESIS", "SYSTEM", "BURN"}


def is_swap_symbol_allowed(symbol: str) -> bool:
    sym = _sanitize_asset_symbol(symbol)
    if not sym or sym in SWAP_BLOCKED_SYMBOLS:
        return False
    return any(tok.get("symbol") == sym for tok in get_all_tokens())


def get_pool_for_pair(token_a: str, token_b: str) -> tuple[dict | None, bool]:
    token_a = _sanitize_asset_symbol(token_a)
    token_b = _sanitize_asset_symbol(token_b)
    pools = load_pools()
    for pool in pools:
        a = _sanitize_asset_symbol(pool.get("token_a"))
        b = _sanitize_asset_symbol(pool.get("token_b"))
        if a == token_a and b == token_b:
            return pool, True
        if a == token_b and b == token_a:
            return pool, False
    return None, True


def pool_fee_bps(pool: dict) -> int:
    try:
        return int(pool.get("fee_bps", 30))
    except Exception:
        return 30


def compute_swap_out(amount_in: float, reserve_in: float, reserve_out: float, fee_bps: int) -> tuple[float, float, float]:
    if reserve_in <= 0 or reserve_out <= 0:
        return 0.0, 0.0, 0.0
    fee_rate = max(0.0, 1 - (fee_bps / 10000))
    amount_in_with_fee = amount_in * fee_rate
    amount_out = (reserve_out * amount_in_with_fee) / (reserve_in + amount_in_with_fee)
    price_before = reserve_out / reserve_in if reserve_in else 0.0
    price_after = (reserve_out - amount_out) / (reserve_in + amount_in) if reserve_in else 0.0
    price_impact = abs(price_after - price_before) / price_before * 100 if price_before > 0 else 0.0
    fee_amount = amount_in * (1 - fee_rate)
    return amount_out, fee_amount, price_impact



def _pool_quote_leg(pool: dict, token_in: str, token_out: str, amount_in: float) -> dict | None:
    a = _sanitize_asset_symbol(pool.get("token_a"))
    b = _sanitize_asset_symbol(pool.get("token_b"))
    reserve_a = float(pool.get("reserves_a", 0) or 0)
    reserve_b = float(pool.get("reserves_b", 0) or 0)
    if token_in == a and token_out == b:
        reserve_in, reserve_out = reserve_a, reserve_b
    elif token_in == b and token_out == a:
        reserve_in, reserve_out = reserve_b, reserve_a
    else:
        return None
    amount_out, fee, impact = compute_swap_out(amount_in, reserve_in, reserve_out, pool_fee_bps(pool))
    if amount_out <= 0:
        return None
    return {
        "amount_out": amount_out,
        "fee": fee,
        "fee_bps": pool_fee_bps(pool),
        "price_impact": impact,
        "pool_id": pool.get("id"),
        "token_in": token_in,
        "token_out": token_out,
    }


def quote_swap_route(token_in: str, token_out: str, amount_in: float) -> tuple[dict | None, str | None]:
    token_in = _sanitize_asset_symbol(token_in)
    token_out = _sanitize_asset_symbol(token_out)
    if token_in == token_out:
        return None, "same_token"

    # Native AMM liquidity is intentionally THR-anchored. Community-issued
    # assets may trade against THR, or with one another through THR. A direct
    # non-THR/non-THR entry must not silently become a separate pricing domain
    # or be confused with a funded cross-chain route.
    if token_in == "THR" or token_out == "THR":
        direct_pool, _ = get_pool_for_pair(token_in, token_out)
        if direct_pool:
            leg = _pool_quote_leg(direct_pool, token_in, token_out, amount_in)
            if leg:
                return {**leg, "route": [token_in, token_out], "legs": [leg]}, None

    if token_in != "THR" and token_out != "THR":
        pool_a, _ = get_pool_for_pair(token_in, "THR")
        pool_b, _ = get_pool_for_pair("THR", token_out)
        if pool_a and pool_b:
            leg_a = _pool_quote_leg(pool_a, token_in, "THR", amount_in)
            if leg_a:
                leg_b = _pool_quote_leg(pool_b, "THR", token_out, leg_a["amount_out"])
                if leg_b:
                    return {
                        "amount_out": leg_b["amount_out"],
                        "fee": leg_a["fee"] + leg_b["fee"],
                        "fee_bps": max(leg_a["fee_bps"], leg_b["fee_bps"]),
                        "price_impact": leg_a["price_impact"] + leg_b["price_impact"],
                        "route": [token_in, "THR", token_out],
                        "legs": [leg_a, leg_b],
                    }, None

    return None, "no_swap_route"

# Train-to-Earn API endpoints
@app.route("/api/v1/train2earn/contribute", methods=["POST"])
def api_train2earn_contribute():
    """
    Accept training data contributions from users.
    Rewards contributors with T2E tokens based on contribution type.
    """
    data = req…162152 tokens truncated…
    """Return a multipart file size without consuming its stream."""
    stream = file_storage.stream
    try:
        current = stream.tell()
        stream.seek(0, os.SEEK_END)
        size = int(stream.tell())
        stream.seek(current)
        return size
    except (AttributeError, OSError, ValueError):
        # Werkzeug normally exposes a seekable temporary stream.  If a custom
        # client supplies a non-seekable stream, fail closed rather than save
        # an unbounded upload.
        return -1


def _music_upload_magic_matches(file_storage, extension: str) -> bool:
    """Check a small signature for the supported audio/container formats."""
    stream = file_storage.stream
    try:
        current = stream.tell()
        stream.seek(0)
        header = stream.read(16)
        stream.seek(current)
    except (AttributeError, OSError, ValueError):
        return False

    if extension == ".mp3":
        return header.startswith(b"ID3") or header[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")
    if extension == ".wav":
        return header[:4] == b"RIFF" and header[8:12] == b"WAVE"
    if extension == ".ogg":
        return header.startswith(b"OggS")
    if extension == ".flac":
        return header.startswith(b"fLaC")
    if extension == ".m4a":
        return len(header) >= 8 and header[4:8] == b"ftyp"
    return False


def _music_upload_media_error(file_storage, *, kind: str) -> str | None:
    """Validate extension, declared MIME, size and basic file signature."""
    safe_name = secure_filename(file_storage.filename or "")
    extension = os.path.splitext(safe_name)[1].lower()
    if kind == "audio":
        allowed_extensions = MUSIC_AUDIO_EXTENSIONS
        allowed_mimes = MUSIC_AUDIO_MIME_TYPES
        max_bytes = MUSIC_AUDIO_MAX_BYTES
    else:
        allowed_extensions = MUSIC_COVER_EXTENSIONS
        allowed_mimes = MUSIC_COVER_MIME_TYPES
        max_bytes = MUSIC_COVER_MAX_BYTES

    if extension not in allowed_extensions:
        return f"Invalid {kind} file extension"

    mime = (file_storage.mimetype or "").split(";", 1)[0].strip().lower()
    if mime and mime not in allowed_mimes:
        return f"Invalid {kind} MIME type"

    size = _music_upload_stream_size(file_storage)
    if size < 1:
        return f"Empty or unreadable {kind} file"
    if size > max_bytes:
        return f"{kind.title()} file exceeds the {max_bytes} byte limit"

    if kind == "audio" and not _music_upload_magic_matches(file_storage, extension):
        return "Audio file signature does not match its extension"
    if kind == "cover":
        try:
            stream = file_storage.stream
            current = stream.tell()
            stream.seek(0)
            with Image.open(stream) as image:
                image.verify()
            stream.seek(current)
        except Exception:
            return "Invalid cover image"
    return None


def _music_artist_auth(signed: dict, expected_action: str):
    """Verify a Wallet V1 signed Music artist request and return its owner."""
    ok, error, address = _verify_walletv1_new_format(signed, expected_action)
    if not ok:
        return None, (jsonify({
            "status": "error",
            "error": "artist_auth_failed",
            "message": error.get("message", "Wallet signature verification failed"),
        }), 403)

    if not validate_thr_address(address):
        return None, (jsonify({"status": "error", "error": "invalid_artist_address"}), 400)

    timestamp = signed.get("timestamp", "")
    try:
        parsed_timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if abs(time.time() - parsed_timestamp.timestamp()) > MUSIC_UPLOAD_AUTH_MAX_AGE_SECONDS:
            return None, (jsonify({"status": "error", "error": "stale_upload_auth"}), 403)
    except (TypeError, ValueError, OverflowError):
        return None, (jsonify({"status": "error", "error": "invalid_upload_timestamp"}), 403)

    return address, None


def _music_upload_auth_from_form():
    """Verify a Wallet V1 signed multipart upload and return its owner."""
    signed = {
        key: (request.form.get(key) or "").strip()
        for key in (
            "canonical_v1_address", "public_key", "bound_key_address", "signature",
            "signature_format", "action", "timestamp", "nonce",
        )
    }
    return _music_artist_auth(signed, "music_upload")


def _music_signed_json_auth(data: dict, expected_action: str, path_address: str | None = None):
    """Authenticate a Music JSON write and return its canonical owner.

    Playlist/offline writes are master-owned state changes.  Do not trust a
    caller-supplied address or the old auth_secret field; the Wallet V1
    envelope is the only identity source for these mutations.
    """
    if not isinstance(data, dict):
        return None, (jsonify({"ok": False, "error": "invalid_json_body"}), 400)

    signed = {
        key: (data.get(key) or "").strip()
        for key in (
            "canonical_v1_address", "public_key", "bound_key_address", "signature",
            "signature_format", "action", "timestamp", "nonce",
        )
    }
    address, auth_error = _music_artist_auth(signed, expected_action)
    if auth_error:
        return None, auth_error

    supplied = (data.get("address") or data.get("wallet") or data.get("owner_address") or "").strip()
    if supplied and supplied.upper() != address.upper():
        return None, (jsonify({"ok": False, "error": "address_mismatch"}), 403)
    if path_address and path_address.strip().upper() != address.upper():
        return None, (jsonify({"ok": False, "error": "address_mismatch"}), 403)

    return address, None


def enrich_track_media(track: dict) -> dict:
    """Ensure track dictionaries expose media URLs from stored paths."""
    if track.get("audio_path") and not track.get("audio_url"):
        track["audio_url"] = f"/media/{track['audio_path']}"
    if track.get("audio_url"):
        track["audio_url"] = normalize_media_url(track.get("audio_url"))
    if track.get("cover_path"):
        track["cover_url"] = f"/media/{track['cover_path']}"
    if track.get("cover_url"):
        track["cover_url"] = normalize_media_url(track.get("cover_url"))
    return track


@app.route("/music")
def music_page():
    """Render the Decent Music platform"""
    return render_template("music.html")


@app.route("/api/music/status")
def api_music_status():
    """Lightweight status endpoint consumed by the viewer music tab."""

    registry = load_music_registry()
    tracks = [t for t in registry.get("tracks", []) if t.get("published", True)]
    total_artists = len(registry.get("artists", {}))
    total_tracks = len(tracks)
    total_plays = sum(len(v) for v in registry.get("plays", {}).values())
    total_royalties = 0.0
    for artist in registry.get("artists", {}).values():
        try:
            total_royalties += float(artist.get("total_earnings", 0.0))
        except Exception:
            continue

    connected = bool(registry) or os.path.exists(MUSIC_FILE)
    note = "registry connected"
    if not connected:
        note = "music registry missing"
    elif total_tracks == 0:
        note = "registry connected (no tracks configured)"

    return jsonify({
        "connected": connected,
        "artists": total_artists,
        "tracks": total_tracks,
        "plays": total_plays,
        "royalties_thr": round(total_royalties, 6),
        "status_note": note,
    }), 200


MUSIC_SESSIONS_FILE = os.path.join(DATA_DIR, "music_sessions.json")
MUSIC_GPS_FILE = os.path.join(DATA_DIR, "music_gps_telemetry.json")


def _proxy_music_request(path: str, payload: dict | None = None, timeout: int = 2):
    if not READ_ONLY:
        return None
    if MASTER_INTERNAL_URL.startswith("http://localhost"):
        return None
    try:
        response = requests.post(
            f"{MASTER_INTERNAL_URL}{path}",
            json=payload or {},
            timeout=2,
        )
        return response
    except Exception as exc:
        logger.warning("[MUSIC] Proxy to master failed: %s", exc)
        return None


@app.route("/api/music/session/start", methods=["POST"])
def api_music_session_start():
    """
    Start music session with optional GPS tracking.

    Payload:
    - address: Wallet address (required)
    - track_id: Track being played (optional)
    - artist_address: Artist wallet (optional)
    - gps_lat: Initial GPS latitude (optional)
    - gps_lng: Initial GPS longitude (optional)
    - source: Session source (default: "modal")

    DB Integration: Tracks music plays in music_plays table for telemetry
    """
    payload = request.get_json() or {}
    if READ_ONLY:
        response = _proxy_music_request("/api/music/session/start", payload)
        if response is not None:
            return jsonify(response.json()), response.status_code

    address = (payload.get("address") or "").strip()
    track_id = (payload.get("track_id") or "").strip()
    artist_address = (payload.get("artist_address") or "").strip()
    gps_lat = payload.get("gps_lat")
    gps_lng = payload.get("gps_lng")

    session_id = f"MUSIC-{int(time.time())}-{secrets.token_hex(4)}"

    # Legacy: Save to JSON file (backward compatibility)
    sessions = load_json(MUSIC_SESSIONS_FILE, [])
    sessions.append({
        "session_id": session_id,
        "address": address,
        "track_id": track_id,
        "artist_address": artist_address,
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "source": payload.get("source", "modal"),
        "user_agent": request.headers.get("User-Agent", ""),
        "gps_lat": gps_lat,
        "gps_lng": gps_lng,
    })
    save_json(MUSIC_SESSIONS_FILE, sessions)

    # NEW: Track in DB for GPS/Music telemetry
    if track_id and address:
        try:
            _track_music_play(
                track_id=track_id,
                wallet_address=address,
                artist_address=artist_address or None,
                gps_lat=gps_lat,
                gps_lng=gps_lng,
            )
        except Exception as e:
            logger.warning(f"Failed to track music play in DB: {e}")

    return jsonify({"ok": True, "session_id": session_id}), 200


@app.route("/api/music/session/end", methods=["POST"])
def api_music_session_end():
    """
    End music session and record tip amount.

    Payload:
    - session_id: Music session ID (required)
    - reason: End reason (optional, default: "modal_close")
    - tip_amount: Tip amount in THR (optional, default: 0.0)

    DB Integration: Updates music_plays record with tip_amount and duration
    """
    payload = request.get_json() or {}
    if READ_ONLY:
        response = _proxy_music_request("/api/music/session/end", payload)
        if response is not None:
            return jsonify(response.json()), response.status_code

    session_id = (payload.get("session_id") or "").strip()
    if not session_id:
        return jsonify({"ok": False, "error": "session_id required"}), 400

    # Legacy: Update JSON file (backward compatibility)
    sessions = load_json(MUSIC_SESSIONS_FILE, [])
    session_found = None
    for session in sessions:
        if session.get("session_id") == session_id and not session.get("ended_at"):
            ended_at = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
            session["ended_at"] = ended_at
            session["ended_reason"] = payload.get("reason", "modal_close")
            session_found = session
            break
    save_json(MUSIC_SESSIONS_FILE, sessions)

    # NEW: Update DB with tip amount and duration
    if session_found:
        track_id = session_found.get("track_id")
        address = session_found.get("address")
        tip_amount = float(payload.get("tip_amount", 0.0))

        # Calculate session duration
        duration_seconds = None
        try:
            started_at = session_found.get("started_at")
            ended_at = session_found.get("ended_at")
            if started_at and ended_at:
                start_time = time.mktime(time.strptime(started_at, "%Y-%m-%d %H:%M:%S UTC"))
                end_time = time.mktime(time.strptime(ended_at, "%Y-%m-%d %H:%M:%S UTC"))
                duration_seconds = int(end_time - start_time)
        except Exception as e:
            logger.warning(f"Failed to calculate session duration: {e}")

        # Update music play record with tip and duration
        if track_id and address:
            try:
                _update_music_play_tip(track_id, address, tip_amount, duration_seconds)
            except Exception as e:
                logger.warning(f"Failed to update music play tip in DB: {e}")

    return jsonify({"ok": True, "session_id": session_id}), 200


@app.route("/api/music/gps_telemetry", methods=["POST"])
def api_music_gps_telemetry():
    """
    Submit GPS telemetry during music playback.

    Payload:
    - session_id: Music session ID
    - address: Wallet address
    - track_id: Currently playing track (optional)
    - artist_address: Artist wallet (optional)
    - latitude: GPS latitude (required)
    - longitude: GPS longitude (required)
    - altitude: GPS altitude (optional)
    - speed: GPS speed (optional)
    - heading: GPS heading (optional)

    DB Integration: Creates new music_plays entry with GPS coords
    """
    payload = request.get_json() or {}
    if READ_ONLY:
        response = _proxy_music_request("/api/music/gps_telemetry", payload)
        if response is not None:
            return jsonify(response.json()), response.status_code

    latitude = payload.get("latitude")
    longitude = payload.get("longitude")
    if latitude is None or longitude is None:
        return jsonify({"ok": False, "error": "latitude and longitude required"}), 400

    entry_id = f"MUSIC-GPS-{int(time.time())}-{secrets.token_hex(4)}"
    ts_now = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    session_id = payload.get("session_id") or f"MSESS-{int(time.time())}-{secrets.token_hex(4)}"
    address = (payload.get("address") or "").strip()
    track_id = payload.get("track_id")
    artist_address = (payload.get("artist_address") or "").strip()

    # Build GPS entry
    entry = {
        "session_id": session_id,
        "address": address,
        "latitude": latitude,
        "longitude": longitude,
        "altitude": payload.get("altitude"),
        "speed": payload.get("speed"),
        "heading": payload.get("heading"),
        "timestamp": payload.get("timestamp") or ts_now,
        "entry_id": entry_id,
        "track_id": track_id,
    }
    gps_data = load_json(MUSIC_GPS_FILE, [])
    gps_data.append(entry)
    if len(gps_data) > 1000:
        gps_data = gps_data[-1000:]
    save_json(MUSIC_GPS_FILE, gps_data)

    # Hash the GPS data point for IoT chain verification
    telemetry_payload = f"{address}:{latitude}:{longitude}:{entry.get('altitude','')}:{entry.get('speed','')}:{ts_now}"
    telemetry_hash = hashlib.sha256(telemetry_payload.encode()).hexdigest()

    # Record telemetry hash on IoT chain for ASIC verification
    chain = load_json(CHAIN_FILE, [])
    iot_tx = {
        "type": "iot_telemetry",
        "kind": "music_gps_telemetry",
        "category": "iot",
        "from": address or "anonymous",
        "to": AI_WALLET_ADDRESS,
        "amount": 0,
        "telemetry_hash": telemetry_hash,
        "session_id": session_id,
        "track_id": track_id,
        "timestamp": ts_now,
        "tx_id": entry_id,
        "status": "confirmed",
        "thr_address": address,
        "meta": {
            "data_type": "music_gps_telemetry",
            "lat": latitude,
            "lng": longitude,
            "telemetry_hash": telemetry_hash,
            "session_id": session_id,
        }
    }
    chain.append(iot_tx)
    save_json(CHAIN_FILE, chain)

    # Record T2E training contribution (route data for autopilot AI)
    if address:
        record_training_contribution(
            device_id=f"LISTENER-{address[:16]}",
            wallet_address=address,
            data_type="music_telemetry",
            data_points=1,
            gps_data={"lat": latitude, "lng": longitude, "speed": payload.get("speed"), "heading": payload.get("heading")}
        )

    # Track music play in DB if track info provided
    if track_id and address:
        try:
            _track_music_play(
                track_id=track_id,
                wallet_address=address,
                artist_address=artist_address,
                gps_lat=float(latitude),
                gps_lng=float(longitude),
            )
        except Exception as e:
            logger.warning(f"Failed to track GPS telemetry in DB: {e}")

    # Count session GPS points - reward artist from plays when enough accumulate
    session_points = sum(1 for g in gps_data if g.get("session_id") == session_id)
    artist_reward_paid = 0.0
    PLAY_ROYALTY = 0.0001  # THR per play/session tick

    # Every 10 GPS samples in a session = 1 play reward to artist
    if session_points > 0 and session_points % 10 == 0 and artist_address and track_id:
        try:
            ledger = load_json(LEDGER_FILE, {})
            ai_balance = float(ledger.get(AI_WALLET_ADDRESS, 0))
            if ai_balance >= PLAY_ROYALTY:
                ledger[AI_WALLET_ADDRESS] = round(ai_balance - PLAY_ROYALTY, 6)
                ledger[artist_address] = round(float(ledger.get(artist_address, 0)) + PLAY_ROYALTY, 6)
                save_json(LEDGER_FILE, ledger)
                artist_reward_paid = PLAY_ROYALTY

                # Record artist play reward on chain
                reward_tx = {
                    "type": "music_royalty",
                    "kind": "music_royalty",
                    "category": "music_royalty",
                    "from": AI_WALLET_ADDRESS,
                    "to": artist_address,
                    "amount": PLAY_ROYALTY,
                    "track_id": track_id,
                    "session_id": session_id,
                    "timestamp": ts_now,
                    "tx_id": f"PLAY-REWARD-{int(time.time())}-{secrets.token_hex(4)}",
                    "status": "confirmed",
                    "thr_address": artist_address,
                    "note": f"Play royalty from music telemetry session",
                    "meta": {
                        "track_id": track_id,
                        "session_id": session_id,
                        "session_gps_points": session_points,
                        "royalty_type": "play_reward",
                        "pool_source": "AI_WALLET",
                        "listener": address,
                    }
                }
                chain = load_json(CHAIN_FILE, [])
                chain.append(reward_tx)
                save_json(CHAIN_FILE, chain)
                persist_normalized_tx(reward_tx)
                logger.info(f"[MUSIC_TELEMETRY] Play reward {PLAY_ROYALTY} THR to artist {artist_address} (session {session_id}, {session_points} points)")
        except Exception as e:
            logger.warning(f"Failed to pay play royalty: {e}")

    return jsonify({
        "ok": True,
        "entry_id": entry_id,
        "session_id": session_id,
        "telemetry_hash": telemetry_hash,
        "session_gps_points": session_points,
        "artist_reward_paid": artist_reward_paid,
    }), 200


@app.route("/api/music/tracks")
def api_music_tracks_compact():
    """Compact alias for the v1 tracks endpoint. Always returns valid JSON."""
    try:
        limit = int(request.args.get("limit", 25))
    except Exception:
        limit = 25

    try:
        registry = load_music_registry()
        tracks = [enrich_track_media(t) for t in registry.get("tracks", []) if t.get("published", True)]
        tracks.sort(key=lambda t: t.get("uploaded_at", ""), reverse=True)
        for t in tracks:
            t["play_count"] = len(registry.get("plays", {}).get(t.get("id"), []))
        return jsonify({"ok": True, "status": "success", "tracks": tracks[:limit], "total": len(tracks)}), 200
    except Exception as e:
        logger.exception("Failed to load music tracks")
        return jsonify({"ok": False, "tracks": [], "total": 0, "error": str(e)}), 200


@app.route("/api/v1/music/tracks")
def api_v1_music_tracks():
    """Get all published tracks. Always returns valid JSON."""
    try:
        registry = load_music_registry()
        tracks = [enrich_track_media(t) for t in registry.get("tracks", []) if t.get("published", True)]
        # Add play counts
        for track in tracks:
            track["play_count"] = len(registry.get("plays", {}).get(track.get("id"), []))
        # Sort by newest first
        tracks.sort(key=lambda t: t.get("uploaded_at", ""), reverse=True)
        return jsonify({"status": "success", "tracks": tracks}), 200
    except Exception as e:
        logger.exception("Failed to load v1 music tracks")
        return jsonify({"status": "success", "tracks": [], "error": str(e)}), 200


@app.route("/api/v1/music/tracks/trending")
@app.route("/api/music/tracks/trending")
def api_v1_music_trending():
    """Get trending tracks (most plays in last 7 days). Always returns valid JSON."""
    try:
        registry = load_music_registry()
        tracks = [enrich_track_media(t) for t in registry.get("tracks", []) if t.get("published", True)]

        # Calculate recent play counts
        week_ago = time.time() - (7 * 24 * 60 * 60)
        for track in tracks:
            recent_plays = [p for p in registry.get("plays", {}).get(track.get("id"), [])
                           if float(p.get("timestamp", 0)) > week_ago]
            track["recent_plays"] = len(recent_plays)
            track["play_count"] = len(registry.get("plays", {}).get(track.get("id"), []))

        # Sort by recent plays
        tracks.sort(key=lambda t: t.get("recent_plays", 0), reverse=True)
        return jsonify({"status": "success", "tracks": tracks[:20]}), 200
    except Exception as e:
        logger.exception("Failed to load trending tracks")
        return jsonify({"status": "success", "tracks": [], "error": str(e)}), 200


@app.route("/api/v1/music/artist/<artist_address>")
@app.route("/api/music/artist/<artist_address>")
def api_v1_music_artist(artist_address):
    """Get artist profile and tracks"""
    if not validate_thr_address(artist_address):
        return jsonify({"status": "error", "message": "Invalid address"}), 400

    registry = load_music_registry()
    artist = registry["artists"].get(artist_address, {})
    tracks = [enrich_track_media(t) for t in registry["tracks"] if t.get("artist_address") == artist_address]

    # Calculate stats
    total_plays = sum(len(registry["plays"].get(t["id"], [])) for t in tracks)
    total_earnings = float(artist.get("total_earnings", 0))

    return jsonify({
        "status": "success",
        "artist": artist,
        "tracks": tracks,
        "stats": {
            "total_tracks": len(tracks),
            "total_plays": total_plays,
            "total_earnings_thr": total_earnings
        }
    }), 200


@app.route("/api/v1/music/register_artist", methods=["POST"])
def api_v1_music_register_artist():
    """Register or update an artist profile through Wallet V1 auth."""
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({
            "status": "error",
            "error": "read_only_node",
            "message": "Artist profile writes must be submitted to the master node",
            "node_role": NODE_ROLE,
        }), 403

    data = request.get_json() or {}
    address, auth_error = _music_artist_auth(data, "music_artist_profile")
    if auth_error:
        return auth_error

    requested_address = (data.get("address") or "").strip()
    if requested_address and requested_address != address:
        return jsonify({
            "status": "error",
            "error": "artist_ownership_mismatch",
            "message": "address must match the signed Wallet V1 address",
        }), 403

    artist_name = (data.get("name") or "").strip()
    bio = (data.get("bio") or "").strip()

    if not artist_name or len(artist_name) < 2:
        return jsonify({"status": "error", "message": "Artist name required (min 2 chars)"}), 400

    registry = load_music_registry()

    # Check if already registered
    if address in registry["artists"]:
        # Update profile
        registry["artists"][address]["name"] = artist_name
        registry["artists"][address]["bio"] = bio
    else:
        # New registration
        registry["artists"][address] = {
            "address": address,
            "name": artist_name,
            "bio": bio,
            "registered_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            "total_earnings": 0,
            "verified": False
        }

    save_music_registry(registry)
    logger.info(f"Artist registered/updated: {artist_name} ({address})")

    return jsonify({
        "status": "success",
        "artist": registry["artists"][address]
    }), 200


@app.route("/api/v1/music/transfer_artist_address", methods=["POST"])
def api_v1_music_transfer_artist_address():
    """Transfer artist profile and tracks from old (legacy) address to new (migrated) wallet.
    Requires proof of migration: old and new addresses must exist in the wallet_v1_migration map.
    The caller must authenticate as the NEW address using the Wallet V1 signed-request format."""
    data = request.get_json() or {}
    old_address = (data.get("old_address") or "").strip()
    new_address = (data.get("new_address") or "").strip()

    if not old_address or not validate_thr_address(old_address):
        return jsonify({"status": "error", "message": "Invalid old_address"}), 400
    if not new_address or not validate_thr_address(new_address):
        return jsonify({"status": "error", "message": "Invalid new_address"}), 400
    if old_address == new_address:
        return jsonify({"status": "error", "message": "Addresses are the same"}), 400

    # Verify migration record links these two addresses
    migration_rec = _load_wallet_v1_migration_record(old_address, new_address)
    if not migration_rec:
        return jsonify({"status": "error", "message": "No verified migration record found for these addresses"}), 403

    registry = load_music_registry()
    artists = registry.get("artists", {})
    tracks = registry.get("tracks", [])

    if old_address not in artists:
        return jsonify({"status": "error", "message": "Old address has no artist profile"}), 404

    if new_address in artists:
        # Merge: keep new address profile but add old earnings
        old_earnings = float(artists[old_address].get("total_earnings", 0))
        artists[new_address]["total_earnings"] = float(artists[new_address].get("total_earnings", 0)) + old_earnings
        del artists[old_address]
    else:
        # Move artist profile to new address
        profile = artists.pop(old_address)
        profile["address"] = new_address
        profile["migrated_from"] = old_address
        artists[new_address] = profile

    # Update all tracks
    updated_tracks = 0
    for track in tracks:
        if track.get("artist_address") == old_address:
            track["artist_address"] = new_address
            updated_tracks += 1

    registry["artists"] = artists
    registry["tracks"] = tracks
    save_music_registry(registry)

    # Transfer L2E courses teacher ownership
    courses_updated = _transfer_course_teacher(old_address, new_address)

    logger.info(f"Artist address transferred: {old_address} -> {new_address} ({updated_tracks} tracks, {courses_updated} courses)")
    return jsonify({
        "status": "success",
        "tracks_updated": updated_tracks,
        "courses_updated": courses_updated
    }), 200


def _transfer_course_teacher(old_address: str, new_address: str) -> int:
    """Update teacher/creator field in all L2E courses from old to new address. Returns count updated."""
    try:
        courses_file = os.path.join(DATA_DIR, "courses.json")
        if not os.path.exists(courses_file):
            return 0
        with open(courses_file, "r", encoding="utf-8") as f:
            courses_data = json.load(f)
        updated = 0
        courses_list = courses_data if isinstance(courses_data, list) else courses_data.get("courses", [])
        for course in courses_list:
            if course.get("teacher") == old_address:
                course["teacher"] = new_address
                updated += 1
            if course.get("created_by") == old_address:
                course["created_by"] = new_address
        if updated:
            if isinstance(courses_data, list):
                with open(courses_file, "w", encoding="utf-8") as f:
                    json.dump(courses_list, f, indent=2, ensure_ascii=False)
            else:
                courses_data["courses"] = courses_list
                with open(courses_file, "w", encoding="utf-8") as f:
                    json.dump(courses_data, f, indent=2, ensure_ascii=False)
        return updated
    except Exception as e:
        logger.warning(f"[TransferCourseTeacher] {e}")
        return 0


@app.route("/api/v1/music/upload", methods=["POST"])
@app.route("/api/music/upload", methods=["POST"])
def api_v1_music_upload():
    """Upload a new track through the canonical Wallet V1 artist contract.

    The request is multipart so browsers and mobile clients can send audio and
    cover art together.  Identity comes from the signed Wallet V1 envelope,
    never from a caller-controlled ``artist_address`` field.
    """
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({
            "status": "error",
            "error": "read_only_node",
            "message": "Music uploads must be submitted to the master node",
            "node_role": NODE_ROLE,
        }), 403

    artist_address, auth_error = _music_upload_auth_from_form()
    if auth_error:
        return auth_error

    # Handle form data
    requested_artist_address = (request.form.get("artist_address") or "").strip()
    if requested_artist_address and requested_artist_address != artist_address:
        return jsonify({
            "status": "error",
            "error": "artist_ownership_mismatch",
            "message": "artist_address must match the signed Wallet V1 address",
        }), 403

    title = (request.form.get("title") or "").strip()
    genre = (request.form.get("genre") or "Other").strip()
    description = (request.form.get("description") or "").strip()
    status = (request.form.get("status") or "draft").strip().lower()
    raw_playlist_ids = request.form.getlist("playlist_ids") or []
    if not raw_playlist_ids:
        raw_value = (request.form.get("playlist_ids") or "").strip()
        if raw_value:
            raw_playlist_ids = [pid.strip() for pid in raw_value.split(",") if pid.strip()]

    if not title or len(title) < 2:
        return jsonify({"status": "error", "message": "Track title required"}), 400

    if status not in {"draft", "published"}:
        return jsonify({
            "status": "error",
            "error": "invalid_track_status",
            "message": "status must be draft or published",
        }), 400

    registry = load_music_registry()

    # Check if artist is registered
    if artist_address not in registry["artists"]:
        return jsonify({"status": "error", "message": "Please register as an artist first"}), 400

    # Handle audio file
    if "audio" not in request.files:
        return jsonify({"status": "error", "message": "Audio file required"}), 400

    audio_file = request.files["audio"]
    if not audio_file.filename:
        return jsonify({"status": "error", "message": "Empty filename"}), 400

    audio_error = _music_upload_media_error(audio_file, kind="audio")
    if audio_error:
        return jsonify({"status": "error", "error": "invalid_audio", "message": audio_error}), 400

    cover_file = request.files.get("cover")
    if cover_file and cover_file.filename:
        cover_error = _music_upload_media_error(cover_file, kind="cover")
        if cover_error:
            return jsonify({"status": "error", "error": "invalid_cover", "message": cover_error}), 400

    idempotency_key = (request.form.get("idempotency_key") or "").strip()
    if not idempotency_key or len(idempotency_key) > 160 or any(ord(char) < 32 for char in idempotency_key):
        return jsonify({
            "status": "error",
            "error": "idempotency_key_required",
            "message": "idempotency_key is required for Music uploads",
        }), 400

    fingerprint_payload = {
        "artist_address": artist_address,
        "title": title,
        "genre": genre,
        "description": description,
        "status": status,
        "audio_filename": secure_filename(audio_file.filename),
        "audio_size": _music_upload_stream_size(audio_file),
        "cover_filename": secure_filename(cover_file.filename) if cover_file and cover_file.filename else "",
        "cover_size": _music_upload_stream_size(cover_file) if cover_file and cover_file.filename else 0,
        "playlist_ids": sorted(pid for pid in raw_playlist_ids if pid),
    }
    upload_fingerprint = hashlib.sha256(
        json.dumps(fingerprint_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    ).hexdigest()
    upload_scope_id = _music_tip_scope_id(artist_address, f"music-upload:{idempotency_key}")

    with _MUSIC_UPLOAD_IDEMPOTENCY_LOCK:
        upload_state = _load_music_upload_idempotency()
        existing_upload = upload_state["records"].get(upload_scope_id)
        if existing_upload:
            if existing_upload.get("fingerprint") != upload_fingerprint:
                return jsonify({
                    "status": "error",
                    "error": "idempotency_conflict",
                    "message": "idempotency_key was already used with different upload data",
                }), 409
            if existing_upload.get("status") == "confirmed" and existing_upload.get("track"):
                return jsonify({
                    "ok": True,
                    "status": "success",
                    "track": existing_upload["track"],
                    "idempotency_key": idempotency_key,
                    "idempotent_replay": True,
                }), 200
            return jsonify({
                "status": "error",
                "error": "upload_in_progress",
                "message": "An upload with this idempotency_key is still being reconciled",
            }), 409

        upload_state["records"][upload_scope_id] = {
            "status": "in_progress",
            "fingerprint": upload_fingerprint,
            "artist_address": artist_address,
            "idempotency_key": idempotency_key,
            "created_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        }
        _save_music_upload_idempotency(upload_state)

    saved_files = []
    registry_saved = False

    try:
        # Generate track ID
        track_id = f"TRACK-{int(time.time())}-{secrets.token_hex(4)}"

        # Save audio file in persistent media volume
        ext = os.path.splitext(secure_filename(audio_file.filename))[1].lower()
        audio_filename = f"{track_id}{ext}"
        audio_relative = os.path.join("music_audio", audio_filename)
        audio_path = os.path.join(MEDIA_DIR, audio_relative)
        audio_file.save(audio_path)
        saved_files.append(audio_path)

        # Handle cover art if provided, preserving the validated format.
        cover_relative = None
        if cover_file and cover_file.filename:
            cover_ext = os.path.splitext(secure_filename(cover_file.filename))[1].lower()
            cover_filename = f"{track_id}{cover_ext}"
            cover_relative = os.path.join("music_covers", cover_filename)
            cover_path = os.path.join(MEDIA_DIR, cover_relative)
            cover_file.save(cover_path)
            saved_files.append(cover_path)

        # Create track entry
        published = status == "published"
        track = {
            "id": track_id,
            "title": title,
            "artist_address": artist_address,
            "artist_name": registry["artists"][artist_address]["name"],
            "genre": genre,
            "description": description,
            "audio_path": audio_relative,
            "audio_url": f"/media/{audio_relative}",
            "cover_path": cover_relative,
            "cover_url": f"/media/{cover_relative}" if cover_relative else None,
            "uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            "status": "published" if published else "draft",
            "published": published,
            "tips_total": 0
        }

        registry["tracks"].append(track)
        registry["plays"][track_id] = []
        save_music_registry(registry)
        registry_saved = True

        logger.info(f"Track uploaded: {title} by {registry['artists'][artist_address]['name']}")

        playlist_ids = [pid for pid in raw_playlist_ids if pid]
        for playlist_id in playlist_ids:
            try:
                _add_track_to_playlist(playlist_id, track_id, artist_address)
            except Exception as add_error:
                logger.warning(f"Failed to add track {track_id} to playlist {playlist_id}: {add_error}")

        track = enrich_track_media(track)
        track["play_count"] = 0

        with _MUSIC_UPLOAD_IDEMPOTENCY_LOCK:
            upload_state = _load_music_upload_idempotency()
            upload_state["records"][upload_scope_id].update({
                "status": "confirmed",
                "track": track,
                "confirmed_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
            })
            _save_music_upload_idempotency(upload_state)

        return jsonify({
            "ok": True,
            "status": "success",
            "track": track,
            "idempotency_key": idempotency_key,
            "idempotent_replay": False,
        }), 201

    except Exception as e:
        if not registry_saved:
            for saved_path in saved_files:
                try:
                    if os.path.isfile(saved_path):
                        os.remove(saved_path)
                except OSError:
                    logger.warning("Failed to clean partial Music upload: %s", saved_path)
        logger.error(f"Track upload error: {e}", exc_info=True)
        return jsonify({"ok": False, "status": "error", "message": f"Upload failed: {str(e)}"}), 500


@app.route("/api/v1/music/play/<track_id>", methods=["POST"])
def api_v1_music_play(track_id):
    """Record a track play and pay royalty to artist"""
    data = request.get_json() or {}
    listener_address = (data.get("listener_address") or "").strip()

    registry = load_music_registry()
    track = next((t for t in registry["tracks"] if t["id"] == track_id), None)

    if not track:
        return jsonify({"status": "error", "message": "Track not found"}), 404

    # Record play
    play = {
        "listener": listener_address or "anonymous",
        "timestamp": time.time(),
        "datetime": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    }

    if track_id not in registry["plays"]:
        registry["plays"][track_id] = []
    registry["plays"][track_id].append(play)

    # Pay royalty (0.0001 THR per play from platform fund)
    PLAY_ROYALTY = 0.0001
    artist_address = track["artist_address"]

    try:
        ledger = load_json(LEDGER_FILE, {})
        ai_balance = float(ledger.get(AI_WALLET_ADDRESS, 0))

        if ai_balance >= PLAY_ROYALTY:
            # Pay artist from AI wallet
            ledger[AI_WALLET_ADDRESS] = round(ai_balance - PLAY_ROYALTY, 6)
            ledger[artist_address] = round(float(ledger.get(artist_address, 0)) + PLAY_ROYALTY, 6)
            save_json(LEDGER_FILE, ledger)

            # Update artist earnings
            if artist_address in registry["artists"]:
                registry["artists"][artist_address]["total_earnings"] = \
                    float(registry["artists"][artist_address].get("total_earnings", 0)) + PLAY_ROYALTY

            # PR-5g: Record play royalty as on-chain transaction for wallet history
            chain = load_json(CHAIN_FILE, [])
            tx = {
                "type": "music_royalty",
                "kind": "music_royalty",
                "category": "music_royalty",
                "from": AI_WALLET_ADDRESS,
                "to": artist_address,
                "amount": PLAY_ROYALTY,
                "track_id": track_id,
                "track_title": track.get("title", "Untitled"),
                "artist_name": track.get("artist_name", "Unknown Artist"),
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
                "tx_id": f"MUSIC-PLAY-{int(time.time())}-{secrets.token_hex(4)}",
                "status": "confirmed",
                "note": f"Music Pool Earnings: {track.get('title', 'Untitled')} (Play #{len(registry['plays'].get(track_id, []))})",
                "meta": {
                    "track_id": track_id,
                    "track_title": track.get("title"),
                    "play_number": len(registry["plays"].get(track_id, [])),
                    "royalty_type": "play_reward",
                    "pool_source": "AI_WALLET"
                }
            }
            chain.append(tx)
            save_json(CHAIN_FILE, chain)
            update_last_block(tx, is_block=False)

            play["royalty_paid"] = PLAY_ROYALTY
    except Exception as e:
        logger.warning(f"Royalty payment failed: {e}")

    save_music_registry(registry)

    return jsonify({
        "status": "success",
        "play_count": len(registry["plays"].get(track_id, [])),
        "royalty_paid": play.get("royalty_paid", 0)
    }), 200


@app.route("/api/music/play/<track_id>", methods=["GET", "POST"])
def api_music_play(track_id):
    if request.method == "POST":
        return api_v1_music_play(track_id)

    registry = load_music_registry()
    track = next((t for t in registry["tracks"] if t["id"] == track_id), None)
    if not track:
        return jsonify({"status": "error", "message": "Track not found"}), 404

    track = enrich_track_media(track)
    audio_url = normalize_media_url(track.get("audio_url") or "")
    if not audio_url:
        return jsonify({"status": "error", "message": "Audio missing"}), 404

    return redirect(audio_url, code=302)


@app.route("/api/v1/music/tip", methods=["POST"])
@app.route("/api/music/tip", methods=["POST"])
@app.route("/tip", methods=["POST"])
def api_v1_music_tip():
    """Tip an artist for a track with THR/WBTC/custom tokens."""
    try:
        return _api_v1_music_tip_impl()
    except Exception as _tip_exc:
        import traceback as _tb
        logger.error(f"[api_v1_music_tip] Unhandled: {_tip_exc}\n{_tb.format_exc()}")
        return jsonify({"status": "error", "message": f"Tip error: {type(_tip_exc).__name__}: {_tip_exc}"}), 500

def _api_v1_music_tip_impl():
    """Create one direct artist tip with a sender-scoped replay guard.

    ``idempotency_key`` is required for all three public aliases.  The older
    ``source_event_id`` name is accepted as a compatibility alias; if both
    names are present they must match.  A missing key is rejected because a
    financial debit without a replay identity cannot be made safely
    backward-compatible.
    """
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "Invalid tip payload"}), 400

    # Direct tip writes are authoritative master writes.  Keep the explicit
    # check in addition to the global read-only middleware so a misconfigured
    # replica cannot reach the ledger mutation path.
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({
            "status": "error",
            "error": "read_only_node",
            "message": "Music tip writes must be submitted to the master node",
            "node_role": NODE_ROLE,
        }), 403

    idempotency_key, key_error, key_status = _music_tip_request_key(data)
    if key_error:
        error_name = "idempotency_conflict" if key_status == 409 else "idempotency_key_required" if "required" in key_error else "invalid_idempotency_key"
        return jsonify({"status": "error", "error": error_name, "message": key_error}), key_status

    track_id = (data.get("track_id") or "").strip()
    from_address = (data.get("from_address") or "").strip()
    token_symbol = (data.get("token_symbol") or "THR").strip().upper() or "THR"
    try:
        amount_dec = _normalize_decimal_amount(data.get("amount", 0), token_symbol)
    except Exception:
        return jsonify({"status": "error", "message": "Invalid tip amount"}), 400
    amount = float(amount_dec)
    auth_secret = (data.get("auth_secret") or "").strip()
    passphrase = (data.get("passphrase") or "").strip()

    gps_lat = data.get("gps_lat")
    gps_lng = data.get("gps_lng")
    duration_seconds = data.get("duration_seconds")

    if not track_id or not from_address or amount_dec <= Decimal("0"):
        return jsonify({"status": "error", "message": "Invalid tip parameters"}), 400

    registry = load_music_registry()
    track = next((t for t in registry["tracks"] if t["id"] == track_id), None)
    if not track:
        return jsonify({"status": "error", "message": "Track not found"}), 404

    # The artist is resolved from the registered track, never from the
    # request body.  This keeps ownership and payment attribution coupled.
    artist_address = track["artist_address"]

    # Support walletV1BuildSignedRequest format (canonical_v1_address + signature at top level)
    if data.get("canonical_v1_address") and data.get("signature") and not data.get("signed_tx"):
        tip_auth_ok, tip_auth_err, tip_addr = _verify_walletv1_new_format(data, "tip")
        if not tip_auth_ok:
            return jsonify({"status": "error", "message": tip_auth_err.get("message", "Signature verification failed")}), 403
        # Override from_address with verified canonical address before the key
        # is scoped or fingerprinted.
        from_address = tip_addr or from_address
    else:
        ok, _, error_key = validate_effective_auth(from_address, auth_secret, passphrase)
        if not ok:
            if error_key == "no_effective_pledge":
                return jsonify({"status": "error", "message": "Sender has no effective pledge access"}), 403
            if error_key == "missing_auth_secret":
                return jsonify({"status": "error", "message": "Missing auth_secret"}), 400
            if error_key == "missing_pledge":
                return jsonify({"status": "error", "message": "Sender has not pledged"}), 400
            if error_key == "send_not_enabled":
                return jsonify({"status": "error", "message": "Send not enabled"}), 400
            if error_key == "passphrase_required":
                return jsonify({"status": "error", "message": "Passphrase required"}), 400
            if error_key == "invalid_auth":
                return jsonify({"status": "error", "message": "Invalid auth"}), 403

    # New tip philosophy: Artist gets 100% of tip.  Sender pays network fee ON TOP.
    # Fee split: 50% burned, 50% → AI Agent wallet (funds IoT miner rewards).
    artist_amount = amount
    network_fee = 0.0
    fee_split_info = {}
    token_meta = None

    if token_symbol == "THR":
        network_fee = round(max(MUSIC_TIP_MIN_FEE, amount * MUSIC_TIP_FEE_RATE), 6)
    elif token_symbol == "WBTC":
        pass
    else:
        # Validate the asset before reserving the idempotency key so an
        # unsupported asset can never leave a pending financial intent.
        token_meta = next((t for t in get_all_tokens() if (t.get("symbol") or "").upper() == token_symbol), None)
        if not token_meta:
            return jsonify({"status": "error", "message": f"Unknown token: {token_symbol}"}), 400
        if not token_meta.get("transferable", True):
            return jsonify({"status": "error", "message": f"Token {token_symbol} is not transferable"}), 400

    fingerprint = _music_tip_fingerprint(
        from_address,
        track_id,
        artist_address,
        token_symbol,
        amount_dec,
        network_fee,
    )
    scope_id = _music_tip_scope_id(from_address, idempotency_key)

    # The in-process lock serializes the check/reserve/debit sequence on the
    # master.  The durable reservation is written before the debit: if the
    # process fails after a partial financial write, a retry fails closed with
    # tip_in_progress rather than risking a second debit.
    with _MUSIC_TIP_IDEMPOTENCY_LOCK:
        idempotency_state = _load_music_tip_idempotency()
        existing = idempotency_state["records"].get(scope_id)
        if existing:
            if existing.get("fingerprint") != fingerprint:
                return jsonify({
                    "status": "error",
                    "error": "idempotency_conflict",
                    "message": "Idempotency key was already used with a different tip payload",
                }), 409
            if existing.get("status") == "confirmed" and isinstance(existing.get("response"), dict):
                replay = dict(existing["response"])
                replay["idempotent_replay"] = True
                return jsonify(replay), 200
            return jsonify({
                "status": "error",
                "error": "tip_in_progress",
                "message": "A tip with this idempotency key is already being processed",
            }), 409

        # Preflight balances while the same lock protects the reservation.
        ledger = None
        wbtc_ledger = None
        token_balances = None
        total_cost = amount
        if token_symbol == "THR":
            total_cost = round(amount + network_fee, 6)
            ledger = load_json(LEDGER_FILE, {})
            sender_balance = float(ledger.get(from_address, 0))
            if sender_balance < total_cost:
                return jsonify({"status": "error", "message": f"Insufficient balance (need {total_cost} THR: {amount} tip + {network_fee} fee)"}), 400
        elif token_symbol == "WBTC":
            wbtc_ledger = load_json(WBTC_LEDGER_FILE, {})
            sender_balance = float(wbtc_ledger.get(from_address, 0.0))
            if sender_balance < amount:
                return jsonify({"status": "error", "message": "Insufficient WBTC balance"}), 400
        else:
            token_balances = load_token_balances()
            token_balances.setdefault(token_symbol, {})
            sender_balance = float(token_balances[token_symbol].get(from_address, 0.0))
            if sender_balance < amount:
                return jsonify({"status": "error", "message": f"Insufficient {token_symbol} balance"}), 400

        idempotency_state["records"][scope_id] = {
            "version": 1,
            "idempotency_key": idempotency_key,
            "sender": from_address,
            "fingerprint": fingerprint,
            "status": "processing",
            "created_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        }
        _save_music_tip_idempotency(idempotency_state)

        if token_symbol == "THR":
            # Debit sender: tip + fee
            ledger[from_address] = round(sender_balance - total_cost, 6)
            # Credit artist: 100% of tip amount
            ledger[artist_address] = round(float(ledger.get(artist_address, 0)) + amount, 6)
            save_json(LEDGER_FILE, ledger)

            # Split the fee: 50% agent wallet, 50% burned
            fee_split_info = split_and_credit_fee(network_fee, source="music_tip")
            new_balance = ledger[from_address]
        elif token_symbol == "WBTC":
            wbtc_ledger[from_address] = round(sender_balance - amount, 8)
            wbtc_ledger[artist_address] = round(float(wbtc_ledger.get(artist_address, 0.0)) + amount, 8)
            save_json(WBTC_LEDGER_FILE, wbtc_ledger)
            new_balance = wbtc_ledger[from_address]
        else:
            tok_dec = _token_decimals(token_symbol)
            token_balances[token_symbol][from_address] = round(sender_balance - amount, tok_dec)
            token_balances[token_symbol][artist_address] = round(float(token_balances[token_symbol].get(artist_address, 0.0)) + amount, tok_dec)
            save_token_balances(token_balances)
            new_balance = token_balances[token_symbol][from_address]

        for t in registry["tracks"]:
            if t["id"] == track_id:
                if token_symbol == "THR":
                    t["tips_total"] = float(t.get("tips_total", 0)) + amount
                token_totals = t.get("tips_by_token") if isinstance(t.get("tips_by_token"), dict) else {}
                token_totals[token_symbol] = round(float(token_totals.get(token_symbol, 0.0)) + amount, 6)
                t["tips_by_token"] = token_totals
                break

        if artist_address in registry["artists"]:
            earnings = registry["artists"][artist_address].get("token_earnings")
            earnings = earnings if isinstance(earnings, dict) else {}
            earnings[token_symbol] = round(float(earnings.get(token_symbol, 0.0)) + artist_amount, 6)
            registry["artists"][artist_address]["token_earnings"] = earnings
            if token_symbol == "THR":
                registry["artists"][artist_address]["total_earnings"] = float(registry["artists"][artist_address].get("total_earnings", 0)) + artist_amount

        save_music_registry(registry)

        # Record on-chain transaction
        chain = load_json(CHAIN_FILE, [])
        tx_id = f"MUSIC-TIP-{token_symbol}-{int(time.time())}-{secrets.token_hex(4)}"
        ts_now = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
        tx = {
            "type": "music_tip",
            "kind": "music_tip",
            "category": "music_tip",
            "track_id": track_id,
            "track_title": track["title"],
            "from": from_address,
            "to": artist_address,
            "amount": amount,
            "artist_amount": artist_amount,
            "fee_burned": network_fee,
            "fee_split": fee_split_info if fee_split_info else None,
            "symbol": token_symbol,
            "asset_symbol": token_symbol,
            "token_symbol": token_symbol,
            "idempotency_key": idempotency_key,
            "timestamp": ts_now,
            "tx_id": tx_id,
            "status": "confirmed",
            "thr_address": from_address,
            "note": f"Music tip: {track['title']} ({amount} {token_symbol})",
            "meta": {
                "track_id": track_id,
                "track_title": track.get("title"),
                "artist_address": artist_address,
                "artist_name": track.get("artist_name", "Unknown"),
                "tip_type": "music_tip",
                "fee": network_fee,
                "fee_agent_share": fee_split_info.get("agent_share", 0) if fee_split_info else 0,
                "fee_burned": fee_split_info.get("burn_share", 0) if fee_split_info else 0,
                "idempotency_key": idempotency_key,
            }
        }

        gps_data = None
        if gps_lat is not None and gps_lng is not None:
            gps_data = {"lat": gps_lat, "lng": gps_lng}
            tx["gps_data"] = gps_data
            tx["gps_recorded"] = True

        chain.append(tx)
        save_json(CHAIN_FILE, chain)
        # Also persist to tx_log for wallet history
        persist_normalized_tx(tx)
        update_last_block(tx, is_block=False)

        _track_music_play(
            track_id=track_id,
            wallet_address=from_address,
            artist_address=artist_address,
            duration_seconds=duration_seconds,
            gps_lat=gps_lat,
            gps_lng=gps_lng,
            tip_amount=amount if token_symbol == "THR" else 0.0,
        )

        if gps_data:
            record_training_contribution(
                device_id=f"TIPPER-{from_address[:16]}",
                wallet_address=from_address,
                data_type="music_telemetry",
                data_points=1,
                gps_data=gps_data
            )

        event = emit_crosschain_event("MUSIC_TIP", {
            "tx_id": tx_id,
            "track_id": track_id,
            "from": from_address,
            "to": artist_address,
            "token_symbol": token_symbol,
            "amount": str(amount_dec),
            "fee": str(network_fee),
            "idempotency_key": idempotency_key,
        }, status="confirmed")

        response_payload = {
            "status": "success",
            "tx_status": "confirmed",
            "event_id": event.get("event_id"),
            "tx_id": tx_id,
            "token_symbol": token_symbol,
            "idempotency_key": idempotency_key,
            "amount": amount,
            "artist_amount": artist_amount,
            "network_fee": network_fee,
            "fee_split": fee_split_info,
            "new_balance": new_balance,
            "gps_recorded": bool(gps_lat and gps_lng),
            "t2e_contribution_recorded": bool(gps_data),
            "idempotent_replay": False,
        }

        idempotency_state["records"][scope_id].update({
            "status": "confirmed",
            "tx_id": tx_id,
            "event_id": event.get("event_id"),
            "response": response_payload,
            "confirmed_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        })
        _save_music_tip_idempotency(idempotency_state)

        return jsonify(response_payload), 200


@app.route("/api/v1/music/search")
def api_v1_music_search():
    """Search tracks by title, artist, or genre"""
    query = (request.args.get("q") or "").strip().lower()
    genre = (request.args.get("genre") or "").strip()

    if not query and not genre:
        return jsonify({"status": "error", "message": "Search query or genre required"}), 400

    registry = load_music_registry()
    tracks = registry["tracks"]

    results = []
    for track in tracks:
        if not track.get("published", True):
            continue

        match = False
        if query:
            if query in track.get("title", "").lower():
                match = True
            elif query in track.get("artist_name", "").lower():
                match = True
            elif query in track.get("genre", "").lower():
                match = True
            elif query in track.get("description", "").lower():
                match = True

        if genre and not match:
            if track.get("genre", "").lower() == genre.lower():
                match = True

        if match or (genre and track.get("genre", "").lower() == genre.lower()):
            track["play_count"] = len(registry["plays"].get(track["id"], []))
            results.append(track)

    return jsonify({
        "status": "success",
        "query": query,
        "genre": genre,
        "results": results
    }), 200


# ─── PRIORITY 10: MUSIC PLAYLISTS ──────────────────────────────────────────────
MUSIC_PLAYLISTS_DIR = os.path.join(DATA_DIR, "music", "playlists")
os.makedirs(MUSIC_PLAYLISTS_DIR, exist_ok=True)

def _get_playlist_rows(owner_address: str | None = None):
    if not USE_SQLITE_LEDGER:
        return []
    query = "SELECT id, owner_address, title, created_at, updated_at FROM music_playlists"
    params: tuple = ()
    if owner_address:
        query += " WHERE owner_address = ?"
        params = (owner_address,)
    query += " ORDER BY updated_at DESC"
    with _get_ledger_db_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def _get_playlist_items(playlist_ids: list[str]):
    if not USE_SQLITE_LEDGER or not playlist_ids:
        return {}
    placeholders = ",".join("?" for _ in playlist_ids)
    query = f"""
        SELECT playlist_id, track_id, position, added_at
        FROM music_playlist_items
        WHERE playlist_id IN ({placeholders})
        ORDER BY position ASC, added_at ASC
    """
    with _get_ledger_db_connection() as conn:
        rows = conn.execute(query, playlist_ids).fetchall()
    items_map: dict[str, list[str]] = {}
    for row in rows:
        items_map.setdefault(row["playlist_id"], []).append(row["track_id"])
    return items_map


def _hydrate_playlists(playlists: list[dict]):
    registry = load_music_registry()
    track_map = {t.get("id"): enrich_track_media(dict(t)) for t in registry.get("tracks", [])}
    playlist_ids = [p["id"] for p in playlists]
    items_map = _get_playlist_items(playlist_ids)
    hydrated = []
    for playlist in playlists:
        track_ids = items_map.get(playlist["id"], [])
        tracks = [track_map[tid] for tid in track_ids if tid in track_map]
        hydrated.append({
            "id": playlist["id"],
            "playlist_id": playlist["id"],
            "owner_address": playlist["owner_address"],
            "title": playlist["title"],
            "name": playlist["title"],
            "created_at": playlist["created_at"],
            "updated_at": playlist["updated_at"],
            "track_ids": track_ids,
            "tracks": tracks,
            "track_count": len(track_ids),
        })
    return hydrated


def _create_music_playlist(owner_address: str, title: str):
    if not USE_SQLITE_LEDGER:
        raise RuntimeError("SQLite disabled")
    playlist_id = f"pl_{int(time.time())}_{secrets.token_hex(4)}"
    now = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    with _get_ledger_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO music_playlists (id, owner_address, title, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (playlist_id, owner_address, title, now, now),
        )
    return {
        "id": playlist_id,
        "playlist_id": playlist_id,
        "owner_address": owner_address,
        "title": title,
        "name": title,
        "created_at": now,
        "updated_at": now,
        "track_ids": [],
        "tracks": [],
        "track_count": 0,
    }


def _add_track_to_playlist(playlist_id: str, track_id: str, owner_address: str | None = None):
    if not USE_SQLITE_LEDGER:
        raise RuntimeError("SQLite disabled")
    with _get_ledger_db_connection() as conn:
        playlist = conn.execute(
            "SELECT id, owner_address FROM music_playlists WHERE id = ?",
            (playlist_id,),
        ).fetchone()
        if not playlist:
            return False, "Playlist not found"
        if owner_address and playlist["owner_address"] != owner_address:
            return False, "Unauthorized"

        row = conn.execute(
            "SELECT MAX(position) AS max_pos FROM music_playlist_items WHERE playlist_id = ?",
            (playlist_id,),
        ).fetchone()
        next_pos = int(row["max_pos"] or 0) + 1
        now = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
        conn.execute(
            """
            INSERT OR IGNORE INTO music_playlist_items (playlist_id, track_id, position, added_at)
            VALUES (?, ?, ?, ?)
            """,
            (playlist_id, track_id, next_pos, now),
        )
        conn.execute(
            "UPDATE music_playlists SET updated_at = ? WHERE id = ?",
            (now, playlist_id),
        )
    return True, ""


def _remove_track_from_playlist(playlist_id: str, track_id: str, owner_address: str | None = None):
    if not USE_SQLITE_LEDGER:
        raise RuntimeError("SQLite disabled")
    with _get_ledger_db_connection() as conn:
        playlist = conn.execute(
            "SELECT id, owner_address FROM music_playlists WHERE id = ?",
            (playlist_id,),
        ).fetchone()
        if not playlist:
            return False, "Playlist not found"
        if owner_address and playlist["owner_address"] != owner_address:
            return False, "Unauthorized"
        conn.execute(
            "DELETE FROM music_playlist_items WHERE playlist_id = ? AND track_id = ?",
            (playlist_id, track_id),
        )
        now = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
        conn.execute(
            "UPDATE music_playlists SET updated_at = ? WHERE id = ?",
            (now, playlist_id),
        )
    return True, ""


def _delete_music_playlist(playlist_id: str, owner_address: str | None = None):
    if not USE_SQLITE_LEDGER:
        raise RuntimeError("SQLite disabled")
    with _get_ledger_db_connection() as conn:
        playlist = conn.execute(
            "SELECT id, owner_address FROM music_playlists WHERE id = ?",
            (playlist_id,),
        ).fetchone()
        if not playlist:
            return False, "Playlist not found"
        if owner_address and playlist["owner_address"] != owner_address:
            return False, "Unauthorized"
        conn.execute("DELETE FROM music_playlist_items WHERE playlist_id = ?", (playlist_id,))
        conn.execute("DELETE FROM music_playlists WHERE id = ?", (playlist_id,))
    return True, ""



def repair_music_wallet_bindings(old_address: str, new_v1_address: str) -> dict:
    """Authoritative repair for live Decent Music playlist/offline stores."""
    moved_refs = 0
    playlist_moved = 0
    offline_moved = 0
    scanned_files = 0
    repaired_files = 0
    binding_fields = {
        'wallet', 'wallet_address', 'thr_address', 'address',
        'owner', 'owner_address', 'creator', 'creator_address',
        'artist', 'artist_address', 'artist_wallet', 'uploader', 'uploader_address',
        'payout_address', 'royalty_address', 'user_address', 'listener_address', 'from', 'to',
    }

    def rewrite(obj):
        nonlocal moved_refs
        if isinstance(obj, dict):
            for k, v in list(obj.items()):
                if k in binding_fields and v == old_address:
                    obj[k] = new_v1_address
                    moved_refs += 1
                else:
                    rewrite(v)
        elif isinstance(obj, list):
            for item in obj:
                rewrite(item)

    def contains(obj):
        if isinstance(obj, dict):
            return any((k in binding_fields and v == old_address) or contains(v) for k, v in obj.items())
        if isinstance(obj, list):
            return any(contains(i) for i in obj)
        return False

    if USE_SQLITE_LEDGER:
        scanned_files += 1
        with _get_ledger_db_connection() as conn:
            rows = conn.execute("SELECT id FROM music_playlists WHERE owner_address = ?", (old_address,)).fetchall()
            playlist_ids = [row["id"] for row in rows]
            for playlist_id in playlist_ids:
                exists_new = conn.execute(
                    "SELECT id FROM music_playlists WHERE id = ? AND owner_address = ?",
                    (playlist_id, new_v1_address),
                ).fetchone()
                if exists_new:
                    conn.execute("DELETE FROM music_playlists WHERE id = ? AND owner_address = ?", (playlist_id, old_address))
                else:
                    conn.execute(
                        "UPDATE music_playlists SET owner_address = ? WHERE id = ? AND owner_address = ?",
                        (new_v1_address, playlist_id, old_address),
                    )
                    playlist_moved += 1
                    moved_refs += 1
            if playlist_ids:
                repaired_files += 1

    scanned_files += 1
    old_offline_file = os.path.join(MUSIC_PLAYLISTS_DIR, f"{old_address}_offline.json")
    new_offline_file = os.path.join(MUSIC_PLAYLISTS_DIR, f"{new_v1_address}_offline.json")
    old_offline = load_json(old_offline_file, {"tracks": []}) or {"tracks": []}
    old_tracks = list(old_offline.get("tracks") or [])
    if old_tracks:
        new_offline = load_json(new_offline_file, {"tracks": []}) or {"tracks": []}
        merged = list(new_offline.get("tracks") or [])
        for item in old_tracks:
            key = item.get("track_id") if isinstance(item, dict) else item
            if isinstance(item, dict):
                rewrite(item)
            if not any((x.get("track_id") if isinstance(x, dict) else x) == key for x in merged):
                merged.append(item)
                offline_moved += 1
                moved_refs += 1
        new_offline["tracks"] = merged
        if old_offline.get("updated_at"):
            new_offline["updated_at"] = old_offline.get("updated_at")
        save_json(new_offline_file, new_offline)
        old_offline["tracks"] = []
        old_offline["migrated_to"] = new_v1_address
        save_json(old_offline_file, old_offline)
        repaired_files += 1

    scanned_files += 1
    registry = load_music_registry()
    before = json.dumps(registry, sort_keys=True)
    rewrite(registry)
    if json.dumps(registry, sort_keys=True) != before:
        save_music_registry(registry)
        repaired_files += 1

    remaining_playlist = 0
    if USE_SQLITE_LEDGER:
        with _get_ledger_db_connection() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM music_playlists WHERE owner_address = ?", (old_address,)).fetchone()
            remaining_playlist = int(row["c"] if row else 0)
    remaining_offline = len((load_json(old_offline_file, {"tracks": []}) or {"tracks": []}).get("tracks") or [])
    remaining_registry = 1 if contains(load_music_registry()) else 0
    remaining = remaining_playlist + remaining_offline + remaining_registry
    return {
        "ok": remaining == 0,
        "moved_refs": moved_refs,
        "music_moved_count": moved_refs,
        "music_playlist_moved_count": playlist_moved,
        "music_offline_moved_count": offline_moved,
        "music_scanned_files": scanned_files,
        "music_repaired_files": repaired_files,
        "remaining_old_music_binding_count": remaining,
    }

@app.route("/api/music/playlists/<wallet>", methods=["GET"])
def api_music_get_playlists(wallet):
    """
    PRIORITY 10: Get all playlists for a wallet.
    Returns list of playlists with metadata.
    """
    try:
        playlists = _get_playlist_rows(wallet)
        hydrated = _hydrate_playlists(playlists)

        return jsonify({
            "ok": True,
            "wallet": wallet,
            "playlists": hydrated,
            "total": len(hydrated)
        }), 200
    except Exception as e:
        # PRIORITY 10: Graceful degradation
        app.logger.error(f"Failed to load playlists for {wallet}: {e}")
        return jsonify({
            "ok": False,
            "mode": "degraded",
            "error": "Failed to load playlists",
            "wallet": wallet,
            "playlists": []
        }), 200

@app.route("/api/music/playlists/<wallet>", methods=["POST"])
def api_music_create_playlist(wallet):
    """
    PRIORITY 10: Create new playlist for wallet.
    Stores in DATA_DIR/music/playlists/<wallet>.json
    """
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({"ok": False, "error": "read_only_node"}), 403

    data = request.get_json() or {}
    signed_address, auth_error = _music_signed_json_auth(data, "music_playlist_create", wallet)
    if auth_error:
        return auth_error

    name = data.get("name", "").strip()
    description = data.get("description", "").strip()
    track_ids = data.get("track_ids", [])
    is_public = data.get("is_public", False)

    if not name:
        return jsonify({"ok": False, "error": "Playlist name required"}), 400

    try:
        new_playlist = _create_music_playlist(signed_address, name)
        if track_ids:
            for track_id in track_ids:
                _add_track_to_playlist(new_playlist["id"], track_id, signed_address)
        app.logger.info(f"🎵 Playlist Created: {name} → {signed_address} | {len(track_ids)} tracks")

        return jsonify({
            "ok": True,
            "status": "success",
            "playlist": new_playlist
        }), 201

    except Exception as e:
        # PRIORITY 10: Graceful degradation - never crash
        app.logger.error(f"Failed to create playlist for {wallet}: {e}")
        return jsonify({
            "ok": False,
            "mode": "degraded",
            "error": "Failed to create playlist. Storage temporarily unavailable."
        }), 200

@app.route("/api/music/playlists/<wallet>/<playlist_id>", methods=["DELETE"])
def api_music_delete_playlist(wallet, playlist_id):
    """PRIORITY 10: Delete playlist."""
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({"ok": False, "error": "read_only_node"}), 403

    try:
        data = request.get_json(silent=True) or {}
        signed_address, auth_error = _music_signed_json_auth(data, "music_playlist_delete", wallet)
        if auth_error:
            return auth_error
        deleted, message = _delete_music_playlist(playlist_id, signed_address)
        if not deleted:
            return jsonify({"ok": False, "error": message}), 404

        return jsonify({
            "ok": True,
            "status": "success",
            "message": f"Playlist {playlist_id} deleted"
        }), 200

    except Exception as e:
        app.logger.error(f"Failed to delete playlist {playlist_id}: {e}")
        return jsonify({
            "ok": False,
            "mode": "degraded",
            "error": "Failed to delete playlist"
        }), 200

@app.route("/api/music/offline/save", methods=["POST"])
def api_music_offline_save():
    """
    PRIORITY 10: Save track for offline listening.
    Offline storage is a non-financial state change. Direct tips use the
    separate signed music tip endpoint and never piggyback on this request.
    """
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({"ok": False, "error": "read_only_node"}), 403

    data = request.get_json() or {}
    wallet, auth_error = _music_signed_json_auth(data, "music_offline_save")
    if auth_error:
        return auth_error

    track_id = data.get("track_id", "").strip()

    if not track_id:
        return jsonify({"ok": False, "error": "Missing track_id"}), 400
    if data.get("send_tip"):
        return jsonify({
            "ok": False,
            "error": "offline_tip_requires_direct_tip",
            "message": "Offline save does not mutate the ledger; use the signed direct tip flow separately.",
        }), 409

    try:
        # Validate the track before recording the offline preference.
        registry = load_music_registry()
        track = next((t for t in registry["tracks"] if t["id"] == track_id), None)

        if not track:
            return jsonify({"ok": False, "error": "Track not found"}), 404

        tip_sent = False

        # Save to offline storage
        offline_file = os.path.join(MUSIC_PLAYLISTS_DIR, f"{wallet}_offline.json")
        offline_data = load_json(offline_file, {"tracks": []})

        if track_id not in offline_data.get("tracks", []):
            offline_data.setdefault("tracks", []).append(track_id)
            offline_data["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
            save_json(offline_file, offline_data)

        return jsonify({
            "ok": True,
            "status": "success",
            "track_id": track_id,
            "saved_offline": True,
            "tip_sent": tip_sent,
            "tip_amount": 0,
            "message": "Track saved for offline listening"
        }), 200

    except Exception as e:
        # PRIORITY 10: Graceful degradation
        app.logger.error(f"Failed to save offline track {track_id}: {e}")
        return jsonify({
            "ok": False,
            "mode": "degraded",
            "error": "Failed to save offline track. Storage temporarily unavailable."
        }), 200

@app.route("/api/music/offline/<wallet>", methods=["GET"])
def api_music_get_offline(wallet):
    """
    PRIORITY 10: Get all offline tracks for a wallet.
    Returns full track objects for offline playback.
    """
    try:
        offline_file = os.path.join(MUSIC_PLAYLISTS_DIR, f"{wallet}_offline.json")
        offline_data = load_json(offline_file, {"tracks": []})
        track_ids = offline_data.get("tracks", [])

        # Load music registry and get full track objects
        registry = load_music_registry()
        tracks = []
        for track_id in track_ids:
            track = next((t for t in registry["tracks"] if t["id"] == track_id), None)
            if track:
                tracks.append(enrich_track_media(track))

        return jsonify({
            "ok": True,
            "status": "success",
            "wallet": wallet,
            "tracks": tracks,
            "updated_at": offline_data.get("updated_at", "")
        }), 200

    except Exception as e:
        app.logger.error(f"Failed to load offline tracks for {wallet}: {e}")
        return jsonify({
            "ok": False,
            "mode": "degraded",
            "error": "Failed to load offline tracks"
        }), 200

@app.route("/api/music/offline/<wallet>/<track_id>", methods=["DELETE"])
def api_music_remove_offline(wallet, track_id):
    """PRIORITY 10: Remove track from offline storage."""
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({"ok": False, "error": "read_only_node"}), 403

    try:
        data = request.get_json(silent=True) or {}
        signed_address, auth_error = _music_signed_json_auth(data, "music_offline_remove", wallet)
        if auth_error:
            return auth_error
        offline_file = os.path.join(MUSIC_PLAYLISTS_DIR, f"{signed_address}_offline.json")
        offline_data = load_json(offline_file, {"tracks": []})

        if track_id in offline_data.get("tracks", []):
            offline_data["tracks"].remove(track_id)
            offline_data["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
            save_json(offline_file, offline_data)

            return jsonify({
                "ok": True,
                "status": "success",
                "message": "Track removed from offline storage"
            }), 200
        else:
            return jsonify({
                "ok": False,
                "error": "Track not found in offline storage"
            }), 404

    except Exception as e:
        app.logger.error(f"Failed to remove offline track {track_id}: {e}")
        return jsonify({
            "ok": False,
            "mode": "degraded",
            "error": "Failed to remove offline track"
        }), 200

@app.route("/api/music/playlists/<wallet>/<playlist_id>/add", methods=["POST"])
def api_music_playlist_add_track(wallet, playlist_id):
    """PRIORITY 10: Add track to playlist."""
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({"ok": False, "error": "read_only_node"}), 403

    data = request.get_json() or {}
    signed_address, auth_error = _music_signed_json_auth(data, "music_playlist_add", wallet)
    if auth_error:
        return auth_error
    track_id = data.get("track_id", "").strip()

    if not track_id:
        return jsonify({"ok": False, "error": "Missing track_id"}), 400

    try:
        added, message = _add_track_to_playlist(playlist_id, track_id, signed_address)
        if not added:
            return jsonify({"ok": False, "error": message}), 404

        return jsonify({
            "ok": True,
            "status": "success",
            "message": "Track added to playlist"
        }), 200

    except Exception as e:
        app.logger.error(f"Failed to add track to playlist: {e}")
        return jsonify({
            "ok": False,
            "mode": "degraded",
            "error": "Failed to add track to playlist"
        }), 200

@app.route("/api/music/playlists/<wallet>/<playlist_id>/remove", methods=["POST"])
def api_music_playlist_remove_track(wallet, playlist_id):
    """PRIORITY 10: Remove track from playlist."""
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({"ok": False, "error": "read_only_node"}), 403

    data = request.get_json() or {}
    signed_address, auth_error = _music_signed_json_auth(data, "music_playlist_remove", wallet)
    if auth_error:
        return auth_error
    track_id = data.get("track_id", "").strip()

    if not track_id:
        return jsonify({"ok": False, "error": "Missing track_id"}), 400

    try:
        removed, message = _remove_track_from_playlist(playlist_id, track_id, signed_address)
        if not removed:
            return jsonify({"ok": False, "error": message}), 404

        return jsonify({
            "ok": True,
            "status": "success",
            "message": "Track removed from playlist"
        }), 200

    except Exception as e:
        app.logger.error(f"Failed to remove track from playlist: {e}")
        return jsonify({
            "ok": False,
            "mode": "degraded",
            "error": "Failed to remove track from playlist"
        }), 200

@app.route("/api/music/playlists/<wallet>/<playlist_id>", methods=["GET"])
def api_music_get_playlist_tracks(wallet, playlist_id):
    """PRIORITY 10: Get full track objects for a playlist."""
    try:
        playlists = _get_playlist_rows(wallet)
        playlist = next((p for p in playlists if p["id"] == playlist_id), None)
        if not playlist:
            return jsonify({"ok": False, "error": "Playlist not found"}), 404
        hydrated = _hydrate_playlists([playlist])[0]

        return jsonify({
            "ok": True,
            "status": "success",
            "playlist": hydrated
        }), 200

    except Exception as e:
        app.logger.error(f"Failed to load playlist tracks: {e}")
        return jsonify({
            "ok": False,
            "mode": "degraded",
            "error": "Failed to load playlist tracks"
        }), 200


# ─── PR-5: Music/Playlists On-Chain Integration ─────────────────────────────

@app.route("/api/music/library", methods=["GET"])
def api_music_library():
    """
    PR-5: Get music library for address (chain-derived).
    Returns all music_track_add transactions for this address.
    """
    address = (request.args.get("address") or "").strip()
    if not address:
        return jsonify({"ok": False, "error": "address required"}), 400

    try:
        chain = load_json(CHAIN_FILE, [])
        library = []

        # PR-5b: Build set of deleted track IDs
        deleted_tracks = set()
        for tx in chain:
            if not isinstance(tx, dict):
                continue
            tx_type = (tx.get("type") or tx.get("kind") or "").lower()
            if tx_type == "music_track_delete":
                meta = tx.get("meta") or {}
                track_id = meta.get("track_id")
                if track_id:
                    deleted_tracks.add(track_id)

        for tx in chain:
            if not isinstance(tx, dict):
                continue

            tx_type = (tx.get("type") or tx.get("kind") or "").lower()
            if tx_type == "music_track_add":
                meta = tx.get("meta") or {}
                track_id = meta.get("track_id") or tx.get("tx_id")

                # PR-5b: Skip deleted tracks
                if track_id in deleted_tracks:
                    continue

                # Only include tracks added by this address
                if tx.get("from") == address or meta.get("added_by") == address:
                    library.append({
                        "track_id": track_id,
                        "title": meta.get("title", "Unknown"),
                        "artist": meta.get("artist", "Unknown"),
                        "album": meta.get("album"),
                        "duration": meta.get("duration"),
                        "source_url": meta.get("source_url"),
                        "ipfs_cid": meta.get("ipfs_cid"),
                        "cover_url": meta.get("cover_url"),
                        "added_by": meta.get("added_by") or tx.get("from"),
                        "added_at": tx.get("timestamp"),
                        "tx_id": tx.get("tx_id"),
                    })

        return jsonify({
            "ok": True,
            "address": address,
            "library": library,
            "total": len(library)
        }), 200

    except Exception as e:
        app.logger.error(f"Failed to load music library for {address}: {e}")
        return jsonify({"ok": False, "error": "Failed to load library"}), 500


@app.route("/api/music/playlists", methods=["GET"])
def api_music_playlists():
    """Get playlists for address (DB-backed)."""
    address = (request.args.get("address") or "").strip()
    if not address:
        return jsonify({"ok": False, "error": "address required"}), 400

    try:
        playlists = _get_playlist_rows(address)
        hydrated = _hydrate_playlists(playlists)
        return jsonify({
            "ok": True,
            "address": address,
            "playlists": hydrated,
            "total": len(hydrated)
        }), 200
    except Exception as e:
        app.logger.error(f"Failed to load playlists for {address}: {e}")
        return jsonify({"ok": False, "error": "Failed to load playlists", "playlists": []}), 200


@app.route("/api/music/playlists", methods=["POST"])
def api_music_playlists_create():
    """Create a new playlist (DB-backed)."""
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({"ok": False, "error": "read_only_node"}), 403

    data = request.get_json() or {}
    address, auth_error = _music_signed_json_auth(data, "music_playlist_create")
    if auth_error:
        return auth_error
    title = (data.get("title") or data.get("name") or "").strip()
    track_ids = data.get("track_ids") or []

    if not address or not title:
        return jsonify({"ok": False, "error": "address and title required"}), 400

    try:
        playlist = _create_music_playlist(address, title)
        if isinstance(track_ids, list):
            for track_id in track_ids:
                if track_id:
                    _add_track_to_playlist(playlist["id"], str(track_id), address)
        return jsonify({"ok": True, "playlist": playlist}), 201
    except Exception as e:
        app.logger.error(f"Failed to create playlist for {address}: {e}")
        return jsonify({"ok": False, "error": "Failed to create playlist"}), 200


@app.route("/api/music/playlists/create", methods=["POST"])
def api_music_playlists_create_alias():
    """Alias for playlist creation (wallet module)."""
    return api_music_playlists_create()


@app.route("/api/music/playlists/add_track", methods=["POST"])
def api_music_playlists_add_track():
    """Add a track to a playlist (DB-backed)."""
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({"ok": False, "error": "read_only_node"}), 403

    data = request.get_json() or {}
    address, auth_error = _music_signed_json_auth(data, "music_playlist_add")
    if auth_error:
        return auth_error
    playlist_id = (data.get("playlist_id") or "").strip()
    track_id = (data.get("track_id") or "").strip()

    if not playlist_id or not track_id:
        return jsonify({"ok": False, "error": "playlist_id and track_id required"}), 400

    try:
        added, message = _add_track_to_playlist(playlist_id, track_id, address or None)
        if not added:
            return jsonify({"ok": False, "error": message}), 404
        return jsonify({"ok": True, "message": "Track added"}), 200
    except Exception as e:
        app.logger.error(f"Failed to add track {track_id} to playlist {playlist_id}: {e}")
        return jsonify({"ok": False, "error": "Failed to add track"}), 200


@app.route("/api/music/playlists/<playlist_id>/items", methods=["POST"])
def api_music_playlist_add_item(playlist_id):
    """Add a track to a playlist (DB-backed)."""
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({"ok": False, "error": "read_only_node"}), 403

    data = request.get_json() or {}
    address, auth_error = _music_signed_json_auth(data, "music_playlist_add")
    if auth_error:
        return auth_error
    track_id = (data.get("track_id") or "").strip()
    if not track_id:
        return jsonify({"ok": False, "error": "track_id required"}), 400

    try:
        added, message = _add_track_to_playlist(playlist_id, track_id, address or None)
        if not added:
            return jsonify({"ok": False, "error": message}), 404
        return jsonify({"ok": True, "message": "Track added"}), 200
    except Exception as e:
        app.logger.error(f"Failed to add track {track_id} to playlist {playlist_id}: {e}")
        return jsonify({"ok": False, "error": "Failed to add track"}), 200


@app.route(
    "/api/music/playlists/<playlist_id>/items/<track_id>",
    methods=["DELETE"],
    endpoint="api_music_playlist_remove_item_v2",
)
def api_music_playlist_remove_item(playlist_id, track_id):
    """Remove a track from a playlist (DB-backed)."""
    if READ_ONLY or NODE_ROLE != "master":
        return jsonify({"ok": False, "error": "read_only_node"}), 403

    data = request.get_json(silent=True) or {}
    address, auth_error = _music_signed_json_auth(data, "music_playlist_remove")
    if auth_error:
        return auth_error
    if not track_id:
        return jsonify({"ok": False, "error": "track_id required"}), 400

    try:
        removed, message = _remove_track_from_playlist(playlist_id, track_id, address or None)
        if not removed:
            return jsonify({"ok": False, "error": message}), 404
        return jsonify({"ok": True, "message": "Track removed"}), 200
    except Exception as e:
        app.logger.error(f"Failed to remove track {track_id} from playlist {playlist_id}: {e}")
        return jsonify({"ok": False, "error": "Failed to remove track"}), 200

@app.route("/api/music/playlist/update", methods=["POST"])
def api_music_playlist_update():
    """
    PR-5: Update playlist (writes on-chain transaction).
    Actions: create, add_track, remove_track, reorder
    """
    data = request.get_json() or {}
    address = data.get("address", "").strip()
    action = data.get("action", "").strip()

    if not address or not action:
        return jsonify({"ok": False, "error": "address and action required"}), 400

    try:
        chain = load_json(CHAIN_FILE, [])
        ts = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())

        # Action: create
        if action == "create":
            name = data.get("name", "").strip()
            if not name:
                return jsonify({"ok": False, "error": "name required for create action"}), 400

            playlist_id = f"pl_{int(time.time())}_{secrets.token_hex(4)}"
            tx_id = f"PLAYLIST-CREATE-{int(time.time())}-{secrets.token_hex(4)}"

            tx = {
                "type": "playlist_create",
                "kind": "music",
                "from": address,
                "timestamp": ts,
                "tx_id": tx_id,
                "status": "confirmed",
                "meta": {
                    "playlist_id": playlist_id,
                    "name": name,
                    "owner": address,
                    "visibility": data.get("visibility", "private"),
                }
            }
            chain.append(tx)
            save_json(CHAIN_FILE, chain)

            return jsonify({"ok": True, "tx_id": tx_id, "playlist_id": playlist_id}), 200

        # Action: add_track
        elif action == "add_track":
            playlist_id = data.get("playlist_id", "").strip()
            track_id = data.get("track_id", "").strip()

            if not playlist_id or not track_id:
                return jsonify({"ok": False, "error": "playlist_id and track_id required"}), 400

            tx_id = f"PLAYLIST-ADD-{int(time.time())}-{secrets.token_hex(4)}"

            tx = {
                "type": "playlist_add_track",
                "kind": "music",
                "from": address,
                "timestamp": ts,
                "tx_id": tx_id,
                "status": "confirmed",
                "meta": {
                    "playlist_id": playlist_id,
                    "track_id": track_id,
                    "position": data.get("position"),
                }
            }
            chain.append(tx)
            save_json(CHAIN_FILE, chain)

            return jsonify({"ok": True, "tx_id": tx_id}), 200

        # Action: remove_track
        elif action == "remove_track":
            playlist_id = data.get("playlist_id", "").strip()
            track_id = data.get("track_id", "").strip()

            if not playlist_id or not track_id:
                return jsonify({"ok": False, "error": "playlist_id and track_id required"}), 400

            tx_id = f"PLAYLIST-REMOVE-{int(time.time())}-{secrets.token_hex(4)}"

            tx = {
                "type": "playlist_remove_track",
                "kind": "music",
                "from": address,
                "timestamp": ts,
                "tx_id": tx_id,
                "status": "confirmed",
                "meta": {
                    "playlist_id": playlist_id,
                    "track_id": track_id,
                }
            }
            chain.append(tx)
            save_json(CHAIN_FILE, chain)

            return jsonify({"ok": True, "tx_id": tx_id}), 200

        # Action: reorder
        elif action == "reorder":
            playlist_id = data.get("playlist_id", "").strip()
            track_ids = data.get("track_ids")

            if not playlist_id or not isinstance(track_ids, list):
                return jsonify({"ok": False, "error": "playlist_id and track_ids array required"}), 400

            tx_id = f"PLAYLIST-REORDER-{int(time.time())}-{secrets.token_hex(4)}"

            tx = {
                "type": "playlist_reorder",
                "kind": "music",
                "from": address,
                "timestamp": ts,
                "tx_id": tx_id,
                "status": "confirmed",
                "meta": {
                    "playlist_id": playlist_id,
                    "track_ids": track_ids,
                }
            }
            chain.append(tx)
            save_json(CHAIN_FILE, chain)

            return jsonify({"ok": True, "tx_id": tx_id}), 200

        # PR-5b: Action: track_delete (artist can delete track if not in playlists)
        elif action == "track_delete":
            track_id = data.get("track_id", "").strip()

            if not track_id:
                return jsonify({"ok": False, "error": "track_id required"}), 400

            # PR-5d: Validate track can be deleted (no plays, no tips)
            registry = load_music_registry()
            track = next((t for t in registry.get("tracks", []) if t.get("id") == track_id), None)

            if not track:
                return jsonify({
                    "ok": False,
                    "error": "TRACK_NOT_FOUND",
                    "message": "Track not found"
                }), 404

            # Only artist can delete their own track
            if track.get("artist_address") != address:
                return jsonify({
                    "ok": False,
                    "error": "UNAUTHORIZED",
                    "message": "You can only delete your own tracks"
                }), 403

            # Check play count
            play_count = len(registry.get("plays", {}).get(track_id, []))
            if play_count > 0:
                return jsonify({
                    "ok": False,
                    "error": "TRACK_HAS_PLAYS",
                    "message": f"Cannot delete track with {play_count} plays. Only tracks with no engagement can be deleted.",
                    "play_count": play_count
                }), 400

            # Check tips total
            tips_total = float(track.get("tips_total", 0))
            if tips_total > 0:
                return jsonify({
                    "ok": False,
                    "error": "TRACK_HAS_TIPS",
                    "message": f"Cannot delete track with {tips_total} THR in tips. Tipped tracks are encrypted and retained for IoT miner rewards.",
                    "tips_total": tips_total
                }), 400

            # Check if track is referenced in any playlists
            referenced_playlists = []
            for tx in chain:
                if not isinstance(tx, dict):
                    continue

                tx_type = (tx.get("type") or tx.get("kind") or "").lower()

                # Check playlist_add_track transactions
                if tx_type == "playlist_add_track":
                    meta = tx.get("meta") or {}
                    if meta.get("track_id") == track_id:
                        playlist_id = meta.get("playlist_id")
                        # Check if track was later removed from this playlist
                        removed = False
                        for later_tx in chain:
                            if not isinstance(later_tx, dict):
                                continue
                            later_type = (later_tx.get("type") or later_tx.get("kind") or "").lower()
                            if later_type == "playlist_remove_track":
                                later_meta = later_tx.get("meta") or {}
                                if (later_meta.get("playlist_id") == playlist_id and
                                    later_meta.get("track_id") == track_id):
                                    removed = True
                                    break

                        if not removed and playlist_id not in referenced_playlists:
                            referenced_playlists.append(playlist_id)

            # If track is in playlists, return error with list
            if referenced_playlists:
                return jsonify({
                    "ok": False,
                    "error": "TRACK_IN_PLAYLISTS",
                    "message": "Track is used in playlists. Remove from playlists first.",
                    "playlists": referenced_playlists
                }), 400

            # Track is not referenced, proceed with deletion
            tx_id = f"TRACK-DELETE-{int(time.time())}-{secrets.token_hex(4)}"

            tx = {
                "type": "music_track_delete",
                "kind": "music",
                "from": address,
                "timestamp": ts,
                "tx_id": tx_id,
                "status": "confirmed",
                "meta": {
                    "track_id": track_id,
                    "deleted_by": address,
                }
            }
            chain.append(tx)
            save_json(CHAIN_FILE, chain)

            return jsonify({"ok": True, "tx_id": tx_id}), 200

        else:
            return jsonify({"ok": False, "error": f"Invalid action: {action}"}), 400

    except Exception as e:
        app.logger.error(f"Failed to update playlist: {e}")
        return jsonify({"ok": False, "error": "Failed to update playlist"}), 500


# ─── Music Telemetry & T2E (Train-to-Earn) API ─────────────────────────────────

@app.route("/api/music/telemetry/stats", methods=["GET"])
def api_music_telemetry_stats():
    """
    Get music telemetry statistics including reward distribution pools.

    Returns:
    - AI pool balance and stats
    - Network pool balance and stats
    - T2E (Train-to-Earn) stats
    - Recent music play rewards
    """
    ai_pool = get_ai_pool_state()
    network_pool = get_network_pool_state()
    t2e_state = get_t2e_state()

    # Get recent music telemetry transactions
    chain = load_json(CHAIN_FILE, [])
    recent_music_rewards = [
        tx for tx in chain[-100:]
        if tx.get("type") in ("music_play_reward", "music_tip")
        and tx.get("reward_split")
    ][-20:]  # Last 20

    return jsonify({
        "ok": True,
        "reward_distribution": {
            "artist_percent": int(MUSIC_REWARD_ARTIST_PERCENT * 100),
            "network_percent": int(MUSIC_REWARD_NETWORK_PERCENT * 100),
            "ai_t2e_percent": int(MUSIC_REWARD_AI_PERCENT * 100)
        },
        "pools": {
            "ai_pool": {
                "balance": ai_pool.get("ai_pool_balance", 0),
                "total_music_contributions": ai_pool.get("total_music_tips", 0),
                "total_distributed": ai_pool.get("total_ai_distributed", 0),
                "rewards_count": ai_pool.get("total_ai_rewards_count", 0),
                "last_distribution": ai_pool.get("last_distribution_time")
            },
            "network_pool": {
                "balance": network_pool.get("network_pool_balance", 0),
                "total_contributions": network_pool.get("total_music_contributions", 0),
                "total_distributed": network_pool.get("total_distributed_to_nodes", 0),
                "distribution_count": network_pool.get("distribution_count", 0),
                "last_distribution": network_pool.get("last_distribution_time")
            }
        },
        "t2e": {
            "total_training_data_points": t2e_state.get("total_training_data_points", 0),
            "total_distributed": t2e_state.get("total_t2e_distributed", 0),
            "active_devices": len(t2e_state.get("device_contributions", {})),
            "last_distribution": t2e_state.get("last_distribution_time")
        },
        "recent_rewards": recent_music_rewards
    }), 200


@app.route("/api/t2e/status", methods=["GET"])
def api_t2e_status():
    """
    Get Train-to-Earn status for the requesting wallet.

    Query params:
    - wallet: Wallet address (optional, shows global stats if not provided)
    """
    wallet = request.args.get("wallet", "").strip()
    t2e_state = get_t2e_state()
    ai_pool = get_ai_pool_state()

    response = {
        "ok": True,
        "ai_pool_balance": ai_pool.get("ai_pool_balance", 0),
        "total_training_data_points": t2e_state.get("total_training_data_points", 0),
        "total_distributed": t2e_state.get("total_t2e_distributed", 0),
        "active_devices": len(t2e_state.get("device_contributions", {}))
    }

    if wallet:
        # Find contributions from devices owned by this wallet
        device_contributions = t2e_state.get("device_contributions", {})
        wallet_devices = [
            {"device_id": dev_id, **data}
            for dev_id, data in device_contributions.items()
            if data.get("wallet") == wallet
        ]
        response["wallet"] = wallet
        response["wallet_devices"] = wallet_devices
        response["wallet_total_contributions"] = sum(
            d.get("total_contributions", 0) for d in wallet_devices
        )

    return jsonify(response), 200


@app.route("/api/t2e/contribute", methods=["POST"])
def api_t2e_contribute():
    """
    Record a T2E training data contribution.

    Payload:
    - device_id: Device identifier (required)
    - wallet: Wallet address (required)
    - data_type: Type of data (music_telemetry, gps_driving, asic_validation, iot_sensor)
    - data_points: Number of data points (default: 1)
    - gps_data: GPS coordinates {lat, lng} (optional)
    """
    data = request.get_json() or {}
    device_id = (data.get("device_id") or "").strip()
    wallet = (data.get("wallet") or "").strip()
    data_type = (data.get("data_type") or "").strip() or "generic"
    data_points = int(data.get("data_points", 1))
    gps_data = data.get("gps_data")

    if not device_id or not wallet:
        return jsonify({"ok": False, "error": "device_id and wallet required"}), 400

    result = record_training_contribution(
        device_id=device_id,
        wallet_address=wallet,
        data_type=data_type,
        data_points=data_points,
        gps_data=gps_data
    )

    return jsonify({
        "ok": True,
        "contribution": result
    }), 200


@app.route("/api/t2e/distribute", methods=["POST"])
def api_t2e_distribute():
    """
    Trigger T2E reward distribution (admin only).

    Payload:
    - admin_secret: Admin authentication
    - min_contributions: Minimum contributions to qualify (default: 10)
    """
    data = request.get_json() or {}
    admin_secret = (data.get("admin_secret") or "").strip()
    min_contributions = int(data.get("min_contributions", 10))

    # Validate admin access
    expected_secret = os.getenv("ADMIN_SECRET") or os.getenv("THRONOS_ADMIN_SECRET")
    if not expected_secret or admin_secret != expected_secret:
        return jsonify({"ok": False, "error": "Unauthorized"}), 403

    tx_ids = distribute_t2e_rewards(min_contributions=min_contributions)

    return jsonify({
        "ok": True,
        "distributed_count": len(tx_ids),
        "tx_ids": tx_ids
    }), 200


@app.route("/api/network/pool/status", methods=["GET"])
def api_network_pool_status():
    """Get network pool status."""
    pool = get_network_pool_state()
    return jsonify({
        "ok": True,
        "pool": pool
    }), 200


# ─── ASIC & IoT Miner Contribution Endpoints ────────────────────────────────────

@app.route("/api/asic/contribute/block", methods=["POST"])
def api_asic_contribute_block():
    """
    Record ASIC contribution for storing/encrypting block data.

    ASICs help the network by:
    - Storing encrypted block data
    - Speeding up transaction validation
    - Supporting offline transactions (RadioNode/survival mode)

    Payload:
    - device_id: ASIC identifier (required)
    - wallet: Owner wallet address (required)
    - block_hash: Hash of block being stored
    - block_height: Block height
    - tx_count: Number of transactions in block
    - contribution_type: "block_storage", "network_relay", "offline_tx"
    """
    data = request.get_json() or {}
    device_id = (data.get("device_id") or "").strip()
    wallet = (data.get("wallet") or "").strip()
    block_hash = data.get("block_hash")
    block_height = data.get("block_height")
    tx_count = data.get("tx_count", 0)
    contribution_type = data.get("contribution_type", "block_storage")

    if not device_id or not wallet:
        return jsonify({"ok": False, "error": "device_id and wallet required"}), 400

    # Map contribution type to data_type
    type_mapping = {
        "block_storage": "asic_block_storage",
        "network_relay": "asic_network_relay",
        "offline_tx": "asic_offline_tx"
    }
    data_type = type_mapping.get(contribution_type, "asic_block_storage")

    # Calculate points based on contribution
    # More transactions = more work = more points
    base_points = 1
    if tx_count:
        base_points += min(int(tx_count) // 10, 10)  # Up to +10 bonus points

    block_data = {
        "block_hash": block_hash,
        "block_height": block_height,
        "tx_count": tx_count,
        "contribution_type": contribution_type
    }

    result = record_training_contribution(
        device_id=device_id,
        wallet_address=wallet,
        data_type=data_type,
        data_points=base_points,
        block_data=block_data
    )

    logger.info(f"[ASIC] Block contribution: {device_id}, type={contribution_type}, points={base_points}")

    return jsonify({
        "ok": True,
        "contribution": result,
        "points_earned": base_points,
        "contribution_type": contribution_type
    }), 200


@app.route("/api/asic/contribute/offline", methods=["POST"])
def api_asic_contribute_offline():
    """
    Record ASIC contribution for supporting offline/RadioNode transactions.

    This is critical for survival mode - when internet is down, ASICs and
    IoT miners help propagate transactions via radio/mesh networking.

    Payload:
    - device_id: ASIC/IoT miner identifier (required)
    - wallet: Owner wallet address (required)
    - tx_hash: Transaction hash being relayed
    - relay_method: "radio", "mesh", "bluetooth", "local"
    - hop_count: Number of hops this relay represents
    """
    data = request.get_json() or {}
    device_id = (data.get("device_id") or "").strip()
    wallet = (data.get("wallet") or "").strip()
    tx_hash = data.get("tx_hash")
    relay_method = data.get("relay_method", "mesh")
    hop_count = int(data.get("hop_count", 1))

    if not device_id or not wallet:
        return jsonify({"ok": False, "error": "device_id and wallet required"}), 400

    # Offline relay is valuable - bonus points for survival mode support
    points = 2 + min(hop_count, 5)  # 2 base + up to 5 for multi-hop

    block_data = {
        "tx_hash": tx_hash,
        "relay_method": relay_method,
        "hop_count": hop_count,
        "offline_relay": True,
        "survival_mode": True
    }

    result = record_training_contribution(
        device_id=device_id,
        wallet_address=wallet,
        data_type="asic_offline_tx",
        data_points=points,
        block_data=block_data
    )

    logger.info(f"[ASIC] Offline relay: {device_id}, method={relay_method}, hops={hop_count}, points={points}")

    return jsonify({
        "ok": True,
        "contribution": result,
        "points_earned": points,
        "relay_method": relay_method,
        "survival_mode_contribution": True
    }), 200


@app.route("/api/iot/contribute/mesh", methods=["POST"])
def api_iot_contribute_mesh():
    """
    Record IoT device contribution as mesh network relay.

    IoT miners help extend network coverage and support offline transactions.

    Payload:
    - device_id: IoT device identifier (required)
    - wallet: Owner wallet address (required)
    - relay_type: "wifi_mesh", "lora", "bluetooth", "radio"
    - packets_relayed: Number of packets/messages relayed
    - uptime_hours: Device uptime in hours
    """
    data = request.get_json() or {}
    device_id = (data.get("device_id") or "").strip()
    wallet = (data.get("wallet") or "").strip()
    relay_type = data.get("relay_type", "wifi_mesh")
    packets_relayed = int(data.get("packets_relayed", 1))
    uptime_hours = float(data.get("uptime_hours", 0))

    if not device_id or not wallet:
        return jsonify({"ok": False, "error": "device_id and wallet required"}), 400

    # Calculate points: base + packets bonus + uptime bonus
    points = 1
    points += min(packets_relayed // 100, 5)  # Up to +5 for packet volume
    points += min(int(uptime_hours // 24), 3)  # Up to +3 for uptime (per day)

    block_data = {
        "relay_type": relay_type,
        "packets_relayed": packets_relayed,
        "uptime_hours": uptime_hours
    }

    result = record_training_contribution(
        device_id=device_id,
        wallet_address=wallet,
        data_type="iot_mesh_relay",
        data_points=points,
        block_data=block_data
    )

    logger.info(f"[IoT] Mesh relay: {device_id}, type={relay_type}, packets={packets_relayed}, points={points}")

    return jsonify({
        "ok": True,
        "contribution": result,
        "points_earned": points,
        "relay_type": relay_type
    }), 200


@app.route("/api/miner/stats", methods=["GET"])
def api_miner_stats():
    """
    Get miner/device statistics for T2E rewards.

    Query params:
    - wallet: Filter by wallet address (optional)
    - device_id: Filter by specific device (optional)
    """
    wallet = request.args.get("wallet", "").strip() or None
    device_id = request.args.get("device_id", "").strip() or None

    t2e_state = get_t2e_state()
    device_contributions = t2e_state.get("device_contributions", {})

    # Filter devices
    devices = []
    for dev_id, data in device_contributions.items():
        if wallet and data.get("wallet") != wallet:
            continue
        if device_id and dev_id != device_id:
            continue

        devices.append({
            "device_id": dev_id,
            "wallet": data.get("wallet"),
            "total_contributions": data.get("total_contributions", 0),
            "data_types": data.get("data_types", {}),
            "first_contribution": data.get("first_contribution"),
            "last_contribution": data.get("last_contribution")
        })

    # Sort by contributions
    devices.sort(key=lambda x: x["total_contributions"], reverse=True)

    # Calculate totals by type
    totals_by_type = {}
    for dev in devices:
        for dtype, count in dev.get("data_types", {}).items():
            if dtype not in totals_by_type:
                totals_by_type[dtype] = 0
            totals_by_type[dtype] += count

    return jsonify({
        "ok": True,
        "devices": devices[:100],  # Limit to top 100
        "total_devices": len(devices),
        "totals_by_type": totals_by_type,
        "ai_pool_balance": get_ai_pool_state().get("ai_pool_balance", 0)
    }), 200


@app.route("/api/music/auto_reward", methods=["POST"])
def api_music_auto_reward():
    """
    Award automatic music listening reward with 80/10/10 split.

    Called when a listener completes a track or reaches a reward threshold.

    IMPORTANT: T2E (Train-to-Earn) rewards with GPS bonus are ONLY available for:
    - Android Auto devices
    - Apple CarPlay devices
    - Real-time trips (anti-GPS spoofing validation)

    Payload:
    - track_id: Track being played (required)
    - listener_address: Listener's wallet (required)
    - duration_seconds: How long they listened (required, min 30s)
    - gps_lat, gps_lng: GPS coordinates (requires car platform for T2E)
    - gps_speed: Current speed in km/h (helps validate real trip)
    - device_id: Device identifier (required for T2E)
    - platform: "android_auto" or "carplay" (required for T2E)
    """
    data = request.get_json() or {}
    track_id = (data.get("track_id") or "").strip()
    listener_address = (data.get("listener_address") or "").strip()
    duration_seconds = int(data.get("duration_seconds", 0))
    gps_lat = data.get("gps_lat")
    gps_lng = data.get("gps_lng")
    gps_speed = data.get("gps_speed")  # Speed in km/h
    device_id = data.get("device_id")
    platform = data.get("platform")  # "android_auto" or "carplay"

    if not track_id or not listener_address:
        return jsonify({"ok": False, "error": "track_id and listener_address required"}), 400

    # Minimum 30 seconds listening for reward
    if duration_seconds < 30:
        return jsonify({
            "ok": False,
            "error": "Minimum 30 seconds listening required for reward",
            "duration_seconds": duration_seconds
        }), 400

    # Get track info
    registry = load_music_registry()
    track = next((t for t in registry["tracks"] if t["id"] == track_id), None)
    if not track:
        return jsonify({"ok": False, "error": "Track not found"}), 404

    artist_address = track["artist_address"]

    # Calculate reward based on listening time
    # Base rate: 0.001 THR per 30 seconds (capped at track duration or 5 mins)
    BASE_REWARD_PER_30S = 0.001
    MAX_REWARD_DURATION = 300  # 5 minutes
    effective_duration = min(duration_seconds, MAX_REWARD_DURATION)
    base_reward = round((effective_duration / 30) * BASE_REWARD_PER_30S, 6)

    # T2E GPS bonus: +50% ONLY for verified Android Auto / CarPlay real-time trips
    gps_data = None
    t2e_eligible = False
    t2e_validation_result = None

    if gps_lat is not None and gps_lng is not None:
        # Build device info for validation
        device_info = {
            "device_id": device_id,
            "platform": platform,
            "wallet_address": listener_address,
            "device_type": platform
        }

        # Build GPS data
        gps_data_raw = {
            "lat": gps_lat,
            "lng": gps_lng,
            "speed": gps_speed
        }

        # Validate T2E eligibility (car platform + anti-spoofing)
        t2e_eligible, t2e_reason, t2e_details = validate_t2e_eligibility(device_info, gps_data_raw)

        t2e_validation_result = {
            "eligible": t2e_eligible,
            "reason": t2e_reason,
            "details": t2e_details
        }

        if t2e_eligible:
            # Verified real trip via Android Auto / CarPlay - apply GPS bonus
            base_reward = round(base_reward * 1.5, 6)
            gps_data = {"lat": gps_lat, "lng": gps_lng, "speed": gps_speed, "verified": True}
            logger.info(f"[T2E] Verified trip: {listener_address} on {platform}, reward={base_reward}")
        else:
            # GPS provided but not eligible for T2E (not car platform or possible spoofing)
            # Still record GPS but no bonus
            gps_data = {"lat": gps_lat, "lng": gps_lng, "speed": gps_speed, "verified": False}
            logger.warning(f"[T2E] Ineligible: {listener_address}, reason={t2e_reason}, details={t2e_details}")

    # Mint reward from system (this creates new THR for music ecosystem)
    # This is inflationary but controlled - music rewards come from the
    # music ecosystem allocation in tokenomics
    result = distribute_music_reward(
        total_amount=base_reward,
        artist_address=artist_address,
        listener_address=listener_address,
        track_id=track_id,
        track_title=track.get("title"),
        gps_data=gps_data,
        duration_seconds=duration_seconds,
        device_id=device_id
    )

    if result.get("ok"):
        # Track the music play in database
        _track_music_play(
            track_id=track_id,
            wallet_address=listener_address,
            artist_address=artist_address,
            duration_seconds=duration_seconds,
            gps_lat=gps_lat,
            gps_lng=gps_lng,
            tip_amount=base_reward
        )

        # Update play count in registry
        if track_id not in registry["plays"]:
            registry["plays"][track_id] = []
        registry["plays"][track_id].append({
            "listener": listener_address,
            "timestamp": time.time(),
            "datetime": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            "duration": duration_seconds,
            "reward": base_reward,
            "gps_recorded": bool(gps_data)
        })
        save_music_registry(registry)

        response = {
            "ok": True,
            "tx_id": result.get("tx_id"),
            "reward": base_reward,
            "splits": result.get("splits"),
            "gps_bonus_applied": t2e_eligible,
            "t2e_contribution": result.get("t2e_recorded", False) and t2e_eligible,
            "t2e_validation": t2e_validation_result
        }

        # Add helpful message if GPS provided but T2E not eligible
        if gps_data and not t2e_eligible:
            response["t2e_note"] = "GPS recorded but T2E bonus not applied. T2E requires Android Auto or Apple CarPlay with real-time trip verification."

        return jsonify(response), 200
    else:
        return jsonify(result), 400


@app.route("/api/music/plays/history", methods=["GET"])
def api_music_plays_history():
    """
    Get music play history with GPS telemetry data.

    Query params:
    - wallet: Filter by listener wallet (optional)
    - artist: Filter by artist address (optional)
    - track_id: Filter by track (optional)
    - limit: Max results (default 50)
    """
    wallet = request.args.get("wallet", "").strip() or None
    artist = request.args.get("artist", "").strip() or None
    track_id = request.args.get("track_id", "").strip() or None
    limit = min(int(request.args.get("limit", 50)), 200)

    plays = _get_music_plays(
        wallet_address=wallet,
        track_id=track_id,
        artist_address=artist,
        limit=limit
    )

    return jsonify({
        "ok": True,
        "plays": plays,
        "count": len(plays),
        "filters": {
            "wallet": wallet,
            "artist": artist,
            "track_id": track_id
        }
    }), 200


# ─── Token Explorer, NFT & Governance Pages ─────────────────────────────────

@app.route("/explorer")
def explorer_page():
    """Render the Token Explorer page"""
    return render_template("explorer.html")


@app.route("/nft")
def nft_page():
    """Render the NFT Marketplace page"""
    return render_template("nft.html")


@app.route("/governance")
def governance_page():
    """Render the Governance/DAO page"""
    return render_template("governance.html")


# ─── NFT API ─────────────────────────────────────────────────────────────────

NFT_REGISTRY_FILE = os.path.join(DATA_DIR, "nft_registry.json")

def load_nft_registry():
    return load_json(NFT_REGISTRY_FILE, {"nfts": [], "collections": {}})

def save_nft_registry(registry):
    save_json(NFT_REGISTRY_FILE, registry)


@app.route("/api/v1/nfts", methods=["GET"])
def api_v1_nfts():
    """Get all NFTs"""
    if READ_ONLY and not MASTER_INTERNAL_URL.startswith("http://localhost"):
        try:
            response = requests.get(f"{MASTER_INTERNAL_URL}/api/v1/nfts", timeout=2)
            if response.ok:
                data = response.json()
                nfts = data.get("nfts", [])
                for nft in nfts:
                    nft["image_url"] = normalize_media_url(nft.get("image_url") or nft.get("image"))
                return jsonify({"status": "success", "nfts": nfts}), 200
        except Exception as exc:
            logger.warning("[NFT] Failed to fetch from master: %s", exc)

    registry = load_nft_registry()
    nfts = registry.get("nfts", [])
    for nft in nfts:
        nft["image_url"] = normalize_media_url(nft.get("image_url") or nft.get("image"))
    return jsonify({"status": "success", "nfts": nfts}), 200


NFT_MINT_FEE = float(_strip_env_quotes(os.getenv("NFT_MINT_FEE", "1.0")))  # 1 THR mint fee


@app.route("/api/v1/nfts/mint", methods=["POST"])
def api_v1_nfts_mint():
    """Mint a new NFT with network fee, auth validation, and chain recording."""
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    category = request.form.get("category", "art")
    price = float(request.form.get("price", 0))
    royalties = int(request.form.get("royalties", 10))
    creator = request.form.get("creator", "").strip()
    auth_secret = request.form.get("auth_secret", "").strip()
    passphrase = request.form.get("passphrase", "").strip()

    if not name or not creator:
        return jsonify({"status": "error", "message": "Name and creator required"}), 400

    # --- Auth validation ---
    ok, _, error_key = validate_effective_auth(creator, auth_secret, passphrase)
    if not ok:
        error_msgs = {
            "no_effective_pledge": "No effective pledge access",
            "missing_auth_secret": "Auth secret required",
            "missing_pledge": "Wallet has not pledged",
            "send_not_enabled": "Send not enabled for this wallet",
            "passphrase_required": "Passphrase required",
            "invalid_auth": "Invalid auth",
        }
        return jsonify({"status": "error", "message": error_msgs.get(error_key, "Auth failed")}), 403

    # --- Check THR balance for mint fee ---
    mint_fee = NFT_MINT_FEE
    ledger = load_json(LEDGER_FILE, {})
    user_balance = float(ledger.get(creator, 0.0))
    if user_balance < mint_fee:
        return jsonify({
            "status": "error",
            "message": f"Insufficient THR. Mint fee: {mint_fee} THR, Balance: {user_balance:.6f} THR"
        }), 402

    # Handle image upload
    image_url = None
    from nft_mint_core import generate_nft_id as _gen_nft_id
    nft_id = _gen_nft_id()
    if "image" in request.files:
        file = request.files["image"]
        if file and file.filename:
            ext = file.filename.rsplit(".", 1)[-1].lower()
            if ext in ("png", "jpg", "jpeg", "gif", "webp"):
                filename = f"{nft_id}.{ext}"
                upload_dir = NFT_IMAGES_DIR
                os.makedirs(upload_dir, exist_ok=True)
                file.save(os.path.join(upload_dir, filename))
                image_url = f"/media/nft_images/{filename}"

    # --- Deduct mint fee from creator ---
    ledger[creator] = round(user_balance - mint_fee, 6)
    # Fee is burned (sent to network)
    network_wallet = os.getenv("NETWORK_FEE_WALLET", "THR_NETWORK_FEES_00001")
    network_balance = float(ledger.get(network_wallet, 0.0))
    ledger[network_wallet] = round(network_balance + mint_fee, 6)
    save_json(LEDGER_FILE, ledger)

    # Create NFT via canonical mint
    from nft_mint_core import canonical_mint_nft as _canonical_mint
    _mint_result = _canonical_mint(
        name=name, description=description, category=category,
        price=price, royalties=royalties, creator=creator,
        image_url=image_url, for_sale=True, mint_fee=mint_fee,
        nft_id=nft_id,
        load_nft_registry_fn=load_nft_registry,
        save_nft_registry_fn=save_nft_registry,
        load_chain_fn=lambda: load_json(CHAIN_FILE, []),
        save_chain_fn=lambda c: save_json(CHAIN_FILE, c),
        update_last_block_fn=update_last_block,
        network_wallet=network_wallet,
    )
    nft = _mint_result['nft']

    logger.info(f"NFT Mint: {creator} → {nft_id} '{name}' | Fee: {mint_fee} THR")

    nft["image_url"] = normalize_media_url(nft.get("image_url") or nft.get("image"))
    return jsonify({
        "status": "success",
        "nft": nft,
        "mint_fee": mint_fee,
        "new_balance": ledger.get(creator, 0.0),
    }), 201


@app.route("/api/nfts/buy", methods=["POST"])
@app.route("/api/v1/nfts/buy", methods=["POST"])
def api_v1_nfts_buy():
    """Buy an NFT with THR payment, chain recording, and royalties."""
    data = request.get_json() or {}
    nft_id = data.get("nft_id", "").strip()
    buyer = (data.get("buyer_thr") or data.get("buyer") or "").strip()
    credential_lookup_address = (data.get("credential_lookup_address") or buyer).strip()
    auth_secret = data.get("auth_secret", "").strip()
    passphrase = data.get("passphrase", "").strip()
    signed_tx = data.get("signed_tx") if isinstance(data.get("signed_tx"), dict) else None

    if not nft_id or not buyer:
        return jsonify({"status": "error", "message": "Missing required fields"}), 400

    if signed_tx:
        signed_tx = dict(signed_tx)
        if data.get("public_key") and not signed_tx.get("publicKey"):
            signed_tx["publicKey"] = data.get("public_key")
        if data.get("signature") and not signed_tx.get("signature"):
            signed_tx["signature"] = data.get("signature")
        try:
            import wallet_v1_production_final as wallet_v1_prod
            valid_sig, sig_error = wallet_v1_prod.verify_signed_transaction_core(signed_tx)
        except Exception as exc:
            valid_sig, sig_error = False, str(exc)
        if not valid_sig:
            return jsonify({"status": "error", "message": "Invalid signature", "error": sig_error}), 400

    # --- Auth validation ---
    ok, _, error_key = validate_effective_auth(credential_lookup_address, auth_secret, passphrase)
    if not ok:
        return jsonify({"status": "error", "message": "Invalid auth", "error": error_key}), 403

    registry = load_nft_registry()
    nft = next((n for n in registry["nfts"] if n["id"] == nft_id), None)

    if not nft:
        return jsonify({"status": "error", "message": "NFT not found"}), 404

    if not nft.get("for_sale"):
        return jsonify({"status": "error", "message": "NFT not for sale"}), 400

    if nft["owner"] == buyer:
        return jsonify({"status": "error", "message": "You already own this NFT"}), 400

    price = float(nft.get("price", 0))
    if price <= 0:
        return jsonify({"status": "error", "message": "NFT has no price set"}), 400

    # --- Check buyer balance ---
    ledger = load_json(LEDGER_FILE, {})
    buyer_balance = float(ledger.get(buyer, 0.0))
    if buyer_balance < price:
        return jsonify({
            "status": "error",
            "message": f"Insufficient THR. Price: {price} THR, Balance: {buyer_balance:.6f} THR"
        }), 402

    # --- Calculate royalties ---
    royalty_pct = min(50, max(0, int(nft.get("royalties", 10)))) / 100.0
    royalty_amount = round(price * royalty_pct, 6)
    seller_amount = round(price - royalty_amount, 6)
    old_owner = nft["owner"]
    creator_addr = nft.get("creator", old_owner)

    # --- Transfer THR ---
    ledger[buyer] = round(buyer_balance - price, 6)
    # Seller gets price minus royalties
    seller_balance = float(ledger.get(old_owner, 0.0))
    ledger[old_owner] = round(seller_balance + seller_amount, 6)
    # Creator gets royalties (if different from seller)
    if creator_addr != old_owner and royalty_amount > 0:
        creator_balance = float(ledger.get(creator_addr, 0.0))
        ledger[creator_addr] = round(creator_balance + royalty_amount, 6)
    elif royalty_amount > 0:
        # Creator is seller, they get the full amount
        ledger[old_owner] = round(float(ledger.get(old_owner, 0.0)) + royalty_amount, 6)
    save_json(LEDGER_FILE, ledger)

    # --- Transfer ownership ---
    nft["owner"] = buyer
    nft["for_sale"] = False
    save_nft_registry(registry)

    # --- Record on chain ---
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    chain = load_json(CHAIN_FILE, [])
    tx = {
        "type": "nft_buy",
        "category": "nft_buy",
        "from": buyer,
        "to": old_owner,
        "amount": price,
        "fee": 0.0,
        "symbol": "THR",
        "token_symbol": "THR",
        "asset_symbol": "THR",
        "nft_id": nft_id,
        "nft_name": nft.get("name", ""),
        "royalty_amount": royalty_amount,
        "royalty_to": creator_addr,
        "timestamp": timestamp,
        "status": "confirmed",
    }
    chain.append(tx)
    save_json(CHAIN_FILE, chain)
    update_last_block(tx, is_block=False)

    logger.info(f"NFT Buy: {buyer} → {old_owner} | {price} THR for '{nft.get('name')}' | Royalty: {royalty_amount} THR → {creator_addr}")

    return jsonify({
        "status": "success",
        "message": f"NFT purchased for {price} THR",
        "nft": nft,
        "price": price,
        "royalty": royalty_amount,
        "new_balance": ledger.get(buyer, 0.0),
    }), 200


@app.route("/api/nft/burn", methods=["POST"])
@app.route("/api/v1/nft/burn", methods=["POST"])
def api_nft_burn():
    """
    Burn an NFT (mark as burned and remove from marketplace).

    Request body:
    {
        "nft_id": "NFT...",
        "owner": "THR...",
        "auth_secret": "..."
    }

    Effect:
    - Mark burned=true
    - Remove from marketplace (for_sale=false)
    - Write event kind=nft_burn to history
    """
    data = request.get_json() or {}
    nft_id = data.get("nft_id", "").strip()
    owner = data.get("owner", "").strip()
    auth_secret = data.get("auth_secret", "").strip()

    if not nft_id or not owner:
        return jsonify({"ok": False, "error": "Missing nft_id or owner"}), 400

    # Validate owner address
    if not validate_thr_address(owner):
        return jsonify({"ok": False, "error": "Invalid owner address"}), 400

    # Authenticate owner (basic check with auth_secret)
    if not auth_secret:
        return jsonify({"ok": False, "error": "auth_secret required"}), 400

    # Load NFT registry
    registry = load_nft_registry()
    nft = next((n for n in registry["nfts"] if n["id"] == nft_id), None)

    if not nft:
        return jsonify({"ok": False, "error": "NFT not found"}), 404

    # Verify ownership
    if nft.get("owner") != owner:
        return jsonify({"ok": False, "error": "You do not own this NFT"}), 403

    # Check if already burned
    if nft.get("burned"):
        return jsonify({"ok": False, "error": "NFT already burned"}), 400

    # Mark NFT as burned and remove from marketplace
    nft["burned"] = True
    nft["for_sale"] = False
    nft["burned_at"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    nft["burned_by"] = owner

    # Save updated registry
    save_nft_registry(registry)

    # Write burn event to history (for tx feed)
    try:
        burn_event = {
            "tx_id": f"NFTBURN{int(time.time() * 1000)}",
            "type": "nft_burn",
            "kind": "nft_burn",
            "from": owner,
            "to": BURN_ADDRESS,
            "nft_id": nft_id,
            "nft_name": nft.get("name", ""),
            "timestamp": time.time(),
            "note": f"NFT burned: {nft.get('name', nft_id)}"
        }

        # Index the event if DB is available
        if USE_SQLITE_LEDGER:
            _index_block_event(
                event_type="nft_burn",
                event_id=burn_event["tx_id"],
                height=0,  # Not blockchain-verified
                timestamp=burn_event["timestamp"],
                from_address=owner,
                to_address=BURN_ADDRESS,
                amount=0,
                asset_symbol="NFT",
                metadata={"nft_id": nft_id, "nft_name": nft.get("name", "")}
            )
    except Exception as e:
        logger.warning(f"Failed to index NFT burn event: {e}")

    return jsonify({
        "ok": True,
        "message": f"NFT {nft.get('name', nft_id)} has been burned",
        "nft": {
            "id": nft["id"],
            "name": nft.get("name"),
            "burned": True,
            "burned_at": nft.get("burned_at"),
            "burned_by": owner
        }
    }), 200


# ─── Governance API ──────────────────────────────────────────────────────────

GOVERNANCE_FILE = os.path.join(DATA_DIR, "governance.json")

def load_governance():
    return load_json(GOVERNANCE_FILE, {"proposals": [], "votes": {}})

def save_governance(gov):
    save_json(GOVERNANCE_FILE, gov)


@app.route("/api/v1/governance/proposals", methods=["GET"])
def api_v1_governance_proposals():
    """Get all governance proposals"""
    gov = load_governance()
    return jsonify({"status": "success", "proposals": gov.get("proposals", [])}), 200


@app.route("/api/v1/governance/proposals", methods=["POST"])
def api_v1_governance_create_proposal():
    """Create a new governance proposal"""
    data = request.get_json() or {}
    title = data.get("title", "").strip()
    description = data.get("description", "").strip()
    category = data.get("category", "other")
    duration_days = int(data.get("duration_days", 7))
    creator = data.get("creator", "").strip()

    if not title or not description or not creator:
        return jsonify({"status": "error", "message": "Missing required fields"}), 400

    proposal = {
        "id": f"PROP{int(time.time() * 1000)}",
        "title": title,
        "description": description,
        "category": category,
        "status": "active",
        "votes_for": 0,
        "votes_against": 0,
        "creator": creator,
        "created_at": time.strftime("%Y-%m-%d", time.gmtime()),
        "ends_at": time.strftime("%Y-%m-%d", time.gmtime(time.time() + duration_days * 86400))
    }

    gov = load_governance()
    gov["proposals"].append(proposal)
    save_governance(gov)

    return jsonify({"status": "success", "proposal": proposal}), 201


@app.route("/api/v1/governance/vote", methods=["POST"])
def api_v1_governance_vote():
    """
    Vote on a proposal with THR burn and operator quorum enforcement.
    FIX G: Real governance voting (burn + quorum + on-chain)
    """
    data = request.get_json() or {}
    proposal_id = data.get("proposal_id", "").strip()
    voter = data.get("voter", "").strip()
    vote = data.get("vote", "").strip()  # "for", "against", "abstain"
    auth_secret = data.get("auth_secret", "").strip()
    passphrase = data.get("passphrase", "").strip()

    if not proposal_id or not voter or vote not in ("for", "against", "abstain"):
        return jsonify({"status": "error", "message": "Invalid vote data"}), 400

    # PRIORITY 2: Authenticate voter (log rejection reason)
    ok, _, error_key = validate_effective_auth(voter, auth_secret, passphrase)
    if not ok:
        if error_key == "no_effective_pledge":
            app.logger.warning(f"Vote rejected: auth_failed (no_effective_pledge) | proposal={proposal_id} voter={voter}")
            return jsonify({"status": "error", "message": "Voter has no effective pledge access", "reason": "auth_failed"}), 403
        if error_key == "missing_auth_secret":
            app.logger.warning(f"Vote rejected: auth_failed (missing_auth_secret) | proposal={proposal_id} voter={voter}")
            return jsonify({"status": "error", "message": "auth_secret required for voting", "reason": "auth_failed"}), 400
        if error_key == "missing_pledge":
            app.logger.warning(f"Vote rejected: auth_failed (not_pledged) | proposal={proposal_id} voter={voter}")
            return jsonify({"status": "error", "message": "Voter not pledged", "reason": "auth_failed"}), 404
        if error_key == "send_not_enabled":
            app.logger.warning(f"Vote rejected: auth_failed (send_not_enabled) | proposal={proposal_id} voter={voter}")
            return jsonify({"status": "error", "message": "Voter send not enabled", "reason": "auth_failed"}), 400
        if error_key == "passphrase_required":
            app.logger.warning(f"Vote rejected: auth_failed (passphrase_required) | proposal={proposal_id} voter={voter}")
            return jsonify({"status": "error", "message": "Passphrase required", "reason": "auth_failed"}), 400
        if error_key == "invalid_auth":
            app.logger.warning(f"Vote rejected: auth_failed (invalid_auth) | proposal={proposal_id} voter={voter}")
            return jsonify({"status": "error", "message": "Invalid auth", "reason": "auth_failed"}), 403

    # Load governance
    gov = load_governance()
    proposal = next((p for p in gov["proposals"] if p["id"] == proposal_id), None)

    if not proposal:
        return jsonify({"status": "error", "message": "Proposal not found"}), 404

    if proposal.get("status") not in ["OPEN", "QUORUM_PENDING", None, "active"]:
        return jsonify({"status": "error", "message": f"Proposal is {proposal.get('status', 'closed')}"}), 400

    # PRIORITY 2: Check if already voted (log rejection reason)
    vote_key = f"{proposal_id}:{voter}"
    if vote_key in gov.get("votes", {}):
        app.logger.warning(f"Vote rejected: already_voted | proposal={proposal_id} voter={voter}")
        return jsonify({"status": "error", "message": "Already voted on this proposal", "reason": "already_voted"}), 400

    # FIX G3: THR BURN PER VOTE
    # Determine if voter is operator
    OPERATORS = os.getenv("GOVERNANCE_OPERATORS", "").split(",")
    if not OPERATORS or OPERATORS == [""]:
        # Hardcoded fallback for dev
        OPERATORS = ["THR_OPERATOR_1", "THR_OPERATOR_2", "THR_OPERATOR_3"]

    is_operator = voter in OPERATORS
    burn_amount = 0.05 if is_operator else 0.01  # Higher burn for operators

    # PRIORITY 2: Check voter has enough balance (log rejection reason)
    ledger = load_json(LEDGER_FILE, {})
    voter_balance = float(ledger.get(voter, 0.0))
    if voter_balance < burn_amount:
        app.logger.warning(f"Vote rejected: insufficient_balance | proposal={proposal_id} voter={voter} balance={voter_balance} need={burn_amount}")
        return jsonify({"status": "error", "message": f"Insufficient balance. Need {burn_amount} THR to vote", "reason": "insufficient_balance"}), 400

    # Burn THR
    ledger[voter] = round(voter_balance - burn_amount, 6)
    save_json(LEDGER_FILE, ledger)

    # Write GOV_VOTE transaction on-chain
    chain = load_json(CHAIN_FILE, [])
    vote_tx = {
        "tx_id": f"GOV_VOTE_{proposal_id}_{int(time.time())}_{secrets.token_hex(4)}",
        "type": "GOV_VOTE",
        "proposal_id": proposal_id,
        "voter": voter,
        "vote": vote,
        "is_operator": is_operator,
        "burn_amount": burn_amount,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "block": len(chain) + 1
    }
    chain.append(vote_tx)
    save_json(CHAIN_FILE, chain)

    # Record vote in governance
    if "votes" not in gov:
        gov["votes"] = {}
    gov["votes"][vote_key] = {
        "vote": vote,
        "voter": voter,
        "is_operator": is_operator,
        "burn_amount": burn_amount,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "tx_id": vote_tx["tx_id"]
    }

    # Update proposal counts
    if vote == "for":
        proposal["votes_for"] = proposal.get("votes_for", 0) + 1
    elif vote == "against":
        proposal["votes_against"] = proposal.get("votes_against", 0) + 1
    else:  # abstain
        proposal["votes_abstain"] = proposal.get("votes_abstain", 0) + 1

    # Track operator votes
    if "operator_votes" not in proposal:
        proposal["operator_votes"] = []
    if is_operator and vote != "abstain":
        proposal["operator_votes"].append({"voter": voter, "vote": vote, "timestamp": vote_tx["timestamp"]})

    # FIX G2: Check operator quorum
    MIN_OPERATOR_VOTES = int(_strip_env_quotes(os.getenv("MIN_OPERATOR_VOTES", "3")))
    operator_count = len(proposal.get("operator_votes", []))

    # Update proposal status
    if proposal.get("status") in [None, "active"]:
        proposal["status"] = "OPEN"

    if operator_count >= MIN_OPERATOR_VOTES:
        proposal["status"] = "QUORUM_REACHED"
        app.logger.info(f"QUORUM REACHED: Proposal {proposal_id} has {operator_count} operator votes")
    elif operator_count > 0:
        proposal["status"] = "QUORUM_PENDING"

    # Record total THR burned for this proposal
    proposal["total_burned"] = proposal.get("total_burned", 0.0) + burn_amount

    save_governance(gov)

    return jsonify({
        "status": "success",
        "message": "Vote recorded",
        "burned_thr": burn_amount,
        "tx_id": vote_tx["tx_id"],
        "proposal_status": proposal["status"],
        "operator_votes": operator_count,
        "quorum_required": MIN_OPERATOR_VOTES
    }), 200


@app.route("/api/v1/governance/finalize", methods=["POST"])
def api_v1_governance_finalize():
    """
    Finalize a proposal after quorum reached and voting window closed.
    FIX G4: On-chain finalization with GOV_FINALIZE transaction.
    """
    data = request.get_json() or {}
    proposal_id = data.get("proposal_id", "").strip()
    operator = data.get("operator", "").strip()
    auth_secret = data.get("auth_secret", "").strip()
    passphrase = data.get("passphrase", "").strip()

    if not proposal_id or not operator:
        return jsonify({"status": "error", "message": "proposal_id and operator required"}), 400

    # Authenticate operator
    ok, _, error_key = validate_effective_auth(operator, auth_secret, passphrase)
    if not ok:
        if error_key == "no_effective_pledge":
            return jsonify({"status": "error", "message": "Operator has no effective pledge access"}), 403
        if error_key == "missing_auth_secret":
            return jsonify({"status": "error", "message": "Missing auth_secret"}), 400
        if error_key == "missing_pledge":
            return jsonify({"status": "error", "message": "Operator not pledged"}), 404
        if error_key == "send_not_enabled":
            return jsonify({"status": "error", "message": "Operator send not enabled"}), 400
        if error_key == "passphrase_required":
            return jsonify({"status": "error", "message": "Passphrase required"}), 400
        if error_key == "invalid_auth":
            return jsonify({"status": "error", "message": "Invalid auth"}), 403

    # Verify operator status
    OPERATORS = os.getenv("GOVERNANCE_OPERATORS", "").split(",")
    if not OPERATORS or OPERATORS == [""]:
        OPERATORS = ["THR_OPERATOR_1", "THR_OPERATOR_2", "THR_OPERATOR_3"]
    if operator not in OPERATORS:
        return jsonify({"status": "error", "message": "Not an operator"}), 403

    # Load governance
    gov = load_governance()
    proposal = next((p for p in gov["proposals"] if p["id"] == proposal_id), None)

    if not proposal:
        return jsonify({"status": "error", "message": "Proposal not found"}), 404

    # Check if quorum reached
    MIN_OPERATOR_VOTES = int(_strip_env_quotes(os.getenv("MIN_OPERATOR_VOTES", "3")))
    operator_count = len(proposal.get("operator_votes", []))

    if operator_count < MIN_OPERATOR_VOTES:
        return jsonify({
            "status": "error",
            "message": f"Quorum not reached. Need {MIN_OPERATOR_VOTES} operators, have {operator_count}"
        }), 400

    if proposal.get("status") == "FINALIZED":
        return jsonify({"status": "error", "message": "Already finalized"}), 400

    # Determine result
    votes_for = proposal.get("votes_for", 0)
    votes_against = proposal.get("votes_against", 0)
    result = "ACCEPTED" if votes_for > votes_against else "REJECTED"

    # FIX G4: Write GOV_FINALIZE transaction on-chain
    chain = load_json(CHAIN_FILE, [])
    finalize_tx = {
        "tx_id": f"GOV_FINALIZE_{proposal_id}_{int(time.time())}",
        "type": "GOV_FINALIZE",
        "proposal_id": proposal_id,
        "result": result,
        "votes_for": votes_for,
        "votes_against": votes_against,
        "votes_abstain": proposal.get("votes_abstain", 0),
        "operator_votes": operator_count,
        "total_burned": proposal.get("total_burned", 0.0),
        "finalized_by": operator,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "block": len(chain) + 1
    }
    chain.append(finalize_tx)
    save_json(CHAIN_FILE, chain)

    # Update proposal
    proposal["status"] = "FINALIZED"
    proposal["result"] = result
    proposal["finalized_at"] = finalize_tx["timestamp"]
    proposal["finalized_by"] = operator
    proposal["finalize_tx_id"] = finalize_tx["tx_id"]

    save_governance(gov)

    app.logger.info(f"FINALIZED: Proposal {proposal_id} result={result}, votes={votes_for}:{votes_against}")

    return jsonify({
        "status": "success",
        "result": result,
        "proposal_status": "FINALIZED",
        "tx_id": finalize_tx["tx_id"],
        "votes_for": votes_for,
        "votes_against": votes_against,
        "total_burned": proposal.get("total_burned", 0.0)
    }), 200


# ─── PYTHEIA Advice Schema & Ingestion ──────────────────────────────────────

@app.route("/schemas/pytheia-advice.schema.json")
def serve_pytheia_schema():
    """Serve PYTHEIA Advice JSON Schema"""
    schema_path = os.path.join(os.path.dirname(__file__), "schemas", "pytheia-advice.schema.json")
    if not os.path.exists(schema_path):
        return jsonify({"status": "error", "message": "Schema file not found"}), 404
    return send_file(schema_path, mimetype="application/schema+json")


@app.route("/api/governance/pytheia/advice", methods=["POST"])
def api_pytheia_advice():
    """
    Ingest PYTHEIA AI Node audit advice.
    Validates against pytheia-advice.schema.json and stores as special governance post.
    Returns: {"status": "success", "post_id": "...", "url": "..."}
    """
    data = request.get_json() or {}

    # Basic validation - check required fields per schema
    required = ["schema_version", "timestamp", "auditor", "repo", "commit",
                "title", "severity", "priorities", "options", "patch_plan"]
    missing = [f for f in required if f not in data]
    if missing:
        return jsonify({
            "status": "error",
            "message": f"Missing required fields: {', '.join(missing)}"
        }), 400

    # Validate schema_version
    if data.get("schema_version") != "PYTHEIA Advice v1.0.0":
        return jsonify({
            "status": "error",
            "message": "Invalid schema_version. Expected 'PYTHEIA Advice v1.0.0'"
        }), 400

    # Validate severity
    valid_severities = ["BLOCKER", "MAJOR", "MINOR", "INFO"]
    if data.get("severity") not in valid_severities:
        return jsonify({
            "status": "error",
            "message": f"Invalid severity. Must be one of: {', '.join(valid_severities)}"
        }), 400

    # Validate priorities array
    priorities = data.get("priorities", [])
    if not isinstance(priorities, list) or len(priorities) < 1 or len(priorities) > 20:
        return jsonify({
            "status": "error",
            "message": "priorities must be an array with 1-20 items"
        }), 400

    # Validate options array
    options = data.get("options", [])
    if not isinstance(options, list) or len(options) < 1 or len(options) > 5:
        return jsonify({
            "status": "error",
            "message": "options must be an array with 1-5 items"
        }), 400

    # Create governance post
    post_id = f"PYTHEIA{int(time.time() * 1000)}"

    # Build governance proposal from PYTHEIA advice
    proposal = {
        "id": post_id,
        "type": "PYTHEIA_ADVICE",  # Special type for rendering
        "title": data.get("title"),
        "description": f"Audit by {data.get('auditor')} - Severity: {data.get('severity')}",
        "category": "protocol",  # PYTHEIA advice is always protocol-related
        "status": "active" if data.get("requires_approval", True) else "info",
        "votes_for": 0,
        "votes_against": 0,
        "creator": data.get("auditor", "PYTHEIA AI Node"),
        "created_at": time.strftime("%Y-%m-%d", time.gmtime()),
        "ends_at": time.strftime("%Y-%m-%d", time.gmtime(time.time() + 7 * 86400)),  # 7 days
        # Store full PYTHEIA data
        "pytheia_data": data
    }

    # Save to governance
    gov = load_governance()
    gov["proposals"].append(proposal)
    save_governance(gov)

    # Generate URL
    governance_url = data.get("governance_url") or "https://thrchain.up.railway.app/governance"

    return jsonify({
        "status": "success",
        "post_id": post_id,
        "url": governance_url,
        "message": "PYTHEIA advice posted to governance successfully"
    }), 201


# ─── Phase 4: IoT, AI Pool & Governance APIs ────────────────────────────────────

@app.route("/api/iot/telemetry", methods=["POST"])
def api_iot_telemetry():
    """
    Submit IoT telemetry data for GPS mining rewards.

    Users earn THR for contributing route data that trains the autopilot.
    Reward formula: 0.001 THR per 10 GPS samples (route points).

    Expected JSON:
    {
      "address": "THR...",
      "device_id": "optional_device_identifier",
      "route_hash": "hash_of_gps_path",
      "samples": <int>,        # Number of GPS data points
      "music_session": "...",  # Optional: linked music session for trip
      "auth_secret": "..."     # Optional: for authentication
    }
    """
    data = request.get_json() or {}
    address = (data.get("address") or "").strip()
    device_id = (data.get("device_id") or "").strip()
    route_hash = (data.get("route_hash") or "").strip()
    samples = int(data.get("samples", 0))
    music_session = (data.get("music_session") or "").strip()

    if not address or not route_hash or samples <= 0:
        return jsonify({"ok": False, "error": "Missing required fields: address, route_hash, samples"}), 400

    # Verify address exists in ledger or pledges
    ledger = load_json(LEDGER_FILE, {})
    pledges = load_json(PLEDGE_CHAIN, [])

    address_exists = address in ledger or any(p.get("thr_address") == address for p in pledges)
    if not address_exists:
        return jsonify({"ok": False, "error": "Address not found in system"}), 404

    # Calculate GPS mining reward: 0.001 THR per 10 samples (min 10 samples)
    # This incentivizes users to contribute route data for autopilot training
    GPS_REWARD_PER_10_SAMPLES = 0.001
    reward_thr = round((samples // 10) * GPS_REWARD_PER_10_SAMPLES, 6) if samples >= 10 else 0.0

    # Create IoT telemetry transaction
    chain = load_json(CHAIN_FILE, [])
    ts = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    tx_id = f"IOT-TELEM-{int(time.time())}-{secrets.token_hex(4)}"

    tx = {
        "type": "iot_telemetry",
        "address": address,
        "device_id": device_id,
        "route_hash": route_hash,
        "samples": samples,
        "music_session": music_session if music_session else None,
        "timestamp": ts,
        "tx_id": tx_id,
        "status": "confirmed"
    }
    chain.append(tx)

    # If reward earned, credit THR and log mining transaction
    if reward_thr > 0:
        # Credit THR to user (from AI pool)
        ai_balance = float(ledger.get(AI_WALLET_ADDRESS, 0.0))
        if ai_balance >= reward_thr:
            ledger[AI_WALLET_ADDRESS] = round(ai_balance - reward_thr, 6)
            ledger[address] = round(float(ledger.get(address, 0.0)) + reward_thr, 6)

            # Log GPS mining reward transaction
            reward_tx = {
                "type": "gps_mining",
                "from": AI_WALLET_ADDRESS,
                "to": address,
                "amount": reward_thr,
                "samples": samples,
                "route_hash": route_hash,
                "music_session": music_session if music_session else None,
                "timestamp": ts,
                "tx_id": f"GPS-MINE-{int(time.time())}-{secrets.token_hex(4)}",
                "note": f"GPS route contribution: {samples} samples → autopilot training"
            }
            chain.append(reward_tx)
            tx["reward_thr"] = reward_thr
            tx["reward_tx_id"] = reward_tx["tx_id"]

    save_json(CHAIN_FILE, chain)
    save_json(LEDGER_FILE, ledger)

    logger.info(f"📍 GPS Mining: {address} - {samples} samples → {reward_thr} THR (route: {route_hash[:16]}...)")

    return jsonify({
        "ok": True,
        "tx_id": tx_id,
        "samples": samples,
        "reward_thr": reward_thr,
        "message": f"Telemetry recorded: {samples} samples" + (f", earned {reward_thr} THR" if reward_thr > 0 else "")
    }), 201


@app.route("/api/ai_pool/status", methods=["GET"])
def api_ai_pool_status():
    """
    Get current AI pool status.
    Returns:
    {
      "ai_pool_balance": <float>,
      "total_music_tips": <float>,
      "total_ai_distributed": <float>,
      "last_distribution_time": "<iso8601>",
      "total_music_tips_count": <int>,
      "total_ai_rewards_count": <int>
    }
    """
    pool = get_ai_pool_state()
    return jsonify({
        "ok": True,
        "pool": pool
    }), 200


# ─── VERIFYID INTEGRATION ENDPOINTS ───────────────────────────────────────────
# These endpoints allow the external VerifyID service (thronos-verifyid.up.railway.app)
# to interact with the Thronos blockchain for:
# - Hash submission and verification (document integrity)
# - Wallet authentication
# - Rewards distribution based on verification activity

VERIFYID_ALLOWED_ORIGINS = [
    "https://thronos-verifyid.vercel.app",
    "https://thronos-verifyid.up.railway.app",
    "http://localhost:3000",
    "http://localhost:8000",
]


def _verify_verifyid_origin():
    """Check if request comes from allowed VerifyID origins or has valid admin secret."""
    origin = request.headers.get("Origin", "")
    admin_secret = request.headers.get("X-Admin-Secret", "") or request.args.get("admin_secret", "")

    if admin_secret and admin_secret == ADMIN_SECRET:
        return True
    if origin in VERIFYID_ALLOWED_ORIGINS:
        return True
    # Also allow if referer matches
    referer = request.headers.get("Referer", "")
    for allowed in VERIFYID_ALLOWED_ORIGINS:
        if referer.startswith(allowed):
            return True
    return False


@app.route("/api/chain/hash/submit", methods=["POST"])
def api_chain_hash_submit():
    """
    Submit a document hash to the blockchain for immutable verification.
    Used by VerifyID to anchor document hashes on-chain.

    Request:
    {
        "hash": "sha256_hash_of_document",
        "hash_type": "document|identity|signature|kyc",
        "wallet": "THR...",  # Owner wallet
        "metadata": {
            "document_type": "passport|id|license|...",
            "verification_id": "uuid",
            ...
        }
    }

    Response:
    {
        "ok": true,
        "tx_id": "VERIFY-...",
        "block_height": 12345,
        "timestamp": "2024-..."
    }
    """
    if READ_ONLY:
        return jsonify({"ok": False, "error": "Node is read-only. Use master node."}), 403

    data = request.get_json() or {}
    doc_hash = data.get("hash", "").strip()
    hash_type = data.get("hash_type", "document").strip()
    wallet = data.get("wallet", "").strip()
    metadata = data.get("metadata", {})

    if not doc_hash:
        return jsonify({"ok": False, "error": "hash required"}), 400
    if len(doc_hash) != 64:  # SHA256 = 64 hex chars
        return jsonify({"ok": False, "error": "Invalid hash format. Expected SHA256 (64 hex characters)"}), 400

    # Generate transaction
    ts = datetime.utcnow().isoformat() + "Z"
    tx_id = f"VERIFY-{hash_type.upper()}-{int(time.time())}-{secrets.token_hex(4)}"

    chain = load_json(CHAIN_FILE, [])

    # Check if hash already exists
    for tx in chain:
        if tx.get("type") == "hash_verification" and tx.get("hash") == doc_hash:
            return jsonify({
                "ok": True,
                "exists": True,
                "tx_id": tx.get("tx_id"),
                "timestamp": tx.get("timestamp"),
                "message": "Hash already recorded on chain"
            }), 200

    # Create verification transaction
    verification_tx = {
        "type": "hash_verification",
        "hash": doc_hash,
        "hash_type": hash_type,
        "wallet": wallet or "anonymous",
        "metadata": metadata,
        "timestamp": ts,
        "tx_id": tx_id,
        "block_height": len(chain) + 1,
        "source": "verifyid"
    }

    chain.append(verification_tx)
    save_json(CHAIN_FILE, chain)

    logger.info(f"🔐 Hash verified: {hash_type} - {doc_hash[:16]}... by {wallet or 'anonymous'}")

    return jsonify({
        "ok": True,
        "tx_id": tx_id,
        "hash": doc_hash,
        "block_height": verification_tx["block_height"],
        "timestamp": ts,
        "message": "Hash recorded on Thronos blockchain"
    }), 201


@app.route("/api/chain/hash/verify", methods=["GET", "POST"])
def api_chain_hash_verify():
    """
    Verify if a hash exists on the blockchain.

    GET /api/chain/hash/verify?hash=abc123...
    POST /api/chain/hash/verify {"hash": "abc123..."}

    Response:
    {
        "ok": true,
        "verified": true/false,
        "tx_id": "VERIFY-...",
        "timestamp": "2024-...",
        "hash_type": "document",
        "wallet": "THR..."
    }
    """
    if request.method == "POST":
        data = request.get_json() or {}
        doc_hash = data.get("hash", "").strip()
    else:
        doc_hash = request.args.get("hash", "").strip()

    if not doc_hash:
        return jsonify({"ok": False, "error": "hash required"}), 400

    chain = load_json(CHAIN_FILE, [])

    # Search for hash
    for tx in reversed(chain):  # Most recent first
        if tx.get("type") == "hash_verification" and tx.get("hash") == doc_hash:
            return jsonify({
                "ok": True,
                "verified": True,
                "hash": doc_hash,
                "tx_id": tx.get("tx_id"),
                "timestamp": tx.get("timestamp"),
                "hash_type": tx.get("hash_type"),
                "wallet": tx.get("wallet"),
                "block_height": tx.get("block_height"),
                "metadata": tx.get("metadata", {})
            }), 200

    return jsonify({
        "ok": True,
        "verified": False,
        "hash": doc_hash,
        "message": "Hash not found on blockchain"
    }), 200


@app.route("/api/chain/wallet/authenticate", methods=["POST"])
def api_chain_wallet_authenticate():
    """
    Authenticate a wallet for VerifyID login.
    Verifies wallet exists and returns balance + verification stats.

    Request:
    {
        "wallet": "THR...",
        "signature": "optional_signature_for_proof",
        "message": "optional_message_that_was_signed"
    }

    Response:
    {
        "ok": true,
        "authenticated": true,
        "wallet": "THR...",
        "balance": 123.45,
        "verification_count": 10,
        "rewards_earned": 5.5,
        "last_activity": "2024-..."
    }
    """
    data = request.get_json() or {}
    wallet = data.get("wallet", "").strip()

    if not wallet:
        return jsonify({"ok": False, "error": "wallet required"}), 400
    if not wallet.startswith("THR"):
        return jsonify({"ok": False, "error": "Invalid wallet format. Must start with THR"}), 400

    ledger = load_json(LEDGER_FILE, {})
    chain = load_json(CHAIN_FILE, [])

    # Get wallet balance
    balance = float(ledger.get(wallet, 0.0))

    # Count verification activity
    verification_count = 0
    rewards_earned = 0.0
    last_activity = None

    for tx in chain:
        if tx.get("wallet") == wallet:
            if tx.get("type") == "hash_verification":
                verification_count += 1
                last_activity = tx.get("timestamp")
            elif tx.get("type") == "verifyid_reward" and tx.get("to") == wallet:
                rewards_earned += float(tx.get("amount", 0))

    # Wallet exists if it has balance OR has activity
    wallet_exists = balance > 0 or verification_count > 0

    return jsonify({
        "ok": True,
        "authenticated": wallet_exists,
        "wallet": wallet,
        "balance": round(balance, 6),
        "verification_count": verification_count,
        "rewards_earned": round(rewards_earned, 6),
        "last_activity": last_activity,
        "message": "Wallet authenticated" if wallet_exists else "New wallet - no prior activity"
    }), 200


@app.route("/api/chain/verifyid/reward", methods=["POST"])
def api_chain_verifyid_reward():
    """
    Distribute rewards for VerifyID verification activity.
    Called by VerifyID backend when user completes verifications.

    Request:
    {
        "wallet": "THR...",
        "amount": 0.5,
        "reason": "kyc_completion|document_verification|referral|...",
        "verification_id": "uuid",
        "admin_secret": "..." (required)
    }
    """
    if READ_ONLY:
        return jsonify({"ok": False, "error": "Node is read-only"}), 403

    data = request.get_json() or {}
    wallet = data.get("wallet", "").strip()
    amount = float(data.get("amount", 0))
    reason = data.get("reason", "verification").strip()
    verification_id = data.get("verification_id", "")
    admin_secret = data.get("admin_secret", "") or request.headers.get("X-Admin-Secret", "")

    # Require admin secret for reward distribution
    if admin_secret != ADMIN_SECRET:
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    if not wallet:
        return jsonify({"ok": False, "error": "wallet required"}), 400
    if amount <= 0:
        return jsonify({"ok": False, "error": "amount must be positive"}), 400
    if amount > 100:  # Sanity check
        return jsonify({"ok": False, "error": "amount exceeds maximum (100 THR)"}), 400

    ledger = load_json(LEDGER_FILE, {})
    chain = load_json(CHAIN_FILE, [])

    # Check AI pool balance
    ai_balance = float(ledger.get(AI_WALLET_ADDRESS, 0.0))
    if ai_balance < amount:
        return jsonify({
            "ok": False,
            "error": "Insufficient AI pool balance",
            "pool_balance": ai_balance,
            "requested": amount
        }), 400

    # Transfer from AI pool to user
    ledger[AI_WALLET_ADDRESS] = round(ai_balance - amount, 6)
    ledger[wallet] = round(float(ledger.get(wallet, 0.0)) + amount, 6)

    # Create reward transaction
    ts = datetime.utcnow().isoformat() + "Z"
    tx_id = f"VERIFYID-RWD-{int(time.time())}-{secrets.token_hex(4)}"

    reward_tx = {
        "type": "verifyid_reward",
        "from": AI_WALLET_ADDRESS,
        "to": wallet,
        "amount": amount,
        "reason": reason,
        "verification_id": verification_id,
        "timestamp": ts,
        "tx_id": tx_id
    }

    chain.append(reward_tx)
    save_json(CHAIN_FILE, chain)
    save_json(LEDGER_FILE, ledger)

    logger.info(f"🎁 VerifyID Reward: {amount} THR → {wallet} ({reason})")

    return jsonify({
        "ok": True,
        "tx_id": tx_id,
        "wallet": wallet,
        "amount": amount,
        "reason": reason,
        "new_balance": ledger[wallet],
        "timestamp": ts
    }), 201


@app.route("/api/chain/verifyid/stats", methods=["GET"])
def api_chain_verifyid_stats():
    """
    Get VerifyID integration statistics.
    """
    chain = load_json(CHAIN_FILE, [])

    hash_count = 0
    hash_by_type = {}
    total_rewards = 0.0
    reward_count = 0
    unique_wallets = set()

    for tx in chain:
        if tx.get("type") == "hash_verification":
            hash_count += 1
            ht = tx.get("hash_type", "unknown")
            hash_by_type[ht] = hash_by_type.get(ht, 0) + 1
            if tx.get("wallet"):
                unique_wallets.add(tx["wallet"])
        elif tx.get("type") == "verifyid_reward":
            total_rewards += float(tx.get("amount", 0))
            reward_count += 1
            if tx.get("to"):
                unique_wallets.add(tx["to"])

    return jsonify({
        "ok": True,
        "stats": {
            "total_hashes_verified": hash_count,
            "hashes_by_type": hash_by_type,
            "total_rewards_distributed": round(total_rewards, 6),
            "reward_transactions": reward_count,
            "unique_wallets": len(unique_wallets)
        }
    }), 200


# ... ΤΕΛΟΣ όλων των routes / helpers ...

print("✓ AI Session fixes loaded - supports guest mode and file uploads")
print("✓ Token Explorer, NFT Marketplace and Governance pages loaded")
print("✓ Decent Music Platform loaded - artist registration, uploads, and royalties")

# ─── CareerForge + AI-Core external API ──────────────────────────────────────
# Called by careerForgeThronos-AI (Authorization: Bearer <APP_AI_KEY>)
# and thronos-verifyid (X-API-Key: <APP_AI_KEY>).
# LLM keys never leave this node.

_APP_AI_KEY: str = os.getenv("APP_AI_KEY", "").strip()


def _check_aicore_key() -> bool:
    if not _APP_AI_KEY:
        return True
    auth = request.headers.get("Authorization", "")
    bearer = auth[len("Bearer "):].strip() if auth.lower().startswith("bearer ") else ""
    provided = request.headers.get("X-Internal-Key") or request.headers.get("X-API-Key") or bearer or ""
    return provided == _APP_AI_KEY


def _ai_call(messages: list, system: str = "", max_tokens: int = 1024, temperature: float = 0.3) -> str:
    mode = (os.getenv("THRONOS_AI_MODE") or "anthropic").lower()
    # Inject system prompt as a leading system-role message so call_claude() picks it up
    non_system = [m for m in messages if m.get("role") != "system"]
    all_msgs = ([{"role": "system", "content": system}] if system else []) + non_system
    if mode == "openai":
        res = call_openai_chat(os.getenv("AI_CORE_MODEL", "gpt-4o-mini"), all_msgs,
                               max_tokens=max_tokens, temperature=temperature)
    else:
        res = call_claude(os.getenv("AI_CORE_MODEL", "claude-sonnet-4-6"), all_msgs,
                          max_tokens=max_tokens, temperature=temperature)
    return (res or {}).get("content", "")


@app.route("/v1/chat/completions", methods=["POST"])
def aicore_openai_compat():
    """OpenAI-compatible chat completions proxy (verifyid aihub / OpenAI SDK)."""
    if not _check_aicore_key():
        return jsonify({"error": {"message": "Unauthorized", "type": "invalid_api_key"}}), 401
    body = request.get_json(silent=True) or {}
    if body.get("stream"):
        return jsonify({"error": {"message": "Streaming not supported"}}), 400
    msgs = body.get("messages", [])
    system = next((m.get("content", "") for m in msgs if m.get("role") == "system"), "")
    user_msgs = [m for m in msgs if m.get("role") != "system"]
    try:
        content = _ai_call(user_msgs, system=system,
                           max_tokens=int(body.get("max_tokens", 1024)),
                           temperature=float(body.get("temperature", 0.7)))
    except Exception as exc:
        return jsonify({"error": {"message": str(exc)}}), 500
    import time as _t
    ts = int(_t.time())
    return jsonify({"id": f"chatcmpl-thr-{ts}", "object": "chat.completion", "created": ts,
                    "model": os.getenv("AI_CORE_MODEL", "thronos-ai"),
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}})


@app.route("/v1/fraud/document", methods=["POST"])
def aicore_fraud_document():
    """KYC document fraud analysis — thronos-verifyid."""
    if not _check_aicore_key():
        return jsonify({"error": "unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    try:
        import json as _j
        raw = _ai_call([{"role": "user", "content": (
            f"Analyze document metadata for fraud.\n{_j.dumps(body)[:2000]}\n\n"
            'Return JSON only: {"fraud_score":0-100,"risk_level":"low|medium|high|critical","explanation":"","flags":[]}'
        )}], system="You are a document fraud detection AI. Return only valid JSON.",
            max_tokens=400, temperature=0.1)
        return jsonify(_j.loads(raw))
    except Exception as exc:
        return jsonify({"fraud_score": 50, "risk_level": "medium",
                        "explanation": f"AI unavailable: {exc}", "flags": []}), 200


@app.route("/v1/assistant/ask", methods=["POST"])
def aicore_assistant_ask():
    """AI assistant for KYC agents — thronos-verifyid."""
    if not _check_aicore_key():
        return jsonify({"error": "unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    role = body.get("role", "agent")
    context = body.get("context", "")
    prompt = body.get("prompt", body.get("message", ""))
    user_content = f"Context: {context}\n\nQuestion: {prompt}" if context else prompt
    system = (
        f"You are VerifyID Assistant, a specialized KYC and identity verification AI for {role}s. "
        "You assist with: document verification, fraud detection, KYC/AML compliance, "
        "identity checks, risk assessment, and regulatory requirements. "
        "Provide concise, professional, actionable answers. "
        "Do not identify yourself as Claude, GPT, or any third-party AI."
    )
    try:
        answer = _ai_call(
            [{"role": "user", "content": user_content}],
            system=system, max_tokens=700, temperature=0.3)
        return jsonify({"answer": answer, "confidence": 0.9, "sources": []})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/v1/ats/score", methods=["POST"])
def aicore_ats_score():
    """ATS keyword scoring — careerForge."""
    if not _check_aicore_key():
        return jsonify({"error": "unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    cv = body.get("cv_text", "")
    kws = ((body.get("job") or {}).get("keywords") or {}).get("hard", [])
    try:
        import json as _j
        raw = _ai_call([{"role": "user", "content": (
            f"Score CV against job.\nCV:\n{cv[:3000]}\nKeywords: {', '.join(kws[:30])}\n\n"
            'Return JSON only: {"ats_score":0-100,"keyword_coverage_pct":0.0-1.0,'
            '"missing_keywords":[],"format_flags":[],'
            '"evidence_map":[{"requirement":"","covered":true,"where":""}],"recommendations":[]}'
        )}], system="You are an ATS scoring engine. Return only valid JSON.", max_tokens=800, temperature=0.1)
        return jsonify(_j.loads(raw))
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/v1/job/parse", methods=["POST"])
def aicore_job_parse():
    """Parse job description — careerForge."""
    if not _check_aicore_key():
        return jsonify({"error": "unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    try:
        import json as _j
        raw = _ai_call([{"role": "user", "content": (
            f"Parse job description.\n\n{body.get('raw_text','')[:4000]}\n\n"
            'Return JSON only: {"company":"","title":"","location":"","employment_type":"",'
            '"seniority":"","responsibilities":[],"requirements_must":[],'
            '"requirements_nice":[],"keywords":{"hard":[],"soft":[]}}'
        )}], system="You are a job description parser. Return only valid JSON.", max_tokens=800, temperature=0.1)
        return jsonify(_j.loads(raw))
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/v1/kit/generate", methods=["POST"])
def aicore_kit_generate():
    """Full career kit (CV, cover, outreach, interview) — careerForge."""
    if not _check_aicore_key():
        return jsonify({"error": "unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    profile = body.get("profile", {})
    job_parsed = (body.get("job") or {}).get("parsed") or {}
    name = (profile.get("identity") or {}).get("full_name", "Candidate")
    kws = ((job_parsed.get("keywords") or {}).get("hard") or [])
    try:
        import json as _j
        raw = _ai_call([{"role": "user", "content": (
            f"Career kit for {name} → {job_parsed.get('title','role')} at {job_parsed.get('company','company')}.\n"
            f"Keywords: {', '.join(kws[:20])}\nProfile: {str(profile)[:1500]}\n\n"
            'Return JSON only: {"cv":{"summary":"","bullets":[],"ats_notes":[]},'
            '"cover_letter":"","outreach_pack":{"day_0":"","day_5":""},'
            '"interview_pack":{"technical_topics":[],"behavioral_questions":[],'
            '"star_stories":[],"questions_to_ask":[]}}'
        )}], system="You are a professional career coach. Return only valid JSON.", max_tokens=2000, temperature=0.4)
        return jsonify(_j.loads(raw))
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/v1/interview/prepare", methods=["POST"])
def aicore_interview_prepare():
    """Interview prep guide — careerForge."""
    if not _check_aicore_key():
        return jsonify({"error": "unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    ctx = body.get("company_context", {})
    try:
        import json as _j
        raw = _ai_call([{"role": "user", "content": (
            f"Interview guide for {ctx.get('company','company')} in {ctx.get('domain','tech')}.\n"
            f"Profile: {str(body.get('profile',{}))[:1000]}\n\n"
            'Return JSON only: {"technical_topics":[],"behavioral_questions":[],'
            '"star_stories":[{"title":"","situation":"","task":"","action":"","result":""}],'
            '"questions_to_ask":[]}'
        )}], system="You are an expert interview coach. Return only valid JSON.", max_tokens=1200, temperature=0.4)
        return jsonify(_j.loads(raw))
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/v1/outreach/generate", methods=["POST"])
def aicore_outreach_generate():
    """Outreach message sequence — careerForge."""
    if not _check_aicore_key():
        return jsonify({"error": "unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    profile = body.get("profile", {})
    job_parsed = (body.get("job") or {}).get("parsed") or {}
    name = (profile.get("identity") or {}).get("full_name", "Candidate")
    try:
        import json as _j
        raw = _ai_call([{"role": "user", "content": (
            f"{body.get('tone','professional')} {body.get('channel','email')} outreach for "
            f"{name} → {job_parsed.get('title','role')} at {job_parsed.get('company','company')}.\n"
            f"Cadence days: {body.get('cadence_days',[0,5,10])}\n\n"
            'Return JSON array only: [{"day":0,"subject":"","body":""}]'
        )}], system="You are an expert job application writer. Return only valid JSON array.", max_tokens=800, temperature=0.5)
        return jsonify(_j.loads(raw))
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ─── VerifyID Service Integration ─────────────────────────────────────────────
# Device verification for ASICs, GPS nodes, vehicle nodes, and AI trainers
try:
    from verify_id_service import register_verify_id_routes, get_verify_id_service
    register_verify_id_routes(app)
    _verify_service = get_verify_id_service()
    print("✓ VerifyID Service loaded - ASIC/device verification and driver rewards")
except ImportError as e:
    print(f"⚠ VerifyID Service not available: {e}")
    _verify_service = None
except Exception as e:
    print(f"⚠ VerifyID Service initialization failed: {e}")
    _verify_service = None


# ─── Wallet V1 Signing Key Binding ────────────────────────────────────────────
WALLET_V1_PUBLIC_KEY_BINDINGS_FILE = os.path.join(DATA_DIR, "wallet_v1_public_key_bindings.json")


def _wallet_v1_binding_addresses_related(address: str, credential_lookup_address: str) -> bool:
    if address == credential_lookup_address:
        return True
    try:
        from wallet_v1_migration import resolve_migration
        rec = resolve_migration(credential_lookup_address)
        return bool(rec and rec.get("new_v1_address") == address)
    except Exception:
        return False


@app.route("/api/v1/wallet/bind_public_key", methods=["POST"])
def api_v1_wallet_bind_public_key():
    data = request.get_json() or {}
    address = (data.get("address") or "").strip()
    credential_lookup_address = (data.get("credential_lookup_address") or address).strip()
    public_key = (data.get("public_key") or "").strip()
    auth_secret = (data.get("auth_secret") or "").strip()
    passphrase = (data.get("passphrase") or "").strip()

    if not address or not credential_lookup_address or not public_key:
        return jsonify({"ok": False, "error": "missing_binding_fields"}), 400
    try:
        from wallet_v1_address_derivation import derive_thronos_address, validate_thronos_address
        if not validate_thronos_address(address) or not validate_thronos_address(credential_lookup_address):
            return jsonify({"ok": False, "error": "invalid_address"}), 400
        public_key_address = derive_thronos_address(public_key)
    except ValueError as ve:
        return jsonify({"ok": False, "error": "invalid_public_key", "detail": str(ve)}), 400

    # Repair token bypasses address relation check and auth validation
    token_ok = _check_repair_token(request)
    has_repair_token = token_ok is True and bool(os.environ.get('WALLET_V1_REPAIR_TOKEN', '').strip())

    # Context from address resolution (e.g. "legacy_to_canonical_migration")
    address_resolution_context = (data.get("address_resolution_context") or "").strip()
    is_migration_context = address_resolution_context == "legacy_to_canonical_migration"

    if not has_repair_token and not is_migration_context:
        if not _wallet_v1_binding_addresses_related(address, credential_lookup_address):
            return jsonify({"ok": False, "error": "credential_lookup_address_mismatch"}), 403

        ok, _state, error_key = validate_effective_auth(credential_lookup_address, auth_secret, passphrase)
        if not ok:
            status = 400 if error_key in ("missing_auth_secret", "passphrase_required") else 403
            return jsonify({"ok": False, "error": error_key or "invalid_auth"}), status

    store = load_json(WALLET_V1_PUBLIC_KEY_BINDINGS_FILE, {"bindings": {}})
    if not isinstance(store, dict):
        store = {"bindings": {}}
    store.setdefault("bindings", {})

    existing = store["bindings"].get(address)
    if existing:
        existing_pub = (existing.get("public_key") or "").strip().lower()
        if existing_pub and existing_pub == public_key.strip().lower():
            return jsonify({"ok": True, "binding": existing, "rebind": "idempotent"}), 200
        # Repair token or migration context overrides first-binding-wins
        if not has_repair_token and not is_migration_context:
            return jsonify({
                "ok": False,
                "error": "binding_already_exists",
                "detail": "This address is already bound to a different signing key.",
                "bound_key_address": existing.get("public_key_address"),
            }), 409

    proof = "repair_token" if has_repair_token else ("legacy_to_canonical_migration" if is_migration_context else "legacy_auth_secret")
    store["bindings"][address] = {
        "address": address,
        "credential_lookup_address": credential_lookup_address,
        "public_key": public_key,
        "public_key_address": public_key_address,
        "bound_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "proof": proof,
    }
    save_json(WALLET_V1_PUBLIC_KEY_BINDINGS_FILE, store)
    return jsonify({"ok": True, "binding": store["bindings"][address]}), 200


@app.route("/api/wallet/v1/key-binding/register", methods=["POST"])
def api_wallet_v1_key_binding_register():
    """
    Register a new signing key binding for a canonical V1 wallet.
    Requires repair token when WALLET_V1_REPAIR_TOKEN is configured.
    Used by the re-key ceremony UI after ownership verification.
    """
    data = request.get_json() or {}
    canonical_v1_address = (data.get("canonical_v1_address") or "").strip().upper()
    public_key = (data.get("public_key") or "").strip()
    ownership_verification_id = (data.get("ownership_verification_id") or "").strip()

    if not canonical_v1_address or not public_key:
        return jsonify({"ok": False, "error": "missing_fields"}), 400

    # Check repair token
    token_ok = _check_repair_token(request)
    if token_ok is None:
        return jsonify({"ok": False, "error": "repair_token_required"}), 401
    if token_ok is False:
        return jsonify({"ok": False, "error": "invalid_repair_token"}), 403

    # Validate address format and derive address from public key
    try:
        from wallet_v1_address_derivation import derive_thronos_address, validate_thronos_address
        if not validate_thronos_address(canonical_v1_address):
            return jsonify({"ok": False, "error": "invalid_address"}), 400
        public_key_address = derive_thronos_address(public_key)
    except ValueError as ve:
        return jsonify({"ok": False, "error": "invalid_public_key", "detail": str(ve)}), 400

    # If ownership_verification_id provided, validate it
    if ownership_verification_id:
        session = _ownership_verification_sessions.get(ownership_verification_id)
        if not session:
            return jsonify({"ok": False, "error": "invalid_ownership_verification_id"}), 403
        session_addr = session.get("canonical_v1_address", "").upper()
        if session_addr != canonical_v1_address:
            return jsonify({"ok": False, "error": "ownership_address_mismatch"}), 403

    store = load_json(WALLET_V1_PUBLIC_KEY_BINDINGS_FILE, {"bindings": {}})
    if not isinstance(store, dict):
        store = {"bindings": {}}
    store.setdefault("bindings", {})

    existing = store["bindings"].get(canonical_v1_address)
    if existing:
        existing_pub = (existing.get("public_key") or "").strip().lower()
        if existing_pub and existing_pub == public_key.strip().lower():
            return jsonify({"ok": True, "binding": existing, "rebind": "idempotent"}), 200
        # Repair token overrides first-binding-wins

    binding = {
        "address": canonical_v1_address,
        "credential_lookup_address": canonical_v1_address,
        "public_key": public_key,
        "public_key_address": public_key_address,
        "bound_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "proof": "rekey_ceremony",
        "ownership_verification_id": ownership_verification_id or None,
    }
    store["bindings"][canonical_v1_address] = binding
    save_json(WALLET_V1_PUBLIC_KEY_BINDINGS_FILE, store)

    # Consume ownership verification session (one-use)
    if ownership_verification_id and ownership_verification_id in _ownership_verification_sessions:
        del _ownership_verification_sessions[ownership_verification_id]

    return jsonify({"ok": True, "binding": binding}), 200


@app.route("/api/wallet/v1/key-binding/<address>", methods=["GET"])
def api_wallet_v1_key_binding(address):
    """
    Get binding status for a canonical wallet address.
    Frontend uses this to determine if a derived address is a bound signer.

    Returns: {ok: bool, binding: {address, public_key_address, bound_at, ...} or null}
    """
    from wallet_v1_address_derivation import validate_thronos_address

    address = (address or "").strip().upper()
    if not validate_thronos_address(address):
        return jsonify({"ok": False, "error": "invalid_address"}), 400

    try:
        store = load_json(WALLET_V1_PUBLIC_KEY_BINDINGS_FILE, {"bindings": {}})
        binding = store.get("bindings", {}).get(address)

        if binding:
            return jsonify({
                "ok": True,
                "binding": {
                    "address": binding.get("address"),
                    "bound_key_address": binding.get("public_key_address"),  # Derived from bound public key
                    "status": "active",
                    "bound_at": binding.get("bound_at")
                }
            }), 200
        else:
            return jsonify({
                "ok": True,
                "binding": None  # No binding exists
            }), 200
    except Exception as err:
        return jsonify({"ok": False, "error": "binding_lookup_failed"}), 400


@app.route("/api/wallet/v1/music/capability", methods=["GET"])
def api_wallet_v1_music_capability():
    """
    Check if a canonical V1 wallet has music platform access.
    Returns music_level_unlocked and has_active_binding flags.
    Used by the music tab to decide whether to show locked/unlocked state.
    """
    address = (request.args.get("address") or "").strip().upper()

    if not address:
        return jsonify(ok=False, error="no_canonical_address"), 400
    if not address.startswith("THR") or not validate_thr_address(address):
        return jsonify(ok=False, error="invalid_address"), 400

    try:
        store = load_json(WALLET_V1_PUBLIC_KEY_BINDINGS_FILE, {"bindings": {}})
        binding = store.get("bindings", {}).get(address)
        has_active_binding = binding is not None

        return jsonify(
            ok=True,
            address=address,
            has_active_binding=has_active_binding,
            music_level_unlocked=has_active_binding,
        ), 200
    except Exception as e:
        logger.error(f"[MusicCapability] Error: {e}")
        return jsonify(ok=False, error="internal_error"), 500


# ─── CONTRACT_ANCHOR_V1: Contract Proof Anchoring ────────────────────────────
# Anchors OPS agreement proofs to the canonical chain as real transactions.
# Uses existing chain write path (load_json/save_json on CHAIN_FILE).
CONTRACT_PROOF_LEDGER_FILE = os.path.join(DATA_DIR, "contract_proof_ledger.json")
_CONTRACT_PROOF_API_KEY = os.getenv("THRONOS_CONTRACT_PROOF_API_KEY", "").strip()

from contract_proof import register_contract_proof_routes as _register_cp_routes

_register_cp_routes(
    app=app,
    data_dir=DATA_DIR,
    chain_file=CHAIN_FILE,
    is_master_fn=is_master,
    load_json_fn=load_json,
    save_json_fn=save_json,
    persist_normalized_tx_fn=persist_normalized_tx,
    update_last_block_fn=update_last_block,
    contract_proof_api_key=_CONTRACT_PROOF_API_KEY,
)
print("✓ CONTRACT_ANCHOR_V1 contract proof routes loaded")


# ─── Startup hooks ────────────────────────────────────────────────────────────
# PR-XXX: Role-based initialization with clear logging
print(f"\n[STARTUP] Initializing {NODE_ROLE.upper()} node...")

# AI model sync (master only)
if is_master():
    print("[STARTUP] Running AI model catalog sync (master node)...")
    refresh_model_catalog(force=True)
    _start_model_scheduler()
else:
    print(f"[STARTUP] Skipping AI model sync on {NODE_ROLE} node")

# AI wallet initialization (master only)
ensure_ai_wallet()  # Has internal guard for READ_ONLY/replica nodes

# Blockchain height sync (all nodes)
print("[STARTUP] Syncing blockchain height offset...")
recompute_height_offset_from_ledger()  # Read-only, safe on all nodes

# Voting system (master only)
initialize_voting()  # Has internal guard for READ_ONLY/replica nodes

# Session cleanup (master only)
if is_master():
    try:  # Best-effort cleanup to avoid startup failures
        print("[STARTUP] Pruning empty AI sessions...")
        prune_result = prune_empty_sessions()
        logger.info(
            "Pruned empty sessions on startup: deleted=%s kept=%s",
            prune_result.get("deleted"),
            prune_result.get("kept"),
        )
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning(f"Startup session prune skipped: {exc}")
else:
    logger.info(f"[STARTUP] Skipping session prune on {NODE_ROLE} node")

# Seed transaction log from chain (one-time at startup for master nodes)
if is_master():
    try:
        print("[STARTUP] Seeding transaction log from chain...")
        with app.app_context():
            _seed_tx_log_from_chain()
        print("[STARTUP] Transaction log seeded successfully.")
    except Exception as exc:
        logger.warning(f"[STARTUP] TX log seeding skipped: {exc}")

print(f"[STARTUP] {NODE_ROLE.upper()} node initialization complete.\n")

# ─── Earn beta entry point ──────────────────────────────────────────────────
@app.get("/earn")
def earn_beta_page():
    """Wallet-first CPX beta entry. The iframe URL is never client-composed."""
    return render_template("earn_beta.html")


# ─── Public Earn / CPX publisher information ───────────────────────────────
# Kept public, static and free of account data so a provider or prospective
# user can find the applicable rules before opening a survey.
@app.get("/terms")
def earn_terms_page():
    return render_template("earn_terms.html")


@app.get("/privacy")
def earn_privacy_page():
    return render_template("earn_privacy.html")


@app.get("/contact")
def earn_contact_page():
    return render_template("earn_contact.html")

# ─── Earn Center: wallet-bound identity and transactional reward ledger ──────
# This registration deliberately has no payout worker and no live CPX callback.
# A reward cannot become paid until a separate, audited settlement path supplies
# a real chain transaction identifier.
def _verify_earn_wallet_proof(proof: dict) -> tuple[bool, str, str]:
    """Verify a short-lived signed wallet proof used only to open Earn sessions."""
    wallet = str(proof.get("wallet") or "").strip().upper()
    nonce = str(proof.get("nonce") or "").strip()
    issued_at = proof.get("issued_at")
    signature = str(proof.get("signature") or "").strip()
    public_key = str(proof.get("public_key") or "").strip()
    if not wallet or not nonce or not signature or not public_key:
        return False, "", "invalid_earn_auth_proof"
    if proof.get("purpose") != "thronos_earn_auth" or str(proof.get("version")) != "1":
        return False, "", "invalid_earn_auth_purpose"
    try:
        issued_at = int(issued_at)
        if abs(int(time.time()) - issued_at) > 300:
            return False, "", "earn_auth_proof_expired"
        message = json.dumps({
            "issued_at": issued_at, "nonce": nonce, "purpose": "thronos_earn_auth",
            "version": "1", "wallet": wallet,
        }, separators=(",", ":"), sort_keys=True).encode("utf-8")
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        public_key_obj = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), bytes.fromhex(public_key))
        public_key_obj.verify(bytes.fromhex(signature), message, ec.ECDSA(hashes.SHA256()))
        import wallet_v1_production_final as wallet_v1_prod
        binding_ok, _ = wallet_v1_prod.verify_publickey_matches_address({"from": wallet, "publicKey": public_key})
        if not binding_ok:
            return False, "", "earn_auth_key_address_mismatch"
    except Exception:
        return False, "", "invalid_earn_auth_signature"
    return True, wallet, ""


try:
    _earn_identity_key = os.getenv("EARN_IDENTITY_KEY", "").strip()
    _earn_acct_active = (
        os.environ.get("EARN_ACCOUNT_ENABLED", "").strip().lower() in ("1", "true", "yes")
        and is_master()
    )
    # EARN_ACCOUNT_ENABLED supersedes legacy Earn routes on the Master only.
    if _earn_acct_active:
        logger.info("Legacy Earn Center skipped: Account-first Earn owns the callback route")
    elif _earn_identity_key and os.getenv("EARN_CENTER_ENABLED", "0") == "1" and is_master():
        from services.earn_center import EarnStore, register_earn_routes
        _earn_db_path = os.getenv("EARN_DB_PATH", os.path.join(DATA_DIR, "earn_center.db"))
        _earn_store = EarnStore(_earn_db_path, _earn_identity_key)
        register_earn_routes(app, _earn_store, _verify_earn_wallet_proof)
        logger.info("Earn Center routes registered; CPX postbacks remain disabled")
    else:
        logger.info("Earn Center routes disabled: requires master role, EARN_CENTER_ENABLED=1 and EARN_IDENTITY_KEY")
except Exception as _earn_init_error:
    logger.error("Earn Center initialization failed: %s", _earn_init_error)

if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")
    port = int(_strip_env_quotes(os.getenv("PORT", "8000")))
    app.run(host=host, port=port)
# === AI Session API Fixes (append to end of server.py) ===========================

# server.py  (ThronosChain â€” Full, unified, quorum-enabled)
# - pledge + secure PDF (AES + QR + stego)
#
# Enable postponed evaluation for type hints used in helper functions.
from __future__ import annotations
#
# --- Imports ---
# - wallet + mining rewards
# - data volume (/app/data)
# - whitelist Î³Î¹Î± free pledges
# - Î±ÏƒÏ†Î±Î»Î­Ï‚ THR send Î¼Îµ auth_secret (seed) Î±Î½Î¬ THR address
# - migration Î³Î¹Î± Î®Î´Î· Ï…Ï€Î¬ÏÏ‡Î¿Î½Ï„Î± pledges -> send_seed / send_auth_hash
# - last_block.json Î³Î¹Î± ÏƒÏ„Î±Î¸ÎµÏÏŒ viewer/home status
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
except ImportError:  # Railway Î® env Ï‡Ï‰ÏÎ¯Ï‚ flask_cors
    # SECURITY: CORS wildcard fallback restricted â€” Phase 0 hardening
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
    # ThronosBuild â€” mobile app build service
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
    # SECURITY: Never fall back to allow-all origins â€” Phase 0 hardening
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
# - CEX LP Agent: Detects major exchange deposits â†’ Uses native Liquidity Pool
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
        logger.info("âœ… Native Bridge Coordinator (Liquidity Pools) initialized")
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
        logger.info("âœ… CEX LP Agent initialized (detects deposits â†’ Liquidity Pool)")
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
        logger.info("âœ… Stellar Bridge (background LP liquidity management) started")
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
        logger.info("âœ… Pythia AI Node Manager initialized (monitoring + AMM management)")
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
        logger.info("ðŸ›ï¸ Digital Legacy System initialized (inheritance management)")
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
        logger.info("ðŸ” Smart Contract Will System initialized (NFT wills with steganography)")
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
        logger.info("ðŸ”‘ Multi-Sig Distribution Manager initialized (asset release & audit trail)")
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
        logger.info("ðŸŒ Charity Pool Manager initialized (unclaimed assets â†’ schools, housing, charity)")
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
        logger.info("âœ… Daily pool volumes reset")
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
    # Î±Ï€ÏŒ Ï„Î¿ thronos-V3.6: ÏŒÎ»Î± Ï„Î± wallet / swaps / pools ÎºÎ»Ï€.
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

# Optional Phantom + quorum imports - Ï„Ï…Î»Î¹Î³Î¼Î­Î½Î± ÏƒÎµ try ÏŽÏƒÏ„Îµ Î½Î± bootÎ¬ÏÎµÎ¹ Ï„Î¿ app
try:
    from phantom_gateway_mainnet import get_btc_txns
    from secure_pledge_embed import create_secure_pdf_contract
    from phantom_decode import decode_payload_from_image
    from quorum_crypto import aggregate as qc_aggregate, verify as qc_verify
except ImportError as e:
    print("CRITICAL IMPORT ERROR:", e)

    # Fallback mocks Î³Î¹Î± Î½Î± Î¼Î· Ï„ÏÏŽÎ¼Îµ 500Î¬ÏÎ¹Î± ÏƒÏ„Î¿ boot
    def get_btc_txns(addr, txid):
        return []

    def create_secure_pdf_contract(*args, **kwargs):
        # placeholder ÏŒÏ„Î±Î½ Î»ÎµÎ¯Ï€ÎµÎ¹ Ï„Î¿ Ï€ÏÎ±Î³Î¼Î±Ï„Î¹ÎºÏŒ module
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
    # Log but do not crash the node â€“ fall back to no-op implementations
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

# â”€â”€â”€ CONFIG â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

# â”€â”€â”€ TEMPLATE CONTEXT PROCESSOR â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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

# â”€â”€â”€ API ERROR HANDLERS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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

# â”€â”€â”€ EVM INTEGRATION â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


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

# â”€â”€â”€ PR-182: Multi-Node Role Configuration â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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

# EDU quiz identity secret â€” signs student/teacher tokens for server-side auth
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

# â”€â”€â”€ BOOTSTRAP / SERVICE DISCOVERY CONSTANTS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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

# â”€â”€â”€ Role-based helper functions â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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

# â”€â”€â”€ End role-based helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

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

# NEW: Î±Ï€Î¿Î¸Î®ÎºÎµÏ…ÏƒÎ· sessions (Î»Î¯ÏƒÏ„Î± ÏƒÏ…Î½Î¿Î¼Î¹Î»Î¹ÏŽÎ½)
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

# â”€â”€â”€ PR-183: BTC Environment Variable Semantics â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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
PYTHIA_TEMPORARY_ROLE_ADDRESS_NOTE = "MVP only â€” temporary test address. Real Pythia signer address required for production."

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

# â”€â”€â”€ PR-184: Multi-Chain RPC Configuration â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# EVM-compatible chains
ETH_RPC_URL = os.getenv("ETH_RPC_URL", "https://eth.llamarpc.com")
BSC_RPC_URL = os.getenv("BSC_RPC_URL", "https://bsc-dataseed.binance.org")
POLYGON_RPC_URL = os.getenv("POLYGON_RPC_URL", "https://polygon-rpc.com")
ARBITRUM_RPC_URL = os.getenv("ARBITRUM_RPC_URL", "https://arb1.arbitrum.io/rpc")
OPTIMISM_RPC_URL = os.getenv("OPTIMISM_RPC_URL", "https://mainnet.optimism.io")

# Other chains
SOLANA_RPC_URL = os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
XRP_RPC_URL = os.getenv("XRP_RPC_URL", os.getenv("XRPL_RPC_URL", "https://xrplcluster.com"))

# â”€â”€â”€ USDT-on-BNB-Chain Pledge (mobile/PWA only) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# Vault EVM address that watches for incoming USDT (BEP20) pledge deposits.
# Uses BSC_RPC_URL above â€” no separate RPC needed.
# (Now sourced from WITHDRAW_CHAIN_CONFIG["bsc"]["usdt_pledge_vault"] â€” see line ~27580)
BNB_PLEDGE_VAULT = os.getenv("BSC_USDT_PLEDGE_VAULT", os.getenv("BNB_PLEDGE_VAULT", ""))  # backwards-compatible
USDT_BNB_CONTRACT = os.getenv("USDT_BNB_CONTRACT", "0x55d398326f99059fF775485246999027B3197955")  # BEP20 USDT, 18 decimals
USDT_THR_RATE = float(_strip_env_quotes(os.getenv("USDT_THR_RATE", "100")))  # legacy static rate (overridden by dynamic pricing)
MIN_USDT_PLEDGE = float(_strip_env_quotes(os.getenv("MIN_USDT_PLEDGE", "10")))  # minimum 10 USDT
# Fraction of each incoming USDT pledge that gets paired into the THR/USDT
# liquidity pool (the rest of the THR equivalent is credited straight to the
# user's wallet) â€” mirrors the existing BTC-bridge pool-seeding behavior.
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

# Hard floor for mining target â€” prevents integer underflow to 0 when many fast windows compound.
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

# Pythia/System signer wallet â€” public EVM addresses for external chain pool vaults.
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

# --- Learnâ€‘toâ€‘Earn Token Config ---
#
# A separate ledger is maintained for the Learnâ€‘toâ€‘Earn (L2E) token.  This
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

# Courses registry for Learnâ€‘toâ€‘Earn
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
# To support communityâ€‘issued meme coins and basic automated market maker (AMM)
# pools, we maintain registries for tokens and liquidity pools.  Each token
# has an entry in ``tokens.json`` with its symbol, name, total supply,
# decimals and owner.  Balances for each token are stored in
# ``token_balances.json`` keyed by token symbol and address.  Pools are
# recorded in ``pools.json``, storing reserves and provider shares for each
# pair.  These data structures are intentionally simple and serve as a
# proofâ€‘ofâ€‘concept for a more sophisticated DeFi layer in future releases.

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

# Î ÏŒÏƒÎ± blocks "Î­Ï‡Î¿Ï…Î½ Î®Î´Î· Î³Î¯Î½ÎµÎ¹" Ï€ÏÎ¹Î½ Î¾ÎµÎºÎ¹Î½Î®ÏƒÎµÎ¹ Ï„Î¿ Ï„ÏÎ­Ï‡Î¿Î½ chain Î±ÏÏ‡ÎµÎ¯Î¿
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
    logger.warning("âš ï¸  WARNING: Using default ADMIN_SECRET. Set ADMIN_SECRET environment variable for production!")
if "PLACEHOLDER" in STRIPE_WEBHOOK_SECRET or "Tuhr" in STRIPE_SECRET_KEY:
    logger.warning("âš ï¸  WARNING: Using placeholder Stripe keys. Update STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET for production!")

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


# â”€â”€â”€ HELPERS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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


# â”€â”€â”€ Whitelist Wallet System â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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

    # 1. Classic pledge (pledge_chain.json â€” has a confirmed BTC send_auth_hash)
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

    # --- Legacy pledge: no send_auth_hash â†’ auto-register on first auth ---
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
    - New BTC/USDT pledge users â€” direct pledge record
    - Old/migration users â€” pledge record under legacy address, resolved via migration map
    - Whitelisted users â€” no auth_secret required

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


# â”€â”€â”€ PR-182: Write Protection for Replica Nodes â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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


# â”€â”€â”€ Phase 4: AI Pool Management â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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


# â”€â”€â”€ Phase 5: Network Pool Management (Music Telemetry 10%) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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


# â”€â”€â”€ Phase 5: T2E (Train-to-Earn) Rewards System â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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


# â”€â”€â”€ Anti-GPS Spoofing & Car Platform Validation â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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


# â”€â”€â”€ Music / Tip Fee Philosophy â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# Tips: Artist gets 100% of tip.  Sender pays network fee ON TOP.
# Fee split: 50% burned (deflationary), 50% to AI Agent wallet (IoT miner rewards).
# Music plays: Artist royalty paid from AI Agent pool (funded by fees).
MUSIC_TIP_FEE_RATE          = 0.005   # 0.5% network fee on tips (same as send_thr)
MUSIC_TIP_MIN_FEE           = 0.001   # Minimum fee in THR
FEE_AGENT_SHARE             = 0.50    # 50% of all network fees â†’ AI Agent wallet
FEE_BURN_SHARE              = 0.50    # 50% of all network fees â†’ burned (deflation)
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


# â”€â”€â”€ LIGHTWEIGHT CHAIN CACHE â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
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
            "note": norm.get("note") or f"Swap {amount_in:.6f} {token_in} â†’ {amount_out:.6f} {token_out}",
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


# â”€â”€â”€ Token & Pool Helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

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

    NOTE â€” the codebase has **two** distinct pool ledgers, by design:

    * ``POOLS_FILE`` (``pools.json``) â€” legacy Thronos-native AMM. Pairs live
      on-chain via ledger accounting: THR â†” JAM, THR â†” WBTC, THR â†” USDT native.
      Used by the legacy pool UI (JAM/THR card, WBTC/THR card).
    * ``POOL_LIQUIDITY_LEDGER_FILE`` (``pool_liquidity_ledger.json``) â€” new
      Pythia cross-chain AMM. Pairs sit half on Thronos (THR side) and half
      on an external chain (USDT-on-BSC, USDC-on-Base), matched by the
      pool deposit watcher. Used by the Pythia AMM section of the pool UI.

    These serve different domains and are NOT interchangeable. When adding
    a feature, pick the ledger that matches the pool's chain topology.
    """
    return load_json(POOLS_FILE, [])

def save_pools(pools):
    """Persist to ``POOLS_FILE`` â€” legacy Thronos-native AMM. See ``load_pools``."""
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
    data = request.get_json() or {}

    contributor = (data.get("contributor") or "").strip()
    contrib_type = (data.get("type") or "").strip()
    content = data.get("content", {})
    tags = data.get("tags", [])
    auth_secret = (data.get("auth_secret") or "").strip()
    passphrase = (data.get("passphrase") or "").strip()

    # Server-determined rewards based on contribution type (prevent client manipulation)
    REWARD_MAP = {
        'conversation': 5.0,
        'code': 10.0,
        'document': 15.0,
        'qa': 8.0,
        'dataset': 20.0
    }
    reward = float(REWARD_MAP.get(contrib_type, 5.0))
    
    if not contributor or not contrib_type or not content:
        return jsonify(status="error", message="Missing required fields"), 400
    
    # Verify contributor authentication
    pledges = load_json(PLEDGE_CHAIN, [])
    contributor_pledge = next((p for p in pledges if p.get("thr_address") == contributor), None)
    if not contributor_pledge:
        return jsonify(status="error", message="Contributor not found"), 404
    
    stored_auth_hash = contributor_pledge.get("send_auth_hash")
    if not stored_auth_hash:
        return jsonify(status="error", message="Auth not enabled"), 400
    
    if contributor_pledge.get("has_passphrase"):
        if not passphrase:
            return jsonify(status="error", message="Passphrase required"), 400
        auth_string = f"{auth_secret}:{passphrase}:auth"
    else:
        auth_string = f"{auth_secret}:auth"
    
    if hashlib.sha256(auth_string.encode()).hexdigest() != stored_auth_hash:
        return jsonify(status="error", message="Invalid auth"), 403
    
    # Store contribution (simplified - in production, validate and process content)
    ts = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    contribution_id = f"T2E-{int(time.time())}-{secrets.token_hex(4)}"
    
    # Award T2E tokens (placeholder ledger - you may want a separate T2E ledger)
    # For now, we'll use a simple file-based approach
    t2e_file = os.path.join(DATA_DIR, "t2e_contributions.json")
    contributions = load_json(t2e_file, [])
    
    contribution = {
        "id": contribution_id,
        "contributor": contributor,
        "type": contrib_type,
        "content_hash": hashlib.sha256(json.dumps(content).encode()).hexdigest(),
        "tags": tags,
        "reward_t2e": reward,
        "timestamp": ts,
        "status": "accepted"
    }
    
    contributions.append(contribution)
    save_json(t2e_file, contributions)

    # --- Credit T2E tokens to contributor's ledger ---
    ledger = load_json(LEDGER_FILE, {})
    current_balance = float(ledger.get(contributor, 0.0))
    ledger[contributor] = round(current_balance + reward, 6)
    save_json(LEDGER_FILE, ledger)
    print(f"ðŸ’Ž T2E Reward: {contributor} earned {reward} T2E tokens (balance: {ledger[contributor]})")

    # Log to AI corpus for training
    try:
        if contrib_type in ["conversation", "qa"]:
            user_msg = content.get("user", "")
            assistant_msg = content.get("assistant", "")
            enqueue_offline_corpus(contributor, user_msg, assistant_msg, [], session_id=None)
    except Exception as e:
        print(f"T2E corpus logging error: {e}")
    
    return jsonify(status="success", tx_id=contribution_id, reward=reward), 200

@app.route("/api/t2e/balance/<thr_addr>", methods=["GET"])
def api_t2e_balance(thr_addr: str):
    """Get T2E balance and statistics for a wallet"""
    try:
        # Load T2E balances
        t2e_balances_file = os.path.join(DATA_DIR, "t2e_balances.json")
        t2e_balances = load_json(t2e_balances_file, {})
        balance = float(t2e_balances.get(thr_addr, 0.0))

        # Load project history
        t2e_history_file = os.path.join(DATA_DIR, "architect_t2e_history.json")
        t2e_history = load_json(t2e_history_file, {})
        wallet_history = t2e_history.get(thr_addr, {
            "projects_completed": 0,
            "total_t2e_earned": 0.0,
            "total_thr_spent": 0.0
        })

        # Calculate current multiplier
        projects_completed = wallet_history.get("projects_completed", 0)
        if projects_completed == 0:
            multiplier = 1.0
        elif projects_completed < 5:
            multiplier = 1.0 + (projects_completed * 0.2)
        elif projects_completed < 10:
            multiplier = 2.0 + ((projects_completed - 5) * 0.2)
        else:
            multiplier = 3.0

        return jsonify({
            "wallet": thr_addr,
            "balance": balance,
            "projects_completed": projects_completed,
            "multiplier": round(multiplier, 2),
            "total_earned": wallet_history.get("total_t2e_earned", 0.0),
            "total_thr_spent": wallet_history.get("total_thr_spent", 0.0),
            "next_multiplier_at": 5 if projects_completed < 5 else (10 if projects_completed < 10 else "MAX")
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/architect_t2e_history/<thr_addr>", methods=["GET"])
def api_architect_t2e_history(thr_addr: str):
    """Get detailed T2E earning history for Architect projects"""
    try:
        # Find all architect transactions for this wallet
        chain = load_json(CHAIN_FILE, [])
        architect_txs = [
            tx for tx in chain
            if tx.get("type") == "architect_service" and tx.get("from") == thr_addr
        ]

        # Format history
        history = []
        for tx in architect_txs:
            history.append({
                "session_id": tx.get("session_id"),
                "blueprint": tx.get("blueprint"),
                "timestamp": tx.get("timestamp"),
                "thr_spent": tx.get("amount", 0.0),
                "files_count": tx.get("files_count", 0),
                "total_kb": round(tx.get("total_bytes", 0) / 1024.0, 2)
            })

        return jsonify({
            "wallet": thr_addr,
            "projects": history,
            "total_projects": len(history)
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/architect/complete_project", methods=["POST"])
def api_architect_complete_project():
    """
    Mark an Architect project as complete and reward T2E tokens.
    Called from chat.html when user finishes development.

    Reward calculation:
    - Base: 20 T2E tokens
    - +5 T2E per file created
    - +10 T2E per 10KB of code
    """
    data = request.get_json() or {}


    wallet = (data.get("wallet") or "").strip()
    session_id = (data.get("session_id") or "").strip()

    if not wallet:
        return jsonify(error="Wallet required"), 400

    if not session_id:
        return jsonify(error="Session ID required"), 400

    # Find the architect transaction for this session
    chain = load_json(CHAIN_FILE, [])
    architect_tx = None
    for tx in reversed(chain):
        if tx.get("type") == "architect_service" and tx.get("session_id") == session_id:
            architect_tx = tx
            break

    if not architect_tx:
        return jsonify(error="Architect session not found"), 404

    # Calculate T2E reward
    base_reward = 20.0
    files_count = architect_tx.get("files_count", 0)
    total_bytes = architect_tx.get("total_bytes", 0)
    total_kb = total_bytes / 1024.0

    file_bonus = files_count * 5.0
    size_bonus = (total_kb / 10.0) * 10.0

    total_reward = round(base_reward + file_bonus + size_bonus, 2)

    # Credit T2E tokens to ledger
    ledger = load_json(LEDGER_FILE, {})
    current_balance = float(ledger.get(wallet, 0.0))
    ledger[wallet] = round(current_balance + total_reward, 6)
    save_json(LEDGER_FILE, ledger)

    # Create T2E reward transaction
    tx = {
        "type": "t2e_architect_reward",
        "to": wallet,
        "amount": total_reward,
        "fee": 0.0,
        "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
        "session_id": session_id,
        "files_count": files_count,
        "total_kb": round(total_kb, 2),
        "reason": "Architect project completion"
    }
    chain.append(tx)
    save_json(CHAIN_FILE, chain)
    update_last_block(tx, is_block=False)

    print(f"ðŸŽ“ T2E Architect Reward: {wallet} â†’ {total_reward} THR ({files_count} files, {total_kb:.2f} KB)")

    return jsonify({
        "status": "rewarded",
        "reward": total_reward,
        "new_balance": ledger[wallet],
        "breakdown": {
            "base": base_reward,
            "file_bonus": file_bonus,
            "size_bonus": size_bonus
        }
    }), 200

@app.route("/api/v1/train2earn/contributions/<thr_addr>", methods=["GET"])
def api_train2earn_contributions(thr_addr: str):
    """
    Return contribution history for a specific contributor.
    """
    t2e_file = os.path.join(DATA_DIR, "t2e_contributions.json")
    contributions = load_json(t2e_file, [])
    
    user_contributions = [
        c for c in contributions
        if c.get("contributor") == thr_addr
    ]

    return jsonify({
        "contributor": thr_addr,
        "contributions": user_contributions,
        "total": len(user_contributions)
    }), 200


def _base_token_catalog():
    """Return metadata for the core Thronos tokens with supply details."""
    ledger = load_json(LEDGER_FILE, {})
    wbtc_ledger = load_json(WBTC_LEDGER_FILE, {})
    l2e_ledger = load_json(L2E_LEDGER_FILE, {})

    def supply_of(ledger_map):
        try:
            return round(sum(float(v) for v in ledger_map.values()), 6)
        except Exception:
            return 0.0

    return [
        {
            "symbol": "THR",
            "name": "Thronos",
            "decimals": 6,
            "logo_url": url_for("static", filename="img/thronos-token.png", _external=False),
            "total_supply": supply_of(ledger),
            "type": "native",
            "transferable": True,
        },
        {
            "symbol": "WBTC",
            "name": "Wrapped Bitcoin",
            "decimals": 8,
            "logo_url": url_for("static", filename="img/wbtc-logo.png", _external=False),
            "total_supply": supply_of(wbtc_ledger),
            "type": "wrapped",
            "transferable": True,
        },
        {
            "symbol": "L2E",
            "name": "Learn-to-Earn",
            "decimals": 6,
            "logo_url": url_for("static", filename="img/l2e-logo.png", _external=False),
            "total_supply": supply_of(l2e_ledger),
            "type": "reward",
            "transferable": True,
        },
        # Cross-chain shadow tokens: transferable via token_balances internal ledger.
        # Balances are credited from on-chain deposits (pool_deposit_watcher) or from
        # pledge_vault sweeps. Artists can accept these as tips and later withdraw
        # to their own EVM address via the withdrawal flow.
        {
            "symbol": "USDT",
            "name": "Tether USD (cross-chain shadow)",
            "decimals": 6,
            "logo_url": url_for("static", filename="img/usdt-logo.png", _external=False),
            "total_supply": 0.0,
            "type": "crosschain_shadow",
            "transferable": True,
            "origin_chain": "bsc",
        },
        {
            "symbol": "USDC",
            "name": "USD Coin (cross-chain shadow)",
            "decimals": 6,
            "logo_url": url_for("static", filename="img/usdc-logo.png", _external=False),
            "total_supply": 0.0,
            "type": "crosschain_shadow",
            "transferable": True,
            "origin_chain": "base",
        },
    ]


def canonical_media_url(url: str | None) -> str:
    if not url:
        return ""

    u = url.strip()

    if u.startswith("http://") or u.startswith("https://"):
        try:
            parsed = urlparse(u)
            u = parsed.path
        except Exception:
            return u

    if u.startswith("/static/nft_images/"):
        fname = u.split("/")[-1]
        return f"/media/nft_images/{fname}"

    if u.startswith("/static/token_logos/"):
        fname = u.split("/")[-1]
        return f"/media/token_logos/{fname}"

    if u.startswith("/media/"):
        return u

    if u.startswith("media/"):
        return "/" + u

    if u.startswith(("token_logos/", "nft_images/", "tracks/", "covers/")):
        return "/media/" + u

    return u


def normalize_media_url(url: str | None) -> str:
    if not url:
        return ""

    value = url.strip()

    value = re.sub(r"^https?://(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d+)?", "", value, flags=re.IGNORECASE)
    for origin in ("https://thrchain.vercel.app", "https://thrchain.up.railway.app"):
        if value.lower().startswith(origin):
            value = value[len(origin):]

    if value.startswith("http://") or value.startswith("https://"):
        try:
            parsed = urlparse(value)
            value = parsed.path or ""
        except Exception:
            return value

    value = re.sub(r"/{2,}", "/", value)

    if value.startswith("/static/nft_images/"):
        return value.replace("/static/nft_images/", "/media/nft_images/")

    if value.startswith("/static/token_logos/"):
        return value.replace("/static/token_logos/", "/media/token_logos/")

    if value.startswith("/media/static/"):
        return value.replace("/media/static/", "/static/")

    if value.startswith("/media/") or value.startswith("/static/"):
        return value

    if value.startswith("media/") or value.startswith("static/"):
        return f"/{value}"

    for marker in ("/media/", "/static/"):
        idx = value.find(marker)
        if idx != -1:
            return value[idx:]

    return value


def normalize_image_url(url: str | None) -> str | None:
    if not url:
        return None
    # Strip localhost URLs for production safety
    value = re.sub(r"^https?://localhost:\d+", "", url, flags=re.IGNORECASE)
    if value.startswith("http"):
        return value
    if value.startswith("/media/"):
        return f"{MEDIA_URL.rstrip('/')}{value}"
    return f"{ASSET_CDN_BASE}/{value.lstrip('/')}"


def get_all_tokens():
    """Centralized catalog that returns base + custom tokens."""
    catalog_map: dict[str, dict] = {}

    def _merge_token(entry: dict, source: str):
        if not isinstance(entry, dict):
            return
        sym = (entry.get("symbol") or "").upper()
        if not sym:
            return
        merged = catalog_map.get(sym, {})
        merged.update(entry)
        merged["symbol"] = sym
        merged.setdefault("type", source)
        catalog_map[sym] = merged

    for base in _base_token_catalog():
        _merge_token(base, base.get("type", "base"))

    for t in load_tokens():
        logo_path = t.get("logo_path") or t.get("logo")
        if logo_path:
            t["logo_url"] = url_for("media", filename=logo_path, _external=False)
        _merge_token(t, t.get("type", "custom"))

    for symbol, meta in load_custom_tokens().items():
        logo_path = meta.get("logo_path") or meta.get("logo")
        _merge_token(
            {
                "symbol": symbol,
                "name": meta.get("name", symbol),
                "decimals": meta.get("decimals", 6),
                "logo_url": url_for("media", filename=logo_path, _external=False) if logo_path else None,
                "total_supply": meta.get("total_supply") or meta.get("initial_supply"),
                "type": meta.get("type", "experimental"),
                "token_id": meta.get("id"),
                "creator": meta.get("creator") or meta.get("owner"),
                "created_at": meta.get("created_at"),
            },
            meta.get("source", "experimental"),
        )

    catalog: list[dict] = []
    for sym, meta in catalog_map.items():
        tok = meta.copy()
        try:
            tok["decimals"] = int(tok.get("decimals", 6))
        except Exception:
            tok["decimals"] = 6
        logo_url = tok.get("logo_url") or tok.get("logo")
        tok["logo_url"] = normalize_image_url(logo_url)
        catalog.append(tok)

    catalog.sort(key=lambda t: t.get("symbol"))
    return catalog


def get_balance_from_store(wallet: str, ledger_type: str, default: float = 0.0) -> float:
    if not wallet:
        return default
    if USE_SQLITE_LEDGER:
        with _get_ledger_db_connection() as conn:
            row = conn.execute(
                "SELECT balance FROM balances WHERE ledger_type = ? AND address = ?",
                (ledger_type, wallet),
            ).fetchone()
        if row:
            return float(row["balance"])
        return default
    ledger_path = {
        "thr": LEDGER_FILE,
        "wbtc": WBTC_LEDGER_FILE,
        "l2e": L2E_LEDGER_FILE,
    }.get(ledger_type)
    if not ledger_path:
        return default
    ledger = load_json(ledger_path, {})
    return float(ledger.get(wallet, default))


def get_thr_balance(address: str) -> tuple[float, str]:
    """
    Case-insensitive THR balance lookup.

    Tries (in order):
    1. Exact match (fastest path)
    2. Uppercase address (most wallets canonicalize to upper)
    3. Case-insensitive scan (for mixed-case legacy records)
    4. SQLite UPPER() match (when USE_SQLITE_LEDGER=True)

    Returns (balance, source) where source is one of:
      ledger_exact | ledger_upper | ledger_case_insensitive |
      sqlite_exact | sqlite_upper | zero
    """
    if not address:
        return 0.0, "zero"

    addr_upper = address.upper()

    if USE_SQLITE_LEDGER:
        with _get_ledger_db_connection() as conn:
            row = conn.execute(
                "SELECT balance FROM balances WHERE ledger_type = 'thr' AND address = ?",
                (address,),
            ).fetchone()
            if row:
                return float(row["balance"]), "sqlite_exact"
            row = conn.execute(
                "SELECT balance FROM balances WHERE ledger_type = 'thr' AND UPPER(address) = UPPER(?)",
                (address,),
            ).fetchone()
            if row:
                return float(row["balance"]), "sqlite_upper"
        return 0.0, "zero"

    # JSON ledger fallback
    ledger = load_json(LEDGER_FILE, {})
    if address in ledger:
        return float(ledger[address]), "ledger_exact"
    if addr_upper in ledger:
        return float(ledger[addr_upper]), "ledger_upper"
    # Case-insensitive scan (O(n) but only reached for legacy mixed-case records)
    for k, v in ledger.items():
        if k.upper() == addr_upper:
            return float(v), "ledger_case_insensitive"
    return 0.0, "zero"


def get_token_balance(address: str, token: str, chain: str = "thronos") -> tuple[float, str]:
    """
    Get token balance for an address on a specific chain.

    Args:
        address: Thronos or EVM address
        token: Token symbol (THR, USDT, USDC, WBTC, etc.)
        chain: Blockchain (thronos, bsc, base, arbitrum, eth)

    Returns (balance, source) where source indicates where the balance came from.
    """
    if not address:
        return 0.0, "zero"

    # THR is on Thronos chain only
    if token == "THR" and chain == "thronos":
        return get_thr_balance(address)

    # WBTC (wrapped Bitcoin on Thronos)
    if token == "WBTC" and chain == "thronos":
        balance = get_balance_from_store(address, "wbtc", 0.0)
        return float(balance), "ledger_wbtc" if balance > 0 else "zero"

    # L2E token on Thronos
    if token == "L2E" and chain == "thronos":
        balance = get_balance_from_store(address, "l2e", 0.0)
        return float(balance), "ledger_l2e" if balance > 0 else "zero"

    # EVM-chain tokens (USDT/USDC/etc) â€” placeholder for Phase 2.2+
    # When RPC integration is implemented, fetch balance from smart contract
    return 0.0, "zero"


def calculate_external_fee_split(gas_fee_usd: float) -> dict:
    """
    Split external service fee between fee_collector and pool top-up reserve.

    External fee split policy (Phase 2.2):
    - 87.5% of gas_fee_usd â†’ fee_collector_address (service provider)
    - 12.5% of gas_fee_usd â†’ pool reserve top-up (liquidity protection)

    Example: $2.00 gas fee â†’ $1.75 to fee_collector + $0.25 pool top-up

    Args:
        gas_fee_usd: Total external gas fee in USD

    Returns dict with:
        fee_collector_usd: Amount sent to fee_collector
        pool_topup_usd: Amount added to pool reserve
    """
    fee_collector_fraction = 0.875  # 87.5%
    pool_topup_fraction = 0.125     # 12.5%
    return {
        "fee_collector_usd": round(gas_fee_usd * fee_collector_fraction, 6),
        "pool_topup_usd": round(gas_fee_usd * pool_topup_fraction, 6),
    }


def record_external_service_fee_collection(
    withdrawal_id: str,
    thr_address: str,
    chain: str,
    token: str,
    gas_fee_usd: float,
    fee_collector_address: str = ""
) -> dict:
    """
    Record when external service fee is collected to fee_collector address.

    Phase 2.2: When user requests cross-chain withdrawal, the system:
    1. Records external_service_fee_collected event
    2. Splits the fee ($2.00 â†’ $1.75 collector + $0.25 pool)
    3. Records external_fee_split_recorded event
    4. Records pool_topup_from_service_fee event

    Args:
        withdrawal_id: Request ID (WDREQ-*)
        thr_address: User's THR address
        chain: Destination chain (bsc, base, arbitrum, eth)
        token: Token being withdrawn (USDT, USDC)
        gas_fee_usd: Total external gas fee in USD
        fee_collector_address: EVM address that collects the fee

    Returns:
        Event record with split breakdown
    """
    split = calculate_external_fee_split(gas_fee_usd)
    timestamp = time.time()

    event = add_wallet_history_event(
        thr_address=thr_address,
        event_type="external_service_fee_collected",
        chain=chain,
        asset=token,
        amount=gas_fee_usd,
        status="confirmed",
        direction="fee",
        internal_txid=withdrawal_id,
        external_to=fee_collector_address,
        network_label=WITHDRAW_CHAIN_CONFIG.get(chain, {}).get("label", chain.upper()),
        timestamp=timestamp,
    )

    # Record the split breakdown
    split_event = add_wallet_history_event(
        thr_address=thr_address,
        event_type="external_fee_split_recorded",
        chain=chain,
        asset=token,
        amount=gas_fee_usd,
        status="confirmed",
        direction="accounting",
        internal_txid=withdrawal_id,
        network_label=WITHDRAW_CHAIN_CONFIG.get(chain, {}).get("label", chain.upper()),
        timestamp=timestamp,
    )
    # Attach split breakdown to the event
    split_event["fee_collector_usd"] = split["fee_collector_usd"]
    split_event["pool_topup_usd"] = split["pool_topup_usd"]

    # Record pool top-up from service fee
    pool_topup_event = add_wallet_history_event(
        thr_address="SYSTEM_POOL_TOPUP",  # System accounting, not user-specific
        event_type="pool_topup_from_service_fee",
        chain=chain,
        asset=token,
        amount=split["pool_topup_usd"],
        status="confirmed",
        direction="pool",
        internal_txid=withdrawal_id,
        network_label=WITHDRAW_CHAIN_CONFIG.get(chain, {}).get("label", chain.upper()),
        timestamp=timestamp,
    )

    return {
        "withdrawal_id": withdrawal_id,
        "fee_collection_event": event,
        "split_event": split_event,
        "pool_topup_event": pool_topup_event,
        "split": split,
    }


def record_gas_reserve_accounting(
    chain: str,
    asset: str,
    amount_usd: float,
    gas_wallet_address: str = "",
    reference_withdrawal_id: str = ""
) -> dict:
    """
    Record gas reserve accounting (system operation, not user-specific).

    Phase 2.2: Track gas replenishment operations for operational visibility.

    Args:
        chain: Chain requiring gas (bsc, base, arbitrum, eth)
        asset: Native coin (BNB, ETH, etc.) or gas token
        amount_usd: Gas reserve replenishment in USD equivalent
        gas_wallet_address: Gas wallet receiving replenishment
        reference_withdrawal_id: Related withdrawal request ID if applicable

    Returns:
        Event record for audit trail
    """
    timestamp = time.time()

    event = add_wallet_history_event(
        thr_address="SYSTEM_GAS_ACCOUNTING",
        event_type="gas_reserve_accounted",
        chain=chain,
        asset=asset,
        amount=amount_usd,
        status="confirmed",
        direction="accounting",
        external_to=gas_wallet_address,
        internal_txid=reference_withdrawal_id,
        network_label=WITHDRAW_CHAIN_CONFIG.get(chain, {}).get("label", chain.upper()),
        timestamp=timestamp,
    )

    return event


def get_withdrawal_fee_distinction(dest_chain: str) -> dict:
    """
    Determine fee model distinction for withdrawal operations.

    Phase 2.2: Distinguishes internal vs external fees:
    - Internal (Thronosâ†’Thronos): THR-only protocol fee
    - External (Thronosâ†’EVM): HYBRID fee (THR protocol + external service fee)

    Args:
        dest_chain: Destination chain (thronos, bsc, base, arbitrum, eth, btc)

    Returns dict with:
        is_external: True if external chain withdrawal
        fee_model: "thr_only" | "hybrid" | "external_token_only"
        applies_external_fee: True if external service fee applies
        description: Human-readable fee model
    """
    is_external_chain = dest_chain.lower() not in ("thronos", "thr")

    return {
        "is_external": is_external_chain,
        "dest_chain": dest_chain,
        "fee_model": WITHDRAWAL_FEE_MODE if is_external_chain else "thr_only",
        "applies_external_fee": is_external_chain and WITHDRAWAL_FEE_MODE in ("hybrid", "external_token_only"),
        "applies_protocol_fee_thr": is_external_chain and WITHDRAWAL_FEE_MODE in ("hybrid", "thr_only"),
        "description": (
            "External cross-chain withdrawal (HYBRID: THR protocol fee + external service fee)"
            if is_external_chain and WITHDRAWAL_FEE_MODE == "hybrid"
            else "Internal Thronos transfer (THR protocol fee only)"
            if not is_external_chain
            else f"External cross-chain withdrawal ({WITHDRAWAL_FEE_MODE})"
        ),
    }


def get_wallet_balances(wallet: str):
    thr_balance = round(get_balance_from_store(wallet, "thr", 0.0), 6)
    wbtc_balance = round(get_balance_from_store(wallet, "wbtc", 0.0), 8)
    l2e_balance = round(get_balance_from_store(wallet, "l2e", 0.0), 6)

    custom_token_balances = load_token_balances()
    prices_cache = {}

    def price_for(symbol):
        if symbol not in prices_cache:
            prices_cache[symbol] = get_token_price_in_thr(symbol)
        return prices_cache[symbol]

    wbtc_price = price_for("WBTC")
    l2e_price = price_for("L2E")
    try:
        btc_data = fetch_btc_price()
        btc_usd = float(btc_data.get("usd") or btc_data.get("eur") or 0)
    except Exception:
        btc_usd = 0.0
    thr_usd = btc_usd * 0.0001 if btc_usd else None
    wbtc_price_thr = wbtc_price
    tokens = [
        {
            "symbol": "THR",
            "name": "Thronos",
            "balance": thr_balance,
            "decimals": 6,
            "logo": "/static/img/thronos-token.png",
            "logo_url": url_for("static", filename="img/thronos-token.png", _external=False),
            "color": "#00ff66",
            "chain": "Thronos",
            "type": "native",
            "price_in_thr": 1.0,
            "value_in_thr": thr_balance,
            "value_wbtc": round(thr_balance / wbtc_price_thr, 8) if wbtc_price_thr else None,
            "value_usd": round(thr_balance * thr_usd, 6) if thr_usd else None,
        },
        {
            "symbol": "WBTC",
            "name": "Wrapped Bitcoin",
            "balance": wbtc_balance,
            "decimals": 8,
            "logo": "/static/img/wbtc-logo.png",
            "logo_url": url_for("static", filename="img/wbtc-logo.png", _external=False),
            "color": "#f7931a",
            "chain": "Thronos",
            "type": "wrapped",
            "price_in_thr": wbtc_price,
            "value_in_thr": round(wbtc_balance * wbtc_price, 6) if wbtc_price is not None else None,
            "value_wbtc": wbtc_balance,
            "value_usd": round(wbtc_balance * btc_usd, 6) if btc_usd else None,
        },
        {
            "symbol": "L2E",
            "name": "Learn-to-Earn",
            "balance": l2e_balance,
            "decimals": 6,
            "logo": "/static/img/l2e-logo.png",
            "logo_url": url_for("static", filename="img/l2e-logo.png", _external=False),
            "color": "#00ccff",
            "chain": "Thronos",
            "type": "reward",
            "price_in_thr": l2e_price,
            "value_in_thr": round(l2e_balance * l2e_price, 6) if l2e_price is not None else None,
            "value_wbtc": round(l2e_balance * l2e_price / wbtc_price_thr, 8) if (l2e_price and wbtc_price_thr) else None,
            "value_usd": round(l2e_balance * l2e_price * thr_usd, 6) if (l2e_price and thr_usd) else None,
        },
    ]

    for token in tokens:
        token["logo_url"] = normalize_media_url(token.get("logo_url") or token.get("logo") or "")
        token["logo"] = token.get("logo_url") or token.get("logo") or ""

    custom_tokens = load_custom_tokens()
    for symbol, token_data in custom_tokens.items():
        token_id = token_data.get("id")
        if not token_id:
            continue
        token_ledger = load_custom_token_ledger(token_id)
        token_balance = round(float(token_ledger.get(wallet, 0.0)), token_data.get("decimals", 6))

        # CRITICAL FIX #2: Use correct logo URL (media vs static)
        logo_path = resolve_token_logo(token_data)

        # If logo_path starts with "token_logos/", it's in MEDIA_DIR â†’ use /media/
        # Otherwise (e.g., "img/..."), it's in static â†’ use /static/
        if logo_path:
            if logo_path.startswith("token_logos/"):
                logo_url = f"/media/{logo_path}"
            else:
                logo_url = f"/static/{logo_path}"
        else:
            logo_url = None

        token_price = price_for(symbol)
        value_in_thr = round(token_balance * token_price, 6) if token_price is not None else None
        tokens.append({
            "symbol": symbol,
            "name": token_data.get("name", symbol),
            "balance": token_balance,
            "decimals": token_data.get("decimals", 6),
            "logo": normalize_media_url(logo_url or ""),
            "logo_url": normalize_media_url(logo_url or ""),
            "color": token_data.get("color", "#00ff66"),
            "chain": "Thronos",
            "type": "experimental",
            "token_id": token_id,
            "creator": token_data.get("creator", ""),
            "price_in_thr": token_price,
            "value_in_thr": value_in_thr,
            "value_wbtc": round(value_in_thr / wbtc_price_thr, 8) if (value_in_thr is not None and wbtc_price_thr) else None,
            "value_usd": round(value_in_thr * thr_usd, 6) if (value_in_thr is not None and thr_usd) else None,
        })

    token_balances = {
        "THR": thr_balance,
        "WBTC": wbtc_balance,
        "L2E": l2e_balance,
    }
    for symbol, balances in custom_token_balances.items():
        try:
            token_balances[symbol] = round(float(balances.get(wallet, 0.0)), 6)
        except Exception:
            token_balances[symbol] = 0.0

    return {
        "thr": thr_balance,
        "wbtc": wbtc_balance,
        "l2e": l2e_balance,
        "token_balances": token_balances,
        "tokens": tokens,
    }


def _balance_cache_key(wallet: str) -> str:
    return f"balances:{wallet}"


def _get_cached_balances_from_redis(wallet: str, tip_hash: str) -> dict | None:
    if not REDIS_CLIENT:
        return None
    try:
        raw = REDIS_CLIENT.get(_balance_cache_key(wallet))
        if not raw:
            return None
        payload = json.loads(raw)
        if payload.get("tip_hash") != tip_hash:
            return None
        return payload.get("data")
    except Exception:
        return None


def _set_cached_balances_in_redis(wallet: str, tip_hash: str, data: dict) -> None:
    if not REDIS_CLIENT:
        return
    try:
        payload = json.dumps({"tip_hash": tip_hash, "data": data})
        REDIS_CLIENT.setex(_balance_cache_key(wallet), int(BALANCE_CACHE_TTL), payload)
    except Exception:
        return


def get_wallet_balances_cached(wallet: str) -> dict:
    now = time.time()
    # Try to get tip_hash but don't block if it takes too long
    try:
        snapshot = LAST_BLOCK_SNAPSHOT if LAST_BLOCK_SNAPSHOT else load_json(LAST_BLOCK_FILE, {})
        tip_hash = (snapshot.get("block_hash") or "").strip() if isinstance(snapshot, dict) else ""
    except Exception:
        tip_hash = ""  # Fallback: cache without block validation

    redis_payload = _get_cached_balances_from_redis(wallet, tip_hash)
    if redis_payload:
        return redis_payload

    entry = BALANCE_CACHE.get(wallet)
    if (
        entry
        and entry.get("tip_hash") == tip_hash
        and now - entry.get("ts", 0.0) < BALANCE_CACHE_TTL
    ):
        return entry["data"]
    data = get_wallet_balances(wallet)
    BALANCE_CACHE[wallet] = {"ts": now, "data": data, "tip_hash": tip_hash}
    _set_cached_balances_in_redis(wallet, tip_hash, data)
    return data

def load_attest_store():
    return load_json(ATTEST_STORE_FILE, {})

def save_attest_store(store):
    save_json(ATTEST_STORE_FILE, store)

def load_mail_attestations():
    return load_json(MAIL_ATTESTATIONS_FILE, [])

def save_mail_attestations(items):
    save_json(MAIL_ATTESTATIONS_FILE, items)


def load_referral_accounts():
    return load_json(REFERRAL_ACCOUNTS_FILE, {})


def save_referral_accounts(data):
    save_json(REFERRAL_ACCOUNTS_FILE, data)


def load_referral_earnings():
    return load_json(REFERRAL_EARNINGS_FILE, [])


def save_referral_earnings(rows):
    save_json(REFERRAL_EARNINGS_FILE, rows)


def _require_commerce_api_key(payload_key: str = ""):
    expected_api_key = _strip_env_quotes(os.getenv("THRONOS_COMMERCE_API_KEY", ""))
    provided_api_key = (
        request.headers.get("X-API-Key")
        or request.headers.get("Authorization", "").replace("Bearer ", "", 1)
        or payload_key
        or ""
    ).strip()
    if not expected_api_key or not provided_api_key or provided_api_key != expected_api_key:
        return False
    return True


def _require_commerce_or_admin_key(payload_key: str = ""):
    if _require_commerce_api_key(payload_key):
        return True

    provided = (
        request.headers.get("X-Admin-Secret")
        or request.headers.get("X-API-Key")
        or request.headers.get("Authorization", "").replace("Bearer ", "", 1)
        or request.args.get("adminSecret")
        or request.args.get("secret")
        or payload_key
        or ""
    ).strip()
    expected_admin = (_strip_env_quotes(os.getenv("ADMIN_SECRET", "")) or ADMIN_SECRET or "").strip()
    return bool(expected_admin and provided and provided == expected_admin)

# â”€â”€â”€ Voting Helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def load_voting():
    """Load voting data with default structure if file doesn't exist."""
    default = {
        "polls": [],
        "votes": {}
    }
    return load_json(VOTING_FILE, default)

def save_voting(voting_data):
    """Persist voting data to VOTING_FILE."""
    save_json(VOTING_FILE, voting_data)

def initialize_voting():
    """Initialize default voting polls for Crypto Hunters features."""
    # PR-182 FIX: Skip on replica/read-only nodes
    if READ_ONLY or NODE_ROLE != "master":
        print(f"[VOTING] Skipping initialization on {NODE_ROLE} node (READ_ONLY={READ_ONLY})")
        return {}

    voting_data = load_voting()

    # Only initialize if no polls exist
    if not voting_data.get("polls"):
        voting_data["polls"] = [
            {
                "id": "feature_pvp",
                "title": {
                    "en": "PvP Battle Arena",
                    "el": "Î‘ÏÎ­Î½Î± ÎœÎ¬Ï‡Î·Ï‚ PvP"
                },
                "description": {
                    "en": "Add player vs player combat zones",
                    "el": "Î ÏÎ¿ÏƒÎ¸Î®ÎºÎ· Î¶Ï‰Î½ÏŽÎ½ Î¼Î¬Ï‡Î·Ï‚ Ï€Î±Î¯ÎºÏ„Î· ÎµÎ½Î±Î½Ï„Î¯Î¿Î½ Ï€Î±Î¯ÎºÏ„Î·"
                },
                "votes": 0
            },
            {
                "id": "feature_guilds",
                "title": {
                    "en": "Guild System",
                    "el": "Î£ÏÏƒÏ„Î·Î¼Î± Î£Ï…Î½Ï„ÎµÏ‡Î½Î¹ÏŽÎ½"
                },
                "description": {
                    "en": "Form teams and compete together",
                    "el": "Î”Î·Î¼Î¹Î¿Ï…ÏÎ³Î®ÏƒÏ„Îµ Î¿Î¼Î¬Î´ÎµÏ‚ ÎºÎ±Î¹ Î±Î½Ï„Î±Î³Ï‰Î½Î¹ÏƒÏ„ÎµÎ¯Ï„Îµ Î¼Î±Î¶Î¯"
                },
                "votes": 0
            },
            {
                "id": "feature_nft",
                "title": {
                    "en": "NFT Collectibles",
                    "el": "Î£Ï…Î»Î»ÎµÎºÏ„Î¹ÎºÎ¬ NFT"
                },
                "description": {
                    "en": "Earn unique NFT rewards",
                    "el": "ÎšÎµÏÎ´Î¯ÏƒÏ„Îµ Î¼Î¿Î½Î±Î´Î¹ÎºÎ­Ï‚ Î±Î½Ï„Î±Î¼Î¿Î¹Î²Î­Ï‚ NFT"
                },
                "votes": 0
            },
            {
                "id": "feature_staking",
                "title": {
                    "en": "THR Staking Rewards",
                    "el": "Î‘Î½Ï„Î±Î¼Î¿Î¹Î²Î­Ï‚ Staking THR"
                },
                "description": {
                    "en": "Stake THR to earn passive rewards",
                    "el": "ÎšÎ¬Î½Ï„Îµ stake THR Î³Î¹Î± Ï€Î±Î¸Î·Ï„Î¹ÎºÎ­Ï‚ Î±Î½Ï„Î±Î¼Î¿Î¹Î²Î­Ï‚"
                },
                "votes": 0
            },
            # New poll: allow the community to vote on deploying a second peer node for the
            # Crypto Hunters network.  A secondary peer improves redundancy and network
            # reliability.  This was requested so that users can participate in a more
            # decentralised manner.
            {
                "id": "feature_second_peer",
                "title": {
                    "en": "Second Peer Node",
                    "el": "Î”ÎµÏÏ„ÎµÏÎ¿Ï‚ ÎšÏŒÎ¼Î²Î¿Ï‚ Peer"
                },
                "description": {
                    "en": "Deploy a second peer node to improve redundancy and reliability in the Crypto Hunters game network.",
                    "el": "Î•Î³ÎºÎ±Ï„Î¬ÏƒÏ„Î±ÏƒÎ· Î´ÎµÏÏ„ÎµÏÎ¿Ï… ÎºÏŒÎ¼Î²Î¿Ï… peer Î³Î¹Î± Î²ÎµÎ»Ï„Î¯Ï‰ÏƒÎ· Ï„Î·Ï‚ Î±Î¾Î¹Î¿Ï€Î¹ÏƒÏ„Î¯Î±Ï‚ ÎºÎ±Î¹ Î±Î½Î¸ÎµÎºÏ„Î¹ÎºÏŒÏ„Î·Ï„Î±Ï‚ Ï„Î¿Ï… Î´Î¹ÎºÏ„ÏÎ¿Ï… Ï„Î¿Ï… Ï€Î±Î¹Ï‡Î½Î¹Î´Î¹Î¿Ï Crypto Hunters."
                },
                "votes": 0
            }
        ]
        voting_data["votes"] = {}
        save_voting(voting_data)

    return voting_data

def calculate_dynamic_fee(amount: float) -> float:
    """
    Calculates dynamic burn fee based on transaction amount.
    Higher amounts = Lower fee percentage (incentivizes larger transactions)

    Fee Tiers:
    - 0-10 THR:     0.5% (0.005)
    - 10-100 THR:   0.3% (0.003)
    - 100-1000 THR: 0.15% (0.0015)
    - 1000+ THR:    0.05% (0.0005)
    """
    if amount >= 1000:
        fee_rate = 0.0005  # 0.05%
    elif amount >= 100:
        fee_rate = 0.0015  # 0.15%
    elif amount >= 10:
        fee_rate = 0.003   # 0.3%
    else:
        fee_rate = 0.005   # 0.5%

    fee = amount * fee_rate
    return round(max(MIN_FEE, fee), 6)

def calculate_fixed_burn_fee(amount: float, speed: str = "fast") -> float:
    """Calculate the fixed burn fee for THR sends."""
    if speed == "slow":
        fee_rate = 0.0009  # 0.09%
    else:
        fee_rate = FEE_RATE  # fixed 0.5%
    fee = amount * fee_rate
    return round(max(MIN_FEE, fee), 6)


def split_and_credit_fee(fee: float, source: str = "transfer") -> dict:
    """
    Split a network fee: 50% burned (deflation), 50% credited to AI Agent wallet.
    The AI Agent wallet uses its balance to fund IoT miner rewards in blocks.
    Returns dict with amounts for logging.
    """
    agent_share = round(fee * FEE_AGENT_SHARE, 6)
    burn_share = round(fee - agent_share, 6)  # remainder to avoid rounding loss

    if agent_share > 0:
        ledger = load_json(LEDGER_FILE, {})
        ledger[AI_WALLET_ADDRESS] = round(float(ledger.get(AI_WALLET_ADDRESS, 0)) + agent_share, 6)
        save_json(LEDGER_FILE, ledger)
        logger.info(f"[FEE_SPLIT] {fee} THR fee from {source}: {agent_share} â†’ AI Agent, {burn_share} â†’ burned")

    return {"fee_total": fee, "agent_share": agent_share, "burn_share": burn_share, "source": source}

# â”€â”€â”€ Input Validation Helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def generate_thr_address(btc_address: str, timestamp: str = None) -> str:
    """
    Generate a deterministic THR address from BTC address.
    Format: THR + 40 hex characters
    """
    if timestamp is None:
        timestamp = str(int(time.time() * 1000))

    # Combine BTC address with timestamp for deterministic generation
    seed = f"{btc_address}:{timestamp}:thronos"
    # Double SHA256 for security
    hash1 = hashlib.sha256(seed.encode()).digest()
    hash2 = hashlib.sha256(hash1).hexdigest()

    # Take first 40 characters of the hex hash
    return f"THR{hash2[:40]}"

def validate_thr_address(address: str) -> bool:
    """
    Validate THR address format.
    Expected format: Starts with 'THR' followed by 40 hex characters.
    Example: THR1234567890abcdef1234567890abcdef12345678
    """
    if not address or not isinstance(address, str):
        return False

    # Remove whitespace
    address = address.strip()

    # Check format: THR + 40 hex chars
    if not address.startswith("THR"):
        return False

    hex_part = address[3:]
    if len(hex_part) != 40:
        return False

    # Check if hex_part contains only valid hex characters
    try:
        int(hex_part, 16)
        return True
    except ValueError:
        return False

def validate_amount(amount, min_amount=0.000001, max_amount=21000001) -> tuple[bool, str]:
    """
    Validate transaction amount.
    Returns: (is_valid, error_message)
    """
    try:
        amt = float(amount)
    except (ValueError, TypeError):
        return False, "Invalid amount format"

    if amt <= 0:
        return False, "Amount must be positive"

    if amt < min_amount:
        return False, f"Amount must be at least {min_amount} THR"

    if amt > max_amount:
        return False, f"Amount exceeds maximum ({max_amount} THR)"

    return True, ""

def validate_btc_address(address: str) -> bool:
    """
    Basic BTC address validation.
    Checks common formats: Legacy (1...), P2SH (3...), Bech32 (bc1...)
    """
    if not address or not isinstance(address, str):
        return False

    address = address.strip()

    # Legacy P2PKH (starts with 1)
    if address.startswith("1") and 26 <= len(address) <= 35:
        return True

    # --- Wallet required for Architect (THR payment) ---
    if not wallet:
        return jsonify(
            error="Wallet required. Architect charges in THR based on data volume.",
            status="no_wallet"
        ), 400

    # Load blueprint
    bp_path = os.path.join(DATA_DIR, "ai_blueprints", blueprint)
    if not os.path.exists(bp_path):
        # Fallback: try to find it in the list if passed as name only
        bp_dir = os.path.join(DATA_DIR, "ai_blueprints")
        found = False
        if os.path.exists(bp_dir):
            for f in os.listdir(bp_dir):
                if f == blueprint:
                    bp_path = os.path.join(bp_dir, f)
                    found = True
                    break
        if not found:
             return jsonify(error="Blueprint not found"), 404

    # Bech32 (starts with bc1)
    if address.startswith("bc1") and 42 <= len(address) <= 62:
        return True

    return False

# -------------------------------------------------------------------------
# Course registry helpers for Learnâ€‘toâ€‘Earn
#
# Courses are persisted in a simple JSON file under ``COURSES_FILE``.
# Each course is represented as a dictionary with the following keys:
#   id: unique identifier (UUID string)
#   title: humanâ€‘readable name
#   teacher: THR address of the instructor
#   price_thr: cost in THR tokens to enroll (float)
#   reward_l2e: L2E token reward for completion (float)
#   students: list of THR addresses currently enrolled
#   completed: list of THR addresses who have completed the course
#
# These helpers load and save the course list.

def load_courses():
    return load_json(COURSES_FILE, [])

def save_courses(courses):
    save_json(COURSES_FILE, courses)


    # --- Calculate THR cost based on data volume ---
    # Price: 0.001 THR per KB of generated code
    total_bytes = sum(f.get("size", 0) for f in (files or []))
    total_kb = total_bytes / 1024.0

    # Minimum charge: 0.1 THR, then 0.001 THR/KB
    thr_cost = max(0.1, round(total_kb * 0.001, 6))

    # --- Check THR balance ---
    ledger = load_json(LEDGER_FILE, {})
    user_balance = float(ledger.get(wallet, 0.0))

    if user_balance < thr_cost:
        return jsonify(
            error=f"Insufficient THR balance. Cost: {thr_cost} THR, Balance: {user_balance} THR",
            status="insufficient_funds",
            cost=thr_cost,
            balance=user_balance
        ), 402

    # --- Deduct THR and credit AI_WALLET_ADDRESS ---
    AI_WALLET = os.getenv("AI_WALLET_ADDRESS", "THR_AI_SERVICES_WALLET_00001")
    ledger[wallet] = round(user_balance - thr_cost, 6)
    ai_wallet_balance = float(ledger.get(AI_WALLET, 0.0))
    ledger[AI_WALLET] = round(ai_wallet_balance + thr_cost, 6)
    save_json(LEDGER_FILE, ledger)

    # --- Award T2E credits (inverse of THR payment!) ---
    # Philosophy: User pays THR, gets T2E credits in exchange
    # T2E credits increase with wallet's project count (multiplier)

    # Load wallet's project history
    t2e_history_file = os.path.join(DATA_DIR, "architect_t2e_history.json")
    t2e_history = load_json(t2e_history_file, {})

    wallet_history = t2e_history.get(wallet, {
        "projects_completed": 0,
        "total_t2e_earned": 0.0,
        "total_thr_spent": 0.0
    })

    # Calculate T2E multiplier based on projects completed
    projects_completed = wallet_history.get("projects_completed", 0)
    if projects_completed == 0:
        multiplier = 1.0
    elif projects_completed < 5:
        multiplier = 1.0 + (projects_completed * 0.2)  # 1.2, 1.4, 1.6, 1.8
    elif projects_completed < 10:
        multiplier = 2.0 + ((projects_completed - 5) * 0.2)  # 2.0-2.8
    else:
        multiplier = 3.0  # Cap at 3x for experienced users

    # Calculate T2E reward: base on data volume + multiplier
    base_t2e = round(total_kb * 0.01, 2)  # 0.01 T2E per KB
    total_t2e = round(base_t2e * multiplier, 2)

    # Award T2E to wallet (separate T2E balance tracking)
    t2e_balances_file = os.path.join(DATA_DIR, "t2e_balances.json")
    t2e_balances = load_json(t2e_balances_file, {})
    current_t2e = float(t2e_balances.get(wallet, 0.0))
    t2e_balances[wallet] = round(current_t2e + total_t2e, 6)
    save_json(t2e_balances_file, t2e_balances)

    # Update wallet history
    wallet_history["projects_completed"] = projects_completed + 1
    wallet_history["total_t2e_earned"] = round(wallet_history.get("total_t2e_earned", 0.0) + total_t2e, 6)
    wallet_history["total_thr_spent"] = round(wallet_history.get("total_thr_spent", 0.0) + thr_cost, 6)
    t2e_history[wallet] = wallet_history
    save_json(t2e_history_file, t2e_history)

    # --- Create blockchain transaction ---
    chain = load_json(CHAIN_FILE, [])
    tx = {
        "type": "architect_service",
        "from": wallet,
        "to": AI_WALLET,
        "amount": thr_cost,
        "fee": 0.0,
        "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
        "blueprint": blueprint,
        "files_count": len(files or []),
        "total_bytes": total_bytes,
        "session_id": session_id or "none"
    }
    chain.append(tx)
    save_json(CHAIN_FILE, chain)
    update_last_block(tx, is_block=False)

    print(f"ðŸ—ï¸  Architect: {wallet} â†’ {thr_cost} THR | +{total_t2e} T2E ({multiplier:.1f}x, {projects_completed + 1} projects)")

    return jsonify({
        "status": status,
        "quantum_key": quantum_key,
        "blueprint": blueprint,
        "response": cleaned,
        "files": [
            {
                "filename": f.get("filename"),
                "size": f.get("size")
            } for f in (files or [])
        ],
        "session_id": session_id,
        "cost_thr": thr_cost,
        "earned_t2e": total_t2e,
        "t2e_multiplier": round(multiplier, 2),
        "projects_completed": projects_completed + 1,
        "total_kb": round(total_kb, 2),
        "files_count": len(files or []),
        "redirect_to_chat": True  # Signal to redirect to chat.html for further development
    }), 200


def save_enrollments(enrollments):
    save_json(L2E_ENROLLMENTS_FILE, enrollments)


def load_enrollments():
    """Load L2E enrollments keyed by course_id then learner_id."""
    raw = load_json(L2E_ENROLLMENTS_FILE, {})
    return raw if isinstance(raw, dict) else {}


def load_live_sessions():
    """Load Learn2Earn live sessions keyed by course_id."""
    raw = load_json(L2E_LIVE_SESSIONS_FILE, {})
    return raw if isinstance(raw, dict) else {}


def save_live_sessions(sessions):
    save_json(L2E_LIVE_SESSIONS_FILE, sessions)


L2E_CERT_AUDIT_FILE = os.path.join(DATA_DIR, "l2e_certificate_audit.json")
L2E_REPORT_DELIVERIES_FILE = os.path.join(DATA_DIR, "l2e_report_deliveries.json")


def load_certificate_audit() -> dict:
    raw = load_json(L2E_CERT_AUDIT_FILE, {})
    return raw if isinstance(raw, dict) else {}


def save_certificate_audit(audit: dict):
    save_json(L2E_CERT_AUDIT_FILE, audit if isinstance(audit, dict) else {})


def load_report_deliveries() -> dict:
    raw = load_json(L2E_REPORT_DELIVERIES_FILE, {})
    return raw if isinstance(raw, dict) else {}


def save_report_deliveries(deliveries: dict):
    save_json(L2E_REPORT_DELIVERIES_FILE, deliveries if isinstance(deliveries, dict) else {})


def _is_http_url(value: str) -> bool:
    try:
        parsed = urlparse(value or "")
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)
    except Exception:
        return False


def _compute_reward_state(enrollment: dict | None) -> str:
    e = enrollment if isinstance(enrollment, dict) else {}
    if e.get("reward_rejected"):
        return "rejected"
    if e.get("reward_claimed"):
        return "claimed"
    if e.get("completed") and not e.get("reward_eligible"):
        return "completed_without_wallet"
    if e.get("completed") and e.get("reward_eligible"):
        return "claimable"
    if e.get("reward_eligible"):
        return "eligible"
    return "not_eligible"


def _get_thr_usd_estimate() -> float:
    try:
        return max(0.0, float(os.getenv("THR_USD_ESTIMATE", "1.0")))
    except Exception:
        return 1.0


def _to_fiat_mirror(price_thr: float) -> float:
    return round(max(0.0, float(price_thr or 0.0)) * _get_thr_usd_estimate(), 2)


def _refresh_enrollment_reward_flags(enrollment: dict, course: dict | None = None) -> dict:
    e = enrollment if isinstance(enrollment, dict) else {}
    c = course if isinstance(course, dict) else {}
    reward_policy = (e.get("reward_policy") or c.get("reward_policy") or "manual_claim").strip().lower()
    completion_status = "completed" if e.get("completed") else "not_completed"
    reward_eligibility = "eligible" if e.get("reward_eligible") else "not_eligible"
    reward_claimed_status = "claimed" if e.get("reward_claimed") else ("rejected" if e.get("reward_rejected") else "not_claimed")
    policy_allows_claim = False
    if reward_policy == "manual_claim":
        policy_allows_claim = True
    elif reward_policy in {"teacher_approval", "admin_approval"}:
        policy_allows_claim = bool(e.get("reward_policy_approved"))
        if not e.get("reward_policy_pending_note"):
            e["reward_policy_pending_note"] = f"{reward_policy} modeled but pending workflow implementation"
    reward_claimability = "claimable" if (
        completion_status == "completed"
        and reward_eligibility == "eligible"
        and reward_claimed_status == "not_claimed"
        and bool(e.get("student_thr"))
        and policy_allows_claim
    ) else "not_claimable"
    e["completion_status"] = completion_status
    e["reward_eligibility"] = reward_eligibility
    e["reward_claimability"] = reward_claimability
    e["reward_claimed_status"] = reward_claimed_status
    e["reward_policy"] = reward_policy
    e["reward_policy_allows_claim"] = policy_allows_claim
    e["reward_state"] = _compute_reward_state(e)
    return e


def _compute_certificate_status(enrollment: dict, course: dict | None = None) -> str:
    e = enrollment if isinstance(enrollment, dict) else {}
    c = course if isinstance(course, dict) else {}
    if not bool(c.get("certificate_enabled")):
        return "not_enabled"
    if e.get("certificate_rejected"):
        return "rejected"
    if e.get("issued_at") or e.get("certificate_id"):
        return "issued"
    if not e.get("certificate_eligibility"):
        return "not_enabled"

    approval_mode = (c.get("certificate_approval_mode") or "manual").strip().lower()
    if approval_mode in {"teacher_approval", "admin_approval"}:
        if e.get("certificate_approved"):
            return "issuable"
        return "pending_approval"
    return "issuable"


def _compute_certificate_lifecycle_state(enrollment: dict, course: dict | None = None) -> str:
    """
    Certificate lifecycle model (phase-2 skeleton), kept separate from reward/completion:
      - not_enabled
      - eligible
      - pending_approval
      - issuable
      - issued
      - rejected
    """
    e = enrollment if isinstance(enrollment, dict) else {}
    c = course if isinstance(course, dict) else {}
    if not bool(c.get("certificate_enabled")):
        return "not_enabled"
    if e.get("certificate_rejected"):
        return "rejected"
    if e.get("issued_at") or e.get("certificate_id"):
        return "issued"
    if not bool(e.get("certificate_eligibility")):
        return "not_enabled"

    approval_mode = (c.get("certificate_approval_mode") or "manual").strip().lower()
    if approval_mode in {"teacher_approval", "admin_approval"}:
        if not bool(e.get("certificate_approval_requested")):
            return "eligible"
        return "issuable" if bool(e.get("certificate_approved")) else "pending_approval"
    if bool(e.get("certificate_ready_for_issue")):
        return "issuable"
    return "eligible"


def _build_academic_result_state(enrollment: dict | None, course: dict | None = None) -> dict:
    """Build explicit, separated result states for academic/reward/certificate views."""
    e = enrollment if isinstance(enrollment, dict) else {}
    c = course if isinstance(course, dict) else {}
    passing_score = int(c.get("metadata", {}).get("quiz", {}).get("pass_score", c.get("pass_score", 80)) or 80)
    certificate_threshold = int(c.get("certificate_threshold_score", passing_score) or passing_score)
    quiz_score = e.get("quiz_score")
    pass_fail_status = e.get("pass_fail_status") or ("pass" if isinstance(quiz_score, (int, float)) and quiz_score >= passing_score else "fail" if isinstance(quiz_score, (int, float)) else "not_attempted")

    return {
        "score": {
            "quiz_score": quiz_score,
            "quiz_pass_threshold": passing_score,
            "certificate_threshold": certificate_threshold,
        },
        "states": {
            "completion_status": "completed" if bool(e.get("completed")) else "not_completed",
            "pass_fail_status": pass_fail_status,
            "certificate_eligibility": bool(e.get("certificate_eligibility")),
            "certificate_status": e.get("certificate_status") or _compute_certificate_status(e, c),
            "certificate_lifecycle_state": e.get("certificate_lifecycle_state") or _compute_certificate_lifecycle_state(e, c),
            "reward_eligibility": e.get("reward_eligibility") or ("eligible" if bool(e.get("reward_eligible")) else "not_eligible"),
            "reward_claimability": e.get("reward_claimability") or "not_claimable",
            "reward_state": e.get("reward_state") or _compute_reward_state(e),
        },
        "policies": {
            "reward_policy": (e.get("reward_policy") or c.get("reward_policy") or "manual_claim"),
            "certificate_approval_mode": (c.get("certificate_approval_mode") or "manual"),
        },
        "tenant": {
            "tenant_id": e.get("tenant_id") or c.get("tenant_id"),
            "institution_id": e.get("institution_id") or c.get("institution_id"),
            "issuer_identity": e.get("certificate_issuer_identity") or c.get("certificate_issuer_identity") or c.get("teacher"),
            "branding_name": c.get("tenant_branding_name"),
            "tenant_course_notes": c.get("tenant_course_notes") or "",
        }
    }


def _refresh_certificate_flags(enrollment: dict, course: dict | None = None) -> dict:
    e = enrollment if isinstance(enrollment, dict) else {}
    c = course if isinstance(course, dict) else {}
    e["certificate_template_name"] = e.get("certificate_template_name") or c.get("certificate_template_name")
    e["certificate_issuer_identity"] = e.get("certificate_issuer_identity") or c.get("certificate_issuer_identity") or c.get("teacher")
    e["tenant_id"] = e.get("tenant_id") or c.get("tenant_id")
    e["institution_id"] = e.get("institution_id") or c.get("institution_id")
    e["certificate_status"] = _compute_certificate_status(e, c)
    e["certificate_lifecycle_state"] = _compute_certificate_lifecycle_state(e, c)
    return e


def _validate_enrollment_payload(payload: dict) -> tuple[dict, str | None]:
    data = payload if isinstance(payload, dict) else {}
    payment_method = (data.get("payment_method") or "thr").strip().lower()
    student_thr = (data.get("student_thr") or "").strip()
    learner_id = (data.get("learner_id") or "").strip()
    auth_secret = (data.get("auth_secret") or "").strip()
    passphrase = (data.get("passphrase") or "").strip()
    stripe_pi = (data.get("stripe_payment_intent") or "").strip()

    if payment_method not in {"thr", "stripe"}:
        return {}, "Unsupported payment_method"
    if payment_method == "thr":
        if not student_thr:
            return {}, "student_thr required for THR payment"
        if not auth_secret:
            return {}, "auth_secret required for THR payment"
    if payment_method == "stripe" and not (student_thr or learner_id):
        return {}, "Provide learner_id or student_thr"
    if learner_id and len(learner_id) > 128:
        return {}, "learner_id too long"
    if student_thr and len(student_thr) > 128:
        return {}, "student_thr too long"
    if stripe_pi and not re.match(r"^pi_[A-Za-z0-9_]{6,}$", stripe_pi):
        return {}, "Invalid stripe_payment_intent format"

    return {
        "payment_method": payment_method,
        "student_thr": student_thr,
        "learner_id": learner_id,
        "auth_secret": auth_secret,
        "passphrase": passphrase,
        "stripe_payment_intent": stripe_pi,
    }, None


def _validate_live_session_payload(payload: dict, partial: bool = False) -> tuple[dict, str | None]:
    data = payload if isinstance(payload, dict) else {}

    normalized = {
        "title": (data.get("title") or "").strip(),
        "description": (data.get("description") or "").strip(),
        "date": (data.get("date") or "").strip(),
        "time": (data.get("time") or "").strip(),
        "timezone": (data.get("timezone") or "").strip() or "UTC",
        "duration": data.get("duration"),
        "max_seats": data.get("max_seats"),
        "access_type": (data.get("access_type") or "").strip().lower(),
        "stream_url": (data.get("stream_url") or "").strip(),
        "replay_url": (data.get("replay_url") or "").strip(),
        "reward_amount": data.get("reward_amount"),
        "invitees": data.get("invitees"),
    }

    required_fields = ["title", "date", "time", "stream_url", "access_type"]
    if not partial:
        for field in required_fields:
            if not normalized.get(field):
                return {}, f"Missing required field: {field}"

    if normalized["title"] and len(normalized["title"]) > 140:
        return {}, "title too long"
    if normalized["description"] and len(normalized["description"]) > 2000:
        return {}, "description too long"

    if normalized["date"]:
        try:
            datetime.datetime.strptime(normalized["date"], "%Y-%m-%d")
        except Exception:
            return {}, "Invalid date format (expected YYYY-MM-DD)"

    if normalized["time"] and not re.match(r"^\d{2}:\d{2}$", normalized["time"]):
        return {}, "Invalid time format (expected HH:MM)"

    if normalized["timezone"] and len(normalized["timezone"]) > 64:
        return {}, "timezone too long"

    if normalized.get("duration") is not None and str(normalized["duration"]).strip() != "":
        try:
            normalized["duration"] = int(normalized["duration"])
        except Exception:
            return {}, "duration must be an integer"
        if normalized["duration"] < 5 or normalized["duration"] > 720:
            return {}, "duration must be between 5 and 720 minutes"

    if normalized.get("max_seats") is not None and str(normalized["max_seats"]).strip() != "":
        try:
            normalized["max_seats"] = int(normalized["max_seats"])
        except Exception:
            return {}, "max_seats must be an integer"
        if normalized["max_seats"] < 0 or normalized["max_seats"] > 100000:
            return {}, "max_seats must be between 0 and 100000"

    if normalized["stream_url"] and not _is_http_url(normalized["stream_url"]):
        return {}, "Invalid stream_url"
    if normalized["replay_url"] and not _is_http_url(normalized["replay_url"]):
        return {}, "Invalid replay_url"

    if normalized.get("reward_amount") is not None and str(normalized["reward_amount"]).strip() != "":
        try:
            normalized["reward_amount"] = float(normalized["reward_amount"])
        except Exception:
            return {}, "reward_amount must be numeric"
        if normalized["reward_amount"] < 0:
            return {}, "reward_amount must be >= 0"
    else:
        normalized["reward_amount"] = 0.0

    allowed_access = {"public", "enrolled-only", "thr-wallet-only", "pledge-only", "invite-only"}
    if normalized["access_type"] and normalized["access_type"] not in allowed_access:
        return {}, "Invalid access_type"

    invitees = normalized.get("invitees")
    if invitees is None:
        normalized["invitees"] = []
    elif not isinstance(invitees, list):
        return {}, "invitees must be a list"
    else:
        normalized["invitees"] = [str(v).strip() for v in invitees if str(v).strip()]

    return normalized, None


def _is_live_session_access_allowed(access_type: str, enrollment: dict | None, learner_id: str, student_thr: str, invitees: list | None) -> tuple[bool, str | None]:
    if access_type == "public":
        return True, None
    if access_type == "invite-only":
        if learner_id in (invitees or []):
            return True, None
        return False, "Invite required"
    if not enrollment:
        return False, "Enrollment required"
    if access_type == "enrolled-only":
        return True, None
    if access_type == "thr-wallet-only":
        if enrollment.get("reward_eligible") and student_thr:
            return True, None
        return False, "THR wallet required"
    if access_type == "pledge-only":
        if enrollment.get("reward_eligible") and student_thr and has_pledge_access(student_thr):
            return True, None
        return False, "Pledge required"
    return False, "Unsupported access type"

# -------------------------------------------------------------------------
# Peer registry and broadcast helpers
#
# Thronos v3.7 introduces a rudimentary peerâ€‘toâ€‘peer network.  Each node
# maintains a list of known peers in ``peers.json``.  These helpers load and
# persist the peer list and provide simple broadcast functions for
# transactions and blocks.  Networking here is bestâ€‘effort: failed HTTP
# requests are silently ignored.  In future versions, failure handling and
# peer pruning could be added.

def load_peers() -> list:
    """Load the list of known peer URLs from ``PEERS_FILE``.  Returns an
    empty list if the file does not exist or is invalid."""
    return load_json(PEERS_FILE, [])


def save_peers(peers: list) -> None:
    """Persist the peer list to ``PEERS_FILE``."""
    # ensure unique entries while preserving order
    seen = set()
    unique = []
    for p in peers:
        if p and p not in seen:
            seen.add(p)
            unique.append(p)
    save_json(PEERS_FILE, unique)


def broadcast_tx(tx: dict) -> None:
    """Broadcast a single transaction to all known peers.  Uses a POST
    request to the peer's ``/api/v1/receive_tx`` endpoint.  Errors during
    broadcast are ignored."""
    peers = load_peers()
    for peer in peers:
        try:
            # ensure trailing slash is not duplicated
            url = peer.rstrip("/") + "/api/v1/receive_tx"
            requests.post(url, json=tx, timeout=2)
        except Exception:
            pass


def broadcast_block(block: dict) -> None:
    """Broadcast a mined block to all known peers.  Uses a POST
    request to the peer's ``/api/v1/receive_block`` endpoint.  Errors during
    broadcast are ignored."""
    peers = load_peers()
    for peer in peers:
        try:
            url = peer.rstrip("/") + "/api/v1/receive_block"
            requests.post(url, json=block, timeout=2)
        except Exception:
            pass

# --- AI Packs & Credits helpers ------------------------------------------------

AI_DEFAULT_PACKS = [
    {
        "code": "Q-100",
        "title": "Quantum Explorer 100",
        "description": "Î“Î¹Î± light Ï‡ÏÎ®ÏƒÎ·, tests ÎºÎ±Î¹ Î¼Î¹ÎºÏÎ¬ prompts.",
        "credits": 100,
        "price_thr": 5.0,
    },
    {
        "code": "Q-500",
        "title": "Researcher 500",
        "description": "Î£Ï„Î±Î¸ÎµÏÎ® ÎºÎ±Î¸Î·Î¼ÎµÏÎ¹Î½Î® Ï‡ÏÎ®ÏƒÎ· Ï„Î¿Ï… Quantum Chat.",
        "credits": 500,
        "price_thr": 20.0,
    },
    {
        "code": "Q-2000",
        "title": "Validator 2000",
        "description": "Î“Î¹Î± power-users, devs ÎºÎ±Î¹ validators Ï„Î¿Ï… Thronos.",
        "credits": 2000,
        "price_thr": 60.0,
    },
]

# Î ÏŒÏƒÎ± credits ÎºÎ±Î¯ÎµÎ¹ ÎºÎ¬Î¸Îµ AI Î¼Î®Î½Ï…Î¼Î±
AI_CREDIT_COST_PER_MSG = int(_strip_env_quotes(os.getenv("AI_CREDIT_COST_PER_MSG", "1")))


def _chat_credit_cost_for_model(model_id: str | None, prompt_text: str | None = None) -> int:
    """Stable per-model pricing for chat/voice requests."""
    mid = (model_id or "gpt-4.1-mini").strip().lower()
    cheap = {
        "gpt-4.1-mini",
        "claude-haiku-4-5-20251001",
        "claude-3-5-haiku-latest",
        "claude-3.5-haiku",
        "claude-3-haiku",
        "gemini-2.0-flash",
        "auto",
    }
    medium = {
        "gpt-4.1",
        "claude-sonnet-4-5-20250929",
        "claude-3-5-sonnet-latest",
        "claude-3.7-sonnet",
        "gemini-2.5-pro",
    }
    if mid in cheap:
        return 1
    if mid in medium:
        return 2
    return 3

def load_ai_packs():
    """Î”Î¹Î±Î²Î¬Î¶ÎµÎ¹ Ï„Î± Î´Î¹Î±Î¸Î­ÏƒÎ¹Î¼Î± packs Î±Ï€ÏŒ Î±ÏÏ‡ÎµÎ¯Î¿, Î±Î»Î»Î¹ÏŽÏ‚ ÎµÏ€Î¹ÏƒÏ„ÏÎ­Ï†ÎµÎ¹ Ï„Î± default."""
    data = load_json(AI_PACKS_FILE, None)
    if isinstance(data, list) and data:
        return data
    return AI_DEFAULT_PACKS


def save_ai_packs(packs):
    """Î‘Î½ Î¸ÎµÏ‚ ÎºÎ¬Ï€Î¿Î¹Î± ÏƒÏ„Î¹Î³Î¼Î® Î½Î± Î±Î»Î»Î¬Î¶ÎµÎ¹Ï‚ Î´Ï…Î½Î±Î¼Î¹ÎºÎ¬ Ï„Î± packs."""
    save_json(AI_PACKS_FILE, packs)


def load_ai_credits_ledger():
    return load_json(AI_CREDITS_LEDGER_FILE, [])


def save_ai_credits_ledger(entries):
    save_json(AI_CREDITS_LEDGER_FILE, entries)


def append_ai_credits_ledger(wallet: str, delta: int, reason: str, before: int, after: int, metadata: dict | None = None):
    try:
        ledger = load_ai_credits_ledger()
        if not isinstance(ledger, list):
            ledger = []
        entry = {
            "id": f"acl-{int(time.time()*1000)}-{secrets.token_hex(4)}",
            "wallet": wallet,
            "delta": int(delta or 0),
            "reason": (reason or "adjust").strip().lower(),
            "balance_before": int(before or 0),
            "balance_after": int(after or 0),
            "unit": "credits",
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            "metadata": metadata or {},
        }
        ledger.append(entry)
        save_ai_credits_ledger(ledger[-5000:])
    except Exception:
        logger.exception("[AI_CREDITS] failed to append ledger entry")


def load_ai_credits():
    """wallet -> ÏƒÏÎ½Î¿Î»Î¿ credits"""
    return load_json(AI_CREDITS_FILE, {})


def save_ai_credits(credits):
    save_json(AI_CREDITS_FILE, credits)


def get_ai_credits(wallet: str) -> int:
    wallet = (wallet or "").strip()
    if not wallet:
        return 0
    ledger_balance = get_ai_credits_from_ledger(wallet)
    if ledger_balance is not None:
        return max(0, int(ledger_balance))

    credits_map = load_ai_credits()
    try:
        val = int(credits_map.get(wallet, 0) or 0)
    except (TypeError, ValueError):
        val = 0
    return max(0, val)


def get_ai_credits_from_ledger(wallet: str) -> int | None:
    wallet = (wallet or "").strip()
    if not wallet:
        return None
    try:
        ledger = load_ai_credits_ledger()
    except Exception:
        return None
    if not isinstance(ledger, list):
        return None
    for entry in reversed(ledger):
        if not isinstance(entry, dict):
            continue
        if (entry.get("wallet") or "").strip() != wallet:
            continue
        if entry.get("balance_after") is not None:
            try:
                return max(0, int(entry.get("balance_after") or 0))
            except Exception:
                return 0
    return None


def _wallet_history_credits_fallback(wallet: str) -> int | None:
    """Best-effort fallback from wallet history summary fields."""
    try:
        history = _build_wallet_history(wallet, "", limit=1, cursor=0)
        summary = history.get("summary") if isinstance(history, dict) else {}
        if not isinstance(summary, dict):
            return None
        for key in ("ai_credits", "credits"):
            value = summary.get(key)
            if value is None:
                continue
            try:
                return max(0, int(value))
            except Exception:
                continue
    except Exception:
        return None
    return None


def get_available_ai_credits(wallet: str) -> int:
    """Master-side AI credits: ledger-first with summary/map fallback."""
    wallet = (wallet or "").strip()
    if not wallet:
        return 0
    if is_ai_core():
        return 0
    try:
        ledger_balance = get_ai_credits_from_ledger(wallet)
        if ledger_balance is not None:
            return max(0, int(ledger_balance))
    except Exception:
        logger.exception("[AI_CREDITS] failed ledger-based balance lookup")

    summary_balance = _wallet_history_credits_fallback(wallet)
    if summary_balance is not None:
        return summary_balance
    return max(0, get_ai_credits(wallet))


def add_ai_credits(wallet: str, delta: int, reason: str = "", metadata: dict | None = None) -> int:
    wallet = (wallet or "").strip()
    if not wallet:
        return 0
    with _AI_CREDITS_LOCK:
        credits_map = load_ai_credits()
        before = get_ai_credits(wallet)
        after = max(0, before + int(delta or 0))
        credits_map[wallet] = after
        save_ai_credits(credits_map)
    normalized_reason = (reason or "adjust").strip().lower()
    if normalized_reason == "chat_message":
        normalized_reason = "chat_usage"
    logger.info("[AI_CREDITS] wallet=%s op=%s cost=%s before=%s after=%s", wallet, normalized_reason, abs(int(delta or 0)), before, after)
    append_ai_credits_ledger(wallet, int(delta or 0), normalized_reason, before, after, metadata=metadata)
    return after


def require_ai_credits(wallet: str, cost: int) -> bool:
    wallet = (wallet or "").strip()
    if not wallet:
        return False
    return get_ai_credits(wallet) >= max(0, int(cost or 0))


def debit_ai_credits(
    wallet: str,
    cost: int | None = None,
    reason: str = "chat_message",
    *,
    delta: int | None = None,
    meta: dict | None = None,
    require: bool = False,
):
    """Debit/adjust AI credits with backward-compatible return style.

    Legacy callers (`cost`) receive `(ok, balance_after)`.
    New callers (`delta`) receive `balance_after` or `None` (when require=True and insufficient).
    """
    wallet = (wallet or "").strip()
    if not wallet:
        return (False, 0) if delta is None else None

    legacy_mode = delta is None
    if delta is None:
        amount = max(0, int(cost or 0))
        delta = -amount
    try:
        delta_i = int(delta or 0)
    except Exception:
        delta_i = 0

    before = get_available_ai_credits(wallet) if not is_ai_core() else get_ai_credits(wallet)
    after = max(0, before + delta_i)

    if require and (before + delta_i) < 0:
        logger.info("[AI_CREDITS] wallet=%s op=%s delta=%s before=%s after=%s", wallet, reason, delta_i, before, before)
        return (False, before) if legacy_mode else None

    with _AI_CREDITS_LOCK:
        credits_map = load_ai_credits()
        credits_map[wallet] = after
        save_ai_credits(credits_map)

    normalized_reason = (reason or "adjust").strip().lower()
    if normalized_reason == "chat_message":
        normalized_reason = "chat_usage"

    logger.info("[AI_CREDITS] wallet=%s op=%s delta=%s before=%s after=%s", wallet, normalized_reason, delta_i, before, after)
    append_ai_credits_ledger(wallet, delta_i, normalized_reason, before, after, metadata=meta)

    return (True, after) if legacy_mode else after


def _default_model_id():
    """Return the preferred default model id from the registry (or 'auto')."""

    try:
        default_model = get_default_model()
        return default_model.id if default_model else "auto"
    except Exception:
        return "auto"


def _normalized_ai_mode() -> str:
    raw_mode = (os.getenv("THRONOS_AI_MODE") or "all").lower()
    if raw_mode in ("", "router", "auto", "hybrid", "all", "proxy", "core"):
        return "all"
    if raw_mode == "openai_only":
        return "openai"
    return raw_mode


def _allowed_providers() -> set[str]:
    raw = os.getenv("THR_ALLOWED_PROVIDERS", "")
    if not raw.strip():
        # Auto-detect: allow every provider whose API key is configured
        allowed = {"offline"}
        if (os.getenv("OPENAI_API_KEY") or os.getenv("OPENAI_KEY") or "").strip():
            allowed.add("openai")
        if (os.getenv("ANTHROPIC_API_KEY") or "").strip():
            allowed.add("anthropic")
        if (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip():
            allowed.add("gemini")
        if (os.getenv("THR_THAI_ENABLED") or "").strip().lower() in ("1", "true", "yes"):
            allowed.add("thrai")
        if not allowed - {"offline"}:
            allowed.add("openai")
        return allowed
    return {p.strip().lower() for p in raw.split(",") if p.strip()}


def _is_provider_allowed(provider: str) -> bool:
    providers = _allowed_providers()
    key = (provider or "").strip().lower()
    mapping = {
        "openai": "openai",
        "anthropic": "anthropic",
        "gemini": "gemini",
        "google": "gemini",
        "local": "offline",
        "offline_corpus": "offline",
        "thrai": "thrai",
        "thronos": "thrai",
    }
    normalized = mapping.get(key, key)
    return normalized in providers


def _select_callable_model(model_id: str | None, session_type: str | None = None):
    """Return a callable model id (or error response) respecting mode/provider availability."""

    provider_status = get_provider_status()
    normalized_mode = _normalized_ai_mode()
    catalog = _build_ai_model_catalog()
    callable_ids = [m.get("id") for m in catalog if m.get("enabled") and m.get("id") not in {"auto"}]

    default_model_id = _default_model_id()
    if default_model_id not in callable_ids and callable_ids:
        default_model_id = callable_ids[0]

    requested_raw = (model_id or "").strip()
    requested = requested_raw or default_model_id or "auto"
    requested_aliases = {
        "claude-opus": "claude-opus-4-6",
        "claude-4-opus": "claude-opus-4-6",
        "claude-4.6-opus": "claude-opus-4-6",
        "claude-3.5-sonnet": "claude-sonnet-4-5-20250929",
        "claude-3.5-haiku": "claude-haiku-4-5-20251001",
        "claude-3-5-sonnet": "claude-3-5-sonnet-latest",
        "claude-3-5-haiku": "claude-3-5-haiku-latest",
        "claude-4.5-sonnet": "claude-sonnet-4-5-20250929",
        "claude-4.5-haiku": "claude-haiku-4-5-20251001",
    }
    requested = requested_aliases.get(requested, requested)
    catalog_by_id = {m.get("id"): m for m in catalog if isinstance(m, dict) and m.get("id")}

    if requested == "auto" and callable_ids:
        heuristic_order = [
            "gpt-4.1-mini",
            "o3-mini",
            "claude-sonnet-4-5-20250929",
            "claude-3-5-sonnet-latest",
            "gemini-2.0-flash",
            "gemini-2.5-pro",
            "offline_corpus",
            "thrai",
        ]
        for candidate in heuristic_order:
            cinfo = catalog_by_id.get(candidate) or {}
            if candidate in callable_ids and _is_provider_allowed(cinfo.get("provider") or ""):
                requested = candidate
                break

    fallback_notice = None

    hard_unavailable = {"o3", "gpt-o3", "o3-pro", "gpt-o3-preview"}
    if requested in hard_unavailable:
        error_payload = {
            "ok": False,
            "error": "model_unavailable",
            "status": "model_unavailable",
            "requested_model": requested,
            "reason": "model_not_available_or_preview",
            "models": catalog,
        }
        return None, fallback_notice, (jsonify(error_payload), 200)

    requested_info = catalog_by_id.get(requested) if requested and requested != "auto" else None
    if requested_info and not _is_provider_allowed(requested_info.get("provider") or ""):
        blocked_provider = requested_info.get("provider") or "unknown"
        error_payload = {
            "ok": False,
            "error": "provider_blocked_by_mode",
            "provider": blocked_provider,
            "model_id": requested,
            "reason": "THRONOS_AI_MODE policy",
            "allowed_providers": sorted(list(_allowed_providers())),
        }
        return None, fallback_notice, (jsonify(error_payload), 200)

    if requested not in callable_ids and requested != "auto":
        error_payload = {
            "ok": False,
            "error": "model_unavailable",
            "status": "model_unavailable",
            "requested_model": requested,
            "reason": "model_not_available_or_preview",
            "models": catalog,
        }
        return None, fallback_notice, (jsonify(error_payload), 200)

    if requested in {"offline_corpus", "thrai"} and requested in callable_ids:
        return requested, fallback_notice, None

    resolved = _resolve_model(requested, normalized_mode=normalized_mode, provider_status=provider_status) if requested else None
    if resolved:
        return resolved.id, fallback_notice, None

    for mid in callable_ids:
        info = catalog_by_id.get(mid) or {}
        if not _is_provider_allowed(info.get("provider") or ""):
            continue
        resolved = _resolve_model(mid, normalized_mode=normalized_mode, provider_status=provider_status)
        if resolved:
            notice = fallback_notice or f"Model '{requested or 'auto'}' not available; using {resolved.id}"
            return resolved.id, notice, None

    # Nothing callable: return JSON error without charging
    disabled_models = []
    provider_diagnostics = {}
    for provider, models in AI_MODEL_REGISTRY.items():
        pinfo = provider_status.get(provider, {}) if isinstance(provider_status, dict) else {}
        provider_diagnostics[provider] = {
            "configured": pinfo.get("configured"),
            "library_loaded": pinfo.get("library_loaded", True),
            "has_key": pinfo.get("has_key", pinfo.get("configured")),
            "key_sources_checked": pinfo.get("key_sources_checked") or pinfo.get("checked_env"),
        }
        if not pinfo.get("configured") or pinfo.get("library_loaded") is False:
            disabled_models.extend([m.id for m in models])

    missing_keys = [p for p, info in provider_status.items() if not info.get("configured")]
    error_payload = {
        "ok": False,
        "status": "model_not_available",
        "error": "no_available_model",
        "enabled_models": callable_ids,
        "node_role": "ai_core",
        "thronos_ai_mode": "core",
        "suggested_model": default_model_id,
        "providers": provider_status,
        "provider_diagnostics": provider_diagnostics,
        "requested_model": requested,
        "mode": normalized_mode,
        "missing_keys": missing_keys,
        "disabled_models": disabled_models,
        "resolved_model": None,
        "call_attempted": False,
        "session_type": (session_type or "unknown"),
    }
    return None, fallback_notice, (jsonify(error_payload), 200)


def _log_ai_call(meta: dict):
    """Structured AI call logging without secrets."""
    try:
        app.logger.info("ai_call_meta", extra={"ai_call": meta})
    except Exception:
        try:
            app.logger.info(f"ai_call_meta: {meta}")
        except Exception:
            pass

# ---------------------------------------------------------------------------
# Free usage counters
# ---------------------------------------------------------------------------
def load_ai_free_usage():
    """
    Load the free usage counters from disk.  The returned value is a
    dictionary mapping session identifiers to the number of demo messages
    already consumed.  If the file does not exist, an empty dictionary is
    returned.
    """
    return load_json(AI_FREE_USAGE_FILE, {})


def save_ai_free_usage(counters):
    """
    Persist the free usage counters back to disk.  Accepts a dict mapping
    session_id strings to integers.  The file is stored in JSON format.
    """
    save_json(AI_FREE_USAGE_FILE, counters)

def load_ai_sessions():

    """Load AI sessions list (robust to legacy formats)."""
    def _now():
        return datetime.utcnow().isoformat(timespec="seconds") + "Z"

    data = load_json(AI_SESSIONS_FILE, default=[])
    if isinstance(data, dict):
        if isinstance(data.get("sessions"), list):
            data = data["sessions"]
        else:
            merged = []
            for w, lst in data.items():
                if isinstance(lst, list):
                    for s in lst:
                        if isinstance(s, dict) and "wallet" not in s:
                            s = {**s, "wallet": w}
                        merged.append(s)
            data = merged

    if not isinstance(data, list):
        data = []

    out = []
    for s in data:
        if not isinstance(s, dict):
            continue
        sid = s.get("id") or s.get("session_id") or str(uuid.uuid4())
        wallet = (s.get("wallet") or s.get("thr_wallet") or "").strip()
        created = s.get("created_at") or s.get("created") or _now()
        updated = s.get("updated_at") or s.get("updated") or created
        meta = s.get("meta") if isinstance(s.get("meta"), dict) else {}
        selected_model_id = meta.get("selected_model_id") or s.get("selected_model_id") or _default_model_id()
        session_type = (meta.get("session_type") or s.get("session_type") or "chat").lower()
        if session_type not in {"chat", "architect", "codex", "train", "admin"}:
            session_type = "chat"
        billing_mode_locked = (meta.get("billing_mode_locked") or s.get("billing_mode_locked") or _session_billing_mode(session_type)).lower()
        meta["session_type"] = session_type
        meta["billing_mode_locked"] = billing_mode_locked
        out.append({
            "id": sid,
            "wallet": wallet,
            "title": s.get("title") or s.get("name") or "New Chat",
            "created_at": created,
            "updated_at": updated,
            "archived": bool(s.get("archived", False)),
            "model": s.get("model") or s.get("ai_model") or None,
            "message_count": int(s.get("message_count") or s.get("messages_count") or 0),
            "meta": meta,
            "selected_model_id": selected_model_id,
            "session_type": session_type,
            "billing_mode_locked": billing_mode_locked,
        })
    return out

def save_ai_sessions(sessions):

    # persist as a plain list for simplicity
    if not isinstance(sessions, list):
        sessions = []
    save_json(AI_SESSIONS_FILE, sessions)


def _session_billing_mode(session_type: str) -> str:
    chat_billing = (os.getenv("CHAT_BILLING_MODE") or "credits").strip().lower() or "credits"
    architect_billing = (os.getenv("ARCHITECT_BILLING_MODE") or "thr").strip().lower() or "thr"
    st = (session_type or "chat").strip().lower()
    if st == "admin":
        return "free"
    if st == "architect":
        return architect_billing
    if st == "train":
        return "none"
    if st == "codex":
        return chat_billing
    return chat_billing


def _load_billing_idempotency() -> dict:
    data = load_json(AI_SESSION_BILLING_FILE, {})
    return data if isinstance(data, dict) else {}


def _save_billing_idempotency(data: dict):
    save_json(AI_SESSION_BILLING_FILE, data if isinstance(data, dict) else {})


def _session_by_id(session_id: str) -> dict | None:
    if not session_id:
        return None
    for s in load_ai_sessions():
        if s.get("id") == session_id:
            return s
    return None


def _create_session_record(session_type: str, wallet: str = "", title: str | None = None, session_id: str | None = None) -> dict:
    st = (session_type or "chat").strip().lower()
    if st not in {"chat", "architect", "codex", "train", "admin"}:
        st = "chat"
    now = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    sid = (session_id or "").strip() or uuid.uuid4().hex
    billing_mode = _session_billing_mode(st)
    existing = _session_by_id(sid)
    if existing:
        return existing

    session = {
        "id": sid,
        "wallet": (wallet or "").strip(),
        "title": title or ("Admin Operator Session" if st == "admin" else ("Architect Session" if st == "architect" else ("Training Session" if st == "train" else "New Chat"))),
        "created_at": now,
        "updated_at": now,
        "archived": False,
        "model": None,
        "message_count": 0,
        "meta": {
            "session_type": st,
            "billing_mode_locked": billing_mode,
            "selected_model_id": _default_model_id(),
            "origin": "d3lfoi_admin" if st == "admin" else "user",
        },
        "selected_model_id": _default_model_id(),
        "session_type": st,
        "billing_mode_locked": billing_mode,
    }
    sessions = load_ai_sessions()
    sessions.append(session)
    save_ai_sessions(sessions)
    ensure_session_messages_file(sid)
    return session


def _session_messages_path(session_id: str) -> str:
    safe_id = str(session_id or "").replace("/", "_")
    return os.path.join(AI_SESSIONS_DIR, f"{safe_id}.json")


def ensure_session_messages_file(session_id: str):
    if not session_id:
        return
    path = _session_messages_path(session_id)
    os.makedirs(AI_SESSIONS_DIR, exist_ok=True)
    if not os.path.exists(path):
        save_json(path, [])


def _save_session_selected_model(session_id: str, selected_model_id: str):
    sessions = load_ai_sessions()
    updated = False
    for s in sessions:
        if s.get("id") == session_id:
            meta = s.get("meta") if isinstance(s.get("meta"), dict) else {}
            meta["selected_model_id"] = selected_model_id
            s["meta"] = meta
            s["selected_model_id"] = selected_model_id
            s["updated_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
            updated = True
            break
    if updated:
        save_ai_sessions(sessions)
    return updated


def _ensure_session_type(session_id: str, session_type: str):
    """Ensure a session carries the expected session_type, upgrading if needed.

    Allows type upgrades (e.g. chat â†’ architect) so architect/T2E sessions
    can continue from existing chat sessions and earn credits back.
    Returns True if session matches or was upgraded, False only on error.
    """
    if not session_id:
        return False
    sessions = load_ai_sessions()
    changed = False
    for s in sessions:
        if s.get("id") == session_id:
            meta = s.get("meta") if isinstance(s.get("meta"), dict) else {}
            current = (s.get("session_type") or meta.get("session_type") or "chat").lower()
            if current != session_type:
                # Upgrade the session type instead of rejecting
                logger.info(
                    "session_type_upgrade",
                    extra={"session_id": session_id, "from": current, "to": session_type},
                )
                meta["session_type"] = session_type
                meta["upgraded_from"] = current
                s["meta"] = meta
                s["session_type"] = session_type
                s["billing_mode_locked"] = _session_billing_mode(session_type)
                meta["billing_mode_locked"] = _session_billing_mode(session_type)
                s["updated_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
                changed = True
            elif meta.get("session_type") is None:
                meta["session_type"] = session_type
                s["meta"] = meta
                s["session_type"] = session_type
                s["updated_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
                changed = True
            break
    if changed:
        save_ai_sessions(sessions)
    return True


def _normalize_session_selected_model(session: dict):
    """Ensure a session carries a valid selected_model_id and persist if needed."""
    if not isinstance(session, dict):
        return _default_model_id(), False

    enabled_ids = set(list_enabled_model_ids())
    default_model_id = _default_model_id()
    meta = session.get("meta") if isinstance(session.get("meta"), dict) else {}
    selected = meta.get("selected_model_id") or session.get("selected_model_id") or default_model_id

    if selected not in enabled_ids:
        selected = default_model_id
        _save_session_selected_model(session.get("id"), selected)
        meta["selected_model_id"] = selected
        session["meta"] = meta
        session["selected_model_id"] = selected
        return selected, True

    session["selected_model_id"] = selected
    meta["selected_model_id"] = selected
    session["meta"] = meta
    return selected, False


def prune_empty_sessions():
    """
    Remove sessions whose message files are missing or empty.

    Returns a summary dict: {"deleted": N, "kept": M, "errors": [...]}
    """

    result = {"deleted": 0, "kept": 0, "errors": []}
    try:
        sessions = load_ai_sessions()
    except Exception as exc:  # pragma: no cover - defensive
        return {"deleted": 0, "kept": 0, "errors": [f"load failed: {exc}"]}

    pruned = []
    now = datetime.utcnow()
    stale_hours = 168
    for session in sessions:
        sid = session.get("id") or session.get("session_id")
        if not sid:
            result["errors"].append("session missing id; skipped")
            continue

        session_type = (session.get("session_type") or (session.get("meta") or {}).get("session_type") or "chat").lower()
        if session_type != "chat":
            pruned.append(session)
            continue

        path = _session_messages_path(sid)
        try:
            if not os.path.exists(path):
                updated_at = session.get("updated_at") or session.get("created_at")
                try:
                    ts = datetime.fromisoformat(updated_at.replace("Z", "+00:00")) if updated_at else None
                except Exception:
                    ts = None
                age_hours = (now - ts).total_seconds() / 3600 if ts else 0
                if age_hours > stale_hours:
                    result["deleted"] += 1
                    continue
                ensure_session_messages_file(sid)
                pruned.append(session)
                continue

            messages = load_json(path, [])
            if not messages:
                updated_at = session.get("updated_at") or session.get("created_at")
                try:
                    ts = datetime.fromisoformat(updated_at.replace("Z", "+00:00")) if updated_at else None
                except Exception:
                    ts = None
                age_hours = (now - ts).total_seconds() / 3600 if ts else 0
                if age_hours > stale_hours:
                    try:
                        os.remove(path)
                    except FileNotFoundError:
                        pass
                    result["deleted"] += 1
                    continue
                pruned.append(session)
                continue

            pruned.append(session)
        except Exception as exc:  # pragma: no cover - defensive
            result["errors"].append(f"{sid}: {exc}")
            pruned.append(session)

    result["kept"] = len(pruned)
    save_ai_sessions(pruned)
    return result


def load_session_messages(session_id: str) -> list:
    """
    Load messages for a session, sorted by timestamp.
    FIX 3: Migrates old messages without msg_id/timestamp.
    """
    if not session_id:
        return []
    path = _session_messages_path(session_id)
    messages = load_json(path, []) or []

    # FIX 3: Migration for old sessions without msg_id/ts
    needs_save = False
    for i, msg in enumerate(messages):
        # Add msg_id if missing
        if "msg_id" not in msg:
            msg["msg_id"] = f"msg_migrated_{i}_{secrets.token_hex(4)}"
            needs_save = True

        # Add timestamp if missing (use epoch for old messages)
        if "timestamp" not in msg or not msg["timestamp"]:
            msg["timestamp"] = "1970-01-01T00:00:00Z"
            needs_save = True

        # Ensure ts shorthand exists for compatibility
        if "ts" not in msg and "timestamp" in msg:
            msg["ts"] = msg["timestamp"]
            needs_save = True

    # Save if we migrated any messages
    if needs_save:
        save_session_messages(session_id, messages)

    messages.sort(key=lambda m: m.get("timestamp", ""))
    return messages


def session_messages_exists(session_id: str) -> bool:
    """Check if a transcript file exists for the given session id."""
    if not session_id:
        return False
    path = _session_messages_path(session_id)
    return os.path.exists(path)


def save_session_messages(session_id: str, messages: list):
    """Save messages for a session."""
    if not session_id:
        return
    ensure_session_messages_file(session_id)
    path = _session_messages_path(session_id)
    save_json(path, messages)


def remove_session_from_index(session_id: str, wallet: str | None = None):
    """Remove a session from the index, optionally scoped by wallet."""
    if not session_id:
        return
    sessions = load_ai_sessions()
    new_sessions = []
    for s in sessions:
        if s.get("id") != session_id:
            new_sessions.append(s)
            continue
        if wallet and s.get("wallet") != wallet:
            new_sessions.append(s)
    if len(new_sessions) != len(sessions):
        save_ai_sessions(new_sessions)


def append_session_transcript(session_id: str, prompt: str, response: str, files, timestamp: str):
    """Persist a conversation turn to the per-session transcript file."""
    if not session_id:
        return

    path = _session_messages_path(session_id)
    os.makedirs(AI_SESSIONS_DIR, exist_ok=True)
    transcript = load_json(path, [])

    if prompt:
        transcript.append({
            "role": "user",
            "content": prompt,
            "timestamp": timestamp,
            "session_id": session_id,
        })

    if response:
        entry = {
            "role": "assistant",
            "content": response,
            "timestamp": timestamp,
            "session_id": session_id,
        }
        if files:
            entry["files"] = files
        transcript.append(entry)

    transcript = transcript[-400:]
    save_json(path, transcript)


def ensure_session_exists(session_id: str, wallet: str | None, session_type: str | None = None) -> dict:
    """
    FIX 9: Return an existing session or recreate it on disk.
    Graceful degradation - returns empty dict on errors.
    """
    if not session_id:
        return {}

    try:
        sessions = load_ai_sessions()
        for s in sessions:
            if s.get("id") == session_id:
                existing_type = (s.get("session_type") or (s.get("meta") or {}).get("session_type") or "chat").lower()
                if session_type and existing_type != session_type:
                    # Upgrade session type (e.g. chat â†’ architect, architect â†’ t2e)
                    # instead of rejecting â€” this allows architect sessions to be
                    # properly tagged for T2E credit flow.
                    logger.info(
                        "session_type_upgrade",
                        extra={"session_id": session_id, "from": existing_type, "to": session_type},
                    )
                    s["session_type"] = session_type
                    meta = s.get("meta") if isinstance(s.get("meta"), dict) else {}
                    meta["session_type"] = session_type
                    meta["upgraded_from"] = existing_type
                    s["meta"] = meta
                    existing_type = session_type
                expected_billing = _session_billing_mode(existing_type)
                meta = s.get("meta") if isinstance(s.get("meta"), dict) else {}
                changed = False
                if (s.get("billing_mode_locked") or meta.get("billing_mode_locked")) != expected_billing:
                    s["billing_mode_locked"] = expected_billing
                    meta["billing_mode_locked"] = expected_billing
                    s["meta"] = meta
                    changed = True
                if changed:
                    s["updated_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
                    save_ai_sessions(sessions)
                ensure_session_messages_file(session_id)
                return s

        now = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        stype = (session_type or "chat").lower()
        recovered = {
            "id": session_id,
            "wallet": (wallet or "").strip(),
            "title": "Recovered Session",
            "created_at": now,
            "updated_at": now,
            "archived": False,
            "model": None,
            "message_count": 0,
            "meta": {"recovered": True, "session_type": stype, "billing_mode_locked": _session_billing_mode(stype)},
            "session_type": stype,
            "billing_mode_locked": _session_billing_mode(stype),
        }
        sessions.append(recovered)
        save_ai_sessions(sessions)
        ensure_session_messages_file(session_id)
        logger.info(f"Session recovered: {session_id} (wallet: {wallet})")
        return recovered
    except Exception as e:
        logger.error(f"Failed to ensure session {session_id}: {e}")
        return {}  # Graceful degradation


def generate_stable_session_key(wallet: str | None = None) -> str:
    """
    FIX 9: Generate stable session key.

    - If wallet provided: deterministic key based on wallet + timestamp (day)
    - If no wallet (guest): random UUID

    This ensures sessions are stable across requests for same wallet on same day.
    """
    if wallet:
        # Deterministic key: wallet + date (changes daily for privacy)
        from datetime import date
        today = date.today().isoformat()
        seed = f"{wallet}:{today}"
        # Use first 16 chars of sha256 hash
        import hashlib
        hash_hex = hashlib.sha256(seed.encode()).hexdigest()[:16]
        return f"session_{hash_hex}"
    else:
        # Guest mode: random UUID
        return str(uuid.uuid4())


def register_session(session_data: dict) -> bool:
    """
    FIX 9: Register/update a session in the canonical store.
    Wrapper around ensure_session_exists with graceful degradation.

    Args:
        session_data: {"session_id": str, "user_wallet": str | None, ...}

    Returns:
        bool: True if successful, False otherwise
    """
    try:
        session_id = session_data.get("session_id")
        if not session_id:
            return False

        wallet = session_data.get("user_wallet") or session_data.get("wallet")
        stype = session_data.get("session_type") or session_data.get("type") or "chat"
        ensure_session_exists(session_id, wallet, stype)
        return True
    except Exception as e:
        logger.error(f"Failed to register session: {e}")
        return False  # Graceful degradation


def attach_uploaded_files_to_session(session_id: str, wallet: str, files: list):
    """
    Link uploaded file metadata to a session, so the agent can see them.
    This only stores references (ids + names), not content.
    """
    wallet = (request.args.get("wallet") or "").strip()
    if not wallet:
        # Guest mode - return remaining free messages
        gid = get_or_set_guest_id()
        remaining = guest_remaining_free_messages(gid)
        resp = jsonify({"mode": "guest", "credits": remaining, "ai_credits": remaining, "max_free_messages": GUEST_MAX_FREE_MESSAGES})
        resp.set_cookie(GUEST_COOKIE_NAME, gid, max_age=GUEST_TTL_SECONDS, httponly=True, samesite="Lax")
        return resp, 200

def sha256d(data: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()

def target_to_bits(target: int) -> int:
    if target == 0:
        return 0
    target_hex = hex(target)[2:]
    if len(target_hex) % 2 != 0:
        target_hex = "0" + target_hex
    target_bytes = bytes.fromhex(target_hex)
    if target_bytes[0] >= 0x80:
        target_bytes = b"\\x00" + target_bytes
    exponent = len(target_bytes)
    coefficient = target_bytes[:3]
    if len(coefficient) < 3:
        coefficient = coefficient + b"\\x00" * (3 - len(coefficient))
    return (exponent << 24) | int.from_bytes(coefficient, "big")

def calculate_reward(height: int) -> float:
    """Calculate mining reward for a given block height using current halving parameters."""
    try:
        from mining_ecosystem_tokenomics import HALVING_INTERVAL, INITIAL_BLOCK_REWARD, EpochInfo
        return EpochInfo.get_reward_for_block(height)
    except (ImportError, Exception):
        # Fallback to hardcoded values if import fails
        HALVING_INTERVAL = 1_312_500
        INITIAL_BLOCK_REWARD = 8.0
        halvings = height // HALVING_INTERVAL
        if halvings > 33:  # Max 33 halvings before reward becomes negligible
            return 0.0
        return round(INITIAL_BLOCK_REWARD / (2 ** halvings), 6)

def recompute_height_offset_from_ledger():
    """
    Î”Î¹Î±Î²Î¬Î¶ÎµÎ¹ ledger + chain ÎºÎ±Î¹ Î²ÏÎ¯ÏƒÎºÎµÎ¹ Ï€ÏŒÏƒÎ± THR Î­Ï‡Î¿Ï…Î½ ÎµÎºÎ´Î¿Î¸ÎµÎ¯
    Î Î¡Î™Î Î±ÏÏ‡Î¯ÏƒÎ¿Ï…Î½ Î½Î± Î³ÏÎ¬Ï†Î¿Î½Ï„Î±Î¹ blocks ÏƒÏ„Î¿ phantom_tx_chain.json.

    Î¤Î¿ Î¼ÎµÏ„Î±Ï†ÏÎ¬Î¶ÎµÎ¹ ÏƒÎµ Î¹ÏƒÎ¿Î´ÏÎ½Î±Î¼Î¿ Î±ÏÎ¹Î¸Î¼ÏŒ blocks ÏƒÏÎ¼Ï†Ï‰Î½Î± Î¼Îµ
    Ï„Î¿ halving schedule (1.0, 0.5, 0.25, â€¦).
    """
    global HEIGHT_OFFSET

    ledger = load_json(LEDGER_FILE, {})
    chain  = load_json(CHAIN_FILE, [])

    # ÎŒÏƒÎ± blocks Ï…Ï€Î¬ÏÏ‡Î¿Ï…Î½ Î—Î”Î— ÏƒÏ„Î¿ chain
    blocks = [b for b in chain if isinstance(b, dict) and b.get("reward") is not None]
    minted_from_blocks = sum(float(b.get("reward", 0.0)) for b in blocks)

    # Î£Ï…Î½Î¿Î»Î¹ÎºÏŒ supply Î±Ï€ÏŒ ledger (Î¬Î¸ÏÎ¿Î¹ÏƒÎ¼Î± ÏŒÎ»Ï‰Î½ Ï„Ï‰Î½ Î´Î¹ÎµÏ…Î¸ÏÎ½ÏƒÎµÏ‰Î½)
    total_ledger = sum(float(v) for v in ledger.values())

    # ÎŒ,Ï„Î¹ Ï€ÎµÏÎ¹ÏƒÏƒÎµÏÎµÎ¹ Ï„Î¿ Î¸ÎµÏ‰ÏÎ¿ÏÎ¼Îµ "Ï€Î±Î»Î¹ÏŒ supply Ï‡Ï‰ÏÎ¯Ï‚ blocks"
    pre_mined = max(0.0, total_ledger - minted_from_blocks)

    if pre_mined <= 0:
        HEIGHT_OFFSET = 0
        logger.info("No pre-mined supply detected. HEIGHT_OFFSET = 0")
        return

    remaining = pre_mined
    h = 0
    # ÎœÎ­Ï‡ÏÎ¹ max ~13M blocks, Î´ÎµÎ½ Î¼Î±Ï‚ Î½Î¿Î¹Î¬Î¶ÎµÎ¹ Î±Ï€ÏŒÎ´Î¿ÏƒÎ·, ÎµÎ¯Î½Î±Î¹ startup-only
    while remaining > 0 and h < 13_000_000:  # Ceiling for 5-year halving intervals
        r = calculate_reward(h)
        if r <= 0:
            break
        remaining -= r
        h += 1

    HEIGHT_OFFSET = h
    logger.info(
        f"[SUPPLY] Pre-mined â‰ˆ {pre_mined:.6f} THR -> HEIGHT_OFFSET = {HEIGHT_OFFSET}"
    )


def compute_thr_supply_metrics(chain: list | None = None, pools: list | None = None) -> dict:
    """Compute THR supply metrics from chain events and pools."""
    if chain is None:
        chain = load_json(CHAIN_FILE, [])
    if pools is None:
        pools = load_pools()

    minted_from_blocks = sum(
        float(block.get("reward", 0.0))
        for block in chain
        if isinstance(block, dict) and block.get("reward") is not None
    )
    minted_from_admin = 0.0
    burned_from_fees = 0.0
    burned_from_events = 0.0

    for tx in chain:
        if not isinstance(tx, dict) or tx.get("reward") is not None:
            continue
        tx_type = (tx.get("type") or "").lower()
        if tx_type in {"mint", "coinbase", "reward"}:
            minted_from_admin += float(tx.get("amount", 0.0) or 0.0)
        burned_from_fees += float(tx.get("fee_burned", 0.0) or tx.get("fee", 0.0) or 0.0)
        if tx_type in {"burn", "thr_burn"}:
            burned_from_events += float(tx.get("amount", 0.0) or 0.0)
        burned_from_events += float(tx.get("burn_amount", 0.0) or tx.get("burned_thr", 0.0) or 0.0)

    burned_from_blocks = sum(
        float((block.get("reward_split") or {}).get("burn", block.get("pool_fee", 0.0)) or 0.0)
        for block in chain
        if isinstance(block, dict) and block.get("reward") is not None
    )

    minted_total_thr = minted_from_blocks + minted_from_admin
    burned_total_thr = burned_from_blocks + burned_from_fees + burned_from_events
    total_supply_thr = max(round(minted_total_thr - burned_total_thr, 6), 0.0)

    locked_in_pools_thr = 0.0
    for pool in pools:
        if not isinstance(pool, dict):
            continue
        token_a = (pool.get("token_a") or "").upper()
        token_b = (pool.get("token_b") or "").upper()
        reserves_a = float(pool.get("reserves_a", 0.0) or 0.0)
        reserves_b = float(pool.get("reserves_b", 0.0) or 0.0)
        if token_a == "THR":
            locked_in_pools_thr += reserves_a
        if token_b == "THR":
            locked_in_pools_thr += reserves_b

    other_locked = 0.0
    circulating_supply_thr = round(total_supply_thr - locked_in_pools_thr - other_locked, 6)

    return {
        "minted_total_thr": round(minted_total_thr, 6),
        "burned_total_thr": round(burned_total_thr, 6),
        "total_supply_thr": total_supply_thr,
        "locked_in_pools_thr": round(locked_in_pools_thr, 6),
        "circulating_supply_thr": circulating_supply_thr,
    }


def update_last_block(entry, is_block=True):
    """
    Î“ÏÎ¬Ï†ÎµÎ¹ last_block.json Î±Î»Î»Î¬ Ï€Î»Î­Î¿Î½ ÎºÏÎ±Ï„Î¬ ÎºÎ±Î¹:
    - block_count (Î¼Îµ offset)
    - total_supply (Î¬Î¸ÏÎ¿Î¹ÏƒÎ¼Î± ledger)
    ÏŽÏƒÏ„Îµ Î· Î±ÏÏ‡Î¹ÎºÎ® ÏƒÎµÎ»Î¯Î´Î± Î½Î± Î¾Î­ÏÎµÎ¹ Î ÎŸÎ£Î‘ block ÎºÎ±Î¹ Î ÎŸÎ£ÎŸ supply Î­Ï‡Î¿Ï…Î¼Îµ.
    """
    chain  = load_json(CHAIN_FILE, [])
    blocks = [b for b in chain if isinstance(b, dict) and b.get("reward") is not None]
    block_count = HEIGHT_OFFSET + len(blocks)

    supply_metrics = compute_thr_supply_metrics(chain=chain)
    total_supply = supply_metrics["total_supply_thr"]

    # Build the summary for the last block or transaction.  When
    # ``is_block`` is False (e.g. for a transaction update), we want to
    # preserve the existing block height and hash in last_block.json.  This
    # prevents the viewer/home page from incorrectly showing the last
    # transaction as the latest block.  Only ``block_count`` and
    # ``total_supply`` should be updated in that case.
    summary = {
        "height":     entry.get("height"),
        "block_hash": entry.get("block_hash") or entry.get("tx_id"),
        "timestamp":  entry.get("timestamp"),
        "thr_address": entry.get("thr_address"),
        "type": "block" if is_block else entry.get("type", "transfer"),
        "block_count": block_count,
        "total_supply": total_supply,
    }
    if not is_block:
        # Preserve the latest block information when updating due to
        # transactions or other non-block events.
        existing = load_json(LAST_BLOCK_FILE, {})
        if existing:
            summary["height"] = existing.get("height")
            summary["block_hash"] = existing.get("block_hash")
            summary["timestamp"] = existing.get("timestamp")
            summary["thr_address"] = existing.get("thr_address")
    save_json(LAST_BLOCK_FILE, summary)
    LAST_BLOCK_SNAPSHOT.clear()
    LAST_BLOCK_SNAPSHOT.update(summary)
    set_chain_meta(
        summary.get("height"),
        summary.get("block_hash"),
        summary,
    )
    LAST_HASH_CACHE.update({
        "ts": time.time(),
        "data": {
            "last_hash": summary.get("block_hash") or "0" * 64,
            "height": summary.get("height") if summary.get("height") is not None else -1,
            "timestamp": summary.get("timestamp"),
        },
    })


def get_last_block_snapshot() -> dict:
    if LAST_BLOCK_SNAPSHOT:
        return LAST_BLOCK_SNAPSHOT
    snapshot = load_json(LAST_BLOCK_FILE, {})
    if not isinstance(snapshot, dict):
        snapshot = {}
    if not snapshot or (snapshot.get("block_hash") is None and snapshot.get("height") is None):
        try:
            snapshot = _rebuild_index_from_chain()
        except Exception as exc:
            logger.error("Failed to rebuild last block snapshot: %s", exc)
    if isinstance(snapshot, dict):
        LAST_BLOCK_SNAPSHOT.update(snapshot)
        set_chain_meta(
            snapshot.get("height"),
            snapshot.get("block_hash") or snapshot.get("last_hash"),
            snapshot,
        )
    return LAST_BLOCK_SNAPSHOT

def verify_btc_payment(btc_address, min_amount=MIN_AMOUNT, require_confirmation=False):
    """Verify if a BTC address has sent payment to the vault.

    Args:
        btc_address: Source BTC address
        min_amount: Minimum BTC amount required
        require_confirmation: If True, require at least 1 confirmation

    Returns:
        (paid: bool, txns: list of transactions)
    """
    max_retries = 3
    retry_delay = 1

    for attempt in range(max_retries):
        try:
            txns = get_btc_txns(btc_address, BTC_RECEIVER)
            valid_txns = []

            for tx in txns:
                if tx.get("to") == BTC_RECEIVER and tx.get("amount_btc", 0) >= min_amount:
                    # Check confirmation requirement
                    confirmations = tx.get("confirmations", 0)
                    if require_confirmation and confirmations < 1:
                        logger.debug(f"Tx {tx.get('txid')} has {confirmations} confirmations, skipping")
                        continue
                    valid_txns.append(tx)

            if valid_txns or attempt == max_retries - 1:
                # Return if we found valid transactions or this is the last attempt
                paid = len(valid_txns) > 0
                return paid, txns

            # Retry if no transactions found (might be indexing lag)
            if attempt < max_retries - 1:
                logger.debug(f"No payment found for {btc_address}, retrying in {retry_delay}s...")
                time.sleep(retry_delay)
                retry_delay *= 2

        except Exception as e:
            logger.warning(f"Error verifying payment (attempt {attempt + 1}/{max_retries}): {e}")
            if attempt < max_retries - 1:
                time.sleep(retry_delay)
                retry_delay *= 2
            elif attempt == max_retries - 1:
                logger.error(f"Failed to verify payment after {max_retries} attempts")

    return False, []

def _retarget_load_state():
    """Load persisted retarget state from disk. Returns (num_complete_windows, target) or (0, None)."""
    try:
        import json as _json
        with open(_MINING_TARGET_STATE_FILE, "r") as _f:
            _s = _json.load(_f)
        _nw = int(_s.get("num_complete_windows", 0))
        _th = _s.get("target_hex", "")
        if _nw > 0 and _th and str(_th).startswith("0x"):
            _t = int(_th, 16)
            if MIN_TARGET <= _t <= INITIAL_TARGET:
                return _nw, _t
    except FileNotFoundError:
        pass
    except Exception as _e:
        logger.error(f"retarget state load error: {_e}")
    return 0, None


def _retarget_save_state(num_complete_windows: int, target: int) -> None:
    """Persist retarget state so cold restarts can resume without a genesis walk."""
    try:
        import json as _json
        os.makedirs(os.path.dirname(_MINING_TARGET_STATE_FILE), exist_ok=True)
        with open(_MINING_TARGET_STATE_FILE, "w") as _f:
            _json.dump({"num_complete_windows": num_complete_windows, "target_hex": hex(target)}, _f)
    except Exception as _e:
        logger.error(f"retarget state save error: {_e}")


def _retarget_apply_one_window(base_target: int, start_block: dict, end_block: dict) -> int:
    """Apply one retarget window to base_target. Returns clamped new target (never < MIN_TARGET)."""
    try:
        t_fmt = "%Y-%m-%d %H:%M:%S UTC"
        t_end = datetime.strptime(end_block["timestamp"], t_fmt).timestamp()
        t_sta = datetime.strptime(start_block["timestamp"], t_fmt).timestamp()
    except Exception as e:
        logger.error(f"Retarget timestamp parse error: {e}")
        return base_target
    actual   = max(1, t_end - t_sta)
    expected = RETARGET_INTERVAL * TARGET_BLOCK_TIME
    ratio    = max(0.25, min(4.0, actual / expected))
    raw      = int(base_target * ratio)
    return max(MIN_TARGET, min(INITIAL_TARGET, raw))


def get_mining_target() -> int:
    """
    Return the current mining target, clamped to [MIN_TARGET, INITIAL_TARGET].

    Strategy (safest for long-running chains with thousands of fast windows):
    1. In-memory cache hit   â†’ O(1) return (most common path).
    2. Persistence file      â†’ cold-start resume without genesis walk.
    3. Last-window bootstrap â†’ if no state at all, apply the single most-recent
                               completed window from INITIAL_TARGET. This avoids
                               cumulative underflow from compounding thousands of
                               fast windows that were historically mined at base
                               difficulty (before retarget was active).
    4. Incremental update    â†’ each new completed window advances the cached state
                               by exactly one step.
    5. Zero guard            â†’ final return is always â‰¥ MIN_TARGET.
    """
    global _MINING_TARGET_CACHE
    blocks = get_reward_blocks()
    n      = len(blocks)
    if n < RETARGET_INTERVAL:
        return INITIAL_TARGET

    num_complete = n // RETARGET_INTERVAL
    prev_windows = _MINING_TARGET_CACHE.get("num_complete_windows", 0)
    cached_tgt   = _MINING_TARGET_CACHE.get("target")

    # â”€â”€ 1. In-memory cache hit â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    if num_complete == prev_windows and cached_tgt is not None:
        return max(MIN_TARGET, cached_tgt)

    # â”€â”€ 2. Cold start: try persistence file â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    if prev_windows == 0 or cached_tgt is None:
        file_windows, file_target = _retarget_load_state()
        if file_target is not None and file_windows > 0:
            prev_windows = file_windows
            cached_tgt   = file_target
            _MINING_TARGET_CACHE.update({"num_complete_windows": file_windows, "target": file_target})
            # File is already current â€” no new windows to process
            if num_complete == prev_windows:
                return cached_tgt

    # â”€â”€ 3. Last-window bootstrap: no persisted state exists â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    if prev_windows == 0 or cached_tgt is None:
        # Apply ONLY the most-recent completed window from INITIAL_TARGET.
        # This prevents cumulative underflow from walking thousands of historical
        # windows that were all mined at base difficulty.
        last_w = num_complete - 1
        start_b = blocks[last_w * RETARGET_INTERVAL]
        end_b   = blocks[(last_w + 1) * RETARGET_INTERVAL - 1]
        new_target = _retarget_apply_one_window(INITIAL_TARGET, start_b, end_b)
        target_source_tag = "last_window_bootstrap"
    else:
        # â”€â”€ 4. Incremental update: advance from cached state â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        new_target = cached_tgt
        for i in range(prev_windows, num_complete):
            start_b = blocks[i * RETARGET_INTERVAL]
            end_b   = blocks[(i + 1) * RETARGET_INTERVAL - 1]
            new_target = _retarget_apply_one_window(new_target, start_b, end_b)
        target_source_tag = "incremental"

    # â”€â”€ 5. Final zero guard â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    if new_target <= 0 or new_target > INITIAL_TARGET:
        logger.warning(
            f"get_mining_target: out-of-bounds result {new_target!r} "
            f"(source={target_source_tag}), falling back to INITIAL_TARGET"
        )
        new_target = INITIAL_TARGET

    _MINING_TARGET_CACHE.update({"num_complete_windows": num_complete, "target": new_target})
    _retarget_save_state(num_complete, new_target)
    return new_target


# â”€â”€â”€ AI FILE / CORPUS HELPERS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def extract_ai_files_from_text(full_text: str):
    """
    Î¨Î¬Ï‡Î½ÎµÎ¹ Î³Î¹Î± blocks Ï„ÏÏ€Î¿Ï…:
      [[FILE:filename.ext]]
      ...Ï€ÎµÏÎ¹ÎµÏ‡ÏŒÎ¼ÎµÎ½Î¿...
      [[/FILE]]
    Î“ÏÎ¬Ï†ÎµÎ¹ Ï„Î± Î±ÏÏ‡ÎµÎ¯Î± ÏƒÏ„Î¿ AI_FILES_DIR ÎºÎ±Î¹ ÎµÏ€Î¹ÏƒÏ„ÏÎ­Ï†ÎµÎ¹:
      files: list[ {filename, path, size} ]
      cleaned_text: text Ï‡Ï‰ÏÎ¯Ï‚ Ï„Î± raw blocks.
    """
    files = []
    cleaned_parts = []
    i = 0
    while True:
        start = full_text.find("[[FILE:", i)
        if start == -1:
            cleaned_parts.append(full_text[i:])
            break

        # ÏŒ,Ï„Î¹ Ï…Ï€Î¬ÏÏ‡ÎµÎ¹ Ï€ÏÎ¹Î½ Ï„Î¿ block
        cleaned_parts.append(full_text[i:start])

        end_name = full_text.find("]]", start)
        if end_name == -1:
            # Î´ÎµÎ½ ÎºÎ»ÎµÎ¯Î½ÎµÎ¹ ÏƒÏ‰ÏƒÏ„Î¬, ÎºÏÎ±Ï„Î¬Î¼Îµ ÏŒÎ»Î¿ Ï„Î¿ Ï…Ï€ÏŒÎ»Î¿Î¹Ï€Î¿
            cleaned_parts.append(full_text[start:])
            break

        filename = full_text[start + len("[[FILE:"):end_name].strip()
        end_block = full_text.find("[[/FILE]]", end_name)
        if end_block == -1:
            cleaned_parts.append(full_text[start:])
            break

        content = full_text[end_name + 2:end_block]

        # Î±ÏƒÏ†Î±Î»Î­Ï‚ ÏŒÎ½Î¿Î¼Î± Î±ÏÏ‡ÎµÎ¯Î¿Ï…
        safe_name = filename.replace("..", "_").replace("/", "_").replace("\\", "_")
        file_path = os.path.join(AI_FILES_DIR, safe_name)
        try:
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(content.strip())
            size = len(content.encode("utf-8"))
            files.append({
                "filename": safe_name,
                "path": file_path,
                "size": size,
            })
            cleaned_parts.append(f"\\n[AI file generated: {safe_name}]\\n")
        except Exception as e:
            print("AI file write error:", e)
            cleaned_parts.append(f"\\n[AI file error: {safe_name}]\\n")

        i = end_block + len("[[/FILE]]")

    cleaned_text = "".join(cleaned_parts).strip()
    return files, cleaned_text


@app.route("/api/ai/generated/<filename>", methods=["GET"])
def api_ai_generated_file(filename):
    """
    Download ÎµÎ½ÏŒÏ‚ AI-generated Î±ÏÏ‡ÎµÎ¯Î¿Ï… Î±Ï€ÏŒ Ï„Î¿ AI_FILES_DIR.
    Î§ÏÎ·ÏƒÎ¹Î¼Î¿Ï€Î¿Î¹ÎµÎ¯Ï„Î±Î¹ Î±Ï€ÏŒ /chat ÎºÎ±Î¹ /architect Î³Î¹Î± Ï„Î± [[FILE:...]].
    """
    safe_name = filename.replace("..", "_").replace("/", "_").replace("\\", "_")
    path = os.path.join(AI_FILES_DIR, safe_name)
    if not os.path.exists(path):
        return jsonify({"ok": False, "error": "file not found"}), 404

    mime, _ = mimetypes.guess_type(safe_name)
    return send_file(
        path,
        as_attachment=True,
        download_name=safe_name,
        mimetype=mime or "application/octet-stream",
    )




def _load_offline_corpus_entries() -> list:
    raw = load_json(AI_CORPUS_FILE, {"conversations": []})
    if isinstance(raw, dict):
        conv = raw.get("conversations")
        return conv if isinstance(conv, list) else []
    if isinstance(raw, list):
        return raw
    return []


def _save_offline_corpus_entries(entries: list) -> None:
    save_json(AI_CORPUS_FILE, {"conversations": entries if isinstance(entries, list) else []})

def enqueue_offline_corpus(wallet: str, prompt: str, response: str, files, session_id: str | None = None):
    """
    Î•Î»Î±Ï†ÏÏ offline corpus Î³Î¹Î± Whisper / training + sessions.
    ÎšÏÎ±Ï„Î¬Î¼Îµ ÎºÎ±Î¹ session_id ÏŽÏƒÏ„Îµ Î½Î± Ï‡Ï‰ÏÎ¯Î¶Î¿Î½Ï„Î±Î¹ Î¿Î¹ ÏƒÏ…Î½Î¿Î¼Î¹Î»Î¯ÎµÏ‚ Ï„ÏÏ€Î¿Ï… ChatGPT.
    """
    sid = session_id or "default"

    ts = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    entry = {
        "timestamp": ts,
        "wallet": wallet or "",
        "prompt": prompt,
        "response": response,
        "files": [f.get("filename") for f in files] if files else [],
        "session_id": sid,
    }

    raw_corpus = load_json(AI_CORPUS_FILE, [])
    if isinstance(raw_corpus, dict):
        corpus = raw_corpus.get("conversations") if isinstance(raw_corpus.get("conversations"), list) else []
    elif isinstance(raw_corpus, list):
        corpus = raw_corpus
    else:
        corpus = []
    corpus.append(entry)
    corpus = corpus[-1000:]
    if isinstance(raw_corpus, dict):
        raw_corpus["conversations"] = corpus
        save_json(AI_CORPUS_FILE, raw_corpus)
    else:
        save_json(AI_CORPUS_FILE, corpus)
    append_session_transcript(sid, prompt, response, files, ts)

    # update / create session meta
    if wallet:
        sessions = load_ai_sessions()
        found = None
        for s in sessions:
            if s.get("wallet") == wallet and s.get("id") == sid:
                found = s
                break

        if not found:
            title_src = prompt.strip() or "ÎÎ­Î± ÏƒÏ…Î½Î¿Î¼Î¹Î»Î¯Î±"
            title = (title_src.replace("\\n", " ")[:80]).strip()
            found = {
                "id": sid,
                "wallet": wallet,
                "title": title or "ÎÎ­Î± ÏƒÏ…Î½Î¿Î¼Î¹Î»Î¯Î±",
                "created_at": ts,
                "updated_at": ts,
            }
            sessions.append(found)
        else:
            found["updated_at"] = ts

        save_ai_sessions(sessions)


# â”€â”€â”€ VIEWER HELPERS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def get_blocks_for_viewer():
    chain = load_json(CHAIN_FILE, [])

    # Pre-index transactions by height for O(1) lookup instead of O(n) per block
    _TX_TYPES = frozenset((
        "transfer",
        "coinbase",
        "service_payment",
        "ai_knowledge",
        "token_transfer",
        "token_create",
        "token_mint",
        "token_burn",
        "swap",
        "bridge",
        "ai_credits",
        "mail_attestation",
        "referral_earning",
        "l2e",
        "iot",
        "autopilot",
    ))
    txs_by_height = {}
    raw_blocks = []
    for entry in chain:
        if not isinstance(entry, dict):
            continue
        if entry.get("reward") is not None:
            raw_blocks.append(entry)
        elif entry.get("type") in _TX_TYPES and entry.get("height") is not None:
            h = entry["height"]
            txs_by_height.setdefault(h, []).append(entry)

    blocks = []
    for b in raw_blocks:
        height = b.get("height")
        if height is None:
            height = len(blocks)
        block_txs = txs_by_height.get(height, [])

        # Always use current schedule (calculate_reward + 80/10/5/5 split) for display.
        # Old blocks stored with pre-upgrade rewards (e.g. 1.0 THR / 90-10 split) are
        # rendered with the post-upgrade schedule so the explorer reflects current economics.
        try:
            scheduled_reward = calculate_reward(int(height))
        except Exception:
            scheduled_reward = 8.0  # Phase C5 initial reward

        stored_reward = float(b.get("reward", 0.0) or 0.0)
        rsplit = b.get("reward_split") or {}
        stored_split_total = (
            float(rsplit.get("miner", 0.0))
            + float(rsplit.get("ai", 0.0))
            + float(rsplit.get("burn", 0.0))
            + float(rsplit.get("full_nodes", 0.0))
            + float(rsplit.get("ecosystem", 0.0))
        ) if rsplit else 0.0

        # Trust stored values only if they match the current schedule (post-upgrade blocks).
        # Otherwise (pre-upgrade / corrupt data) regenerate from calculate_reward(height).
        if rsplit and abs(stored_split_total - scheduled_reward) < 0.001:
            total_reward = stored_split_total
            reward_to_miner = float(rsplit.get("miner", 0.0))
            reward_to_ai = float(rsplit.get("ai", 0.0))
            burn_from_split = (
                float(rsplit.get("burn", 0.0))
                + float(rsplit.get("full_nodes", 0.0))
                + float(rsplit.get("ecosystem", 0.0))
            )
        elif stored_reward > 0 and abs(stored_reward - scheduled_reward) < 0.001:
            # Stored total matches schedule but no split info â€” derive 80/10/5/5
            total_reward = stored_reward
            reward_to_miner = total_reward * 0.80
            reward_to_ai = total_reward * 0.10
            burn_from_split = total_reward * 0.10  # 5% full_nodes + 5% ecosystem
        else:
            # Pre-upgrade or corrupt block â€” render with current schedule
            total_reward = scheduled_reward
            reward_to_miner = total_reward * 0.80
            reward_to_ai = total_reward * 0.10
            burn_from_split = total_reward * 0.10

        fees_from_txs = sum(float(tx.get("fee_burned", 0.0) or tx.get("fee", 0.0)) for tx in block_txs)

        miner_address = b.get("thr_address") or b.get("miner_address") or ""
        if not miner_address and block_txs:
            for tx in block_txs:
                if tx.get("type") in ("coinbase", "mining_reward"):
                    miner_address = tx.get("to") or tx.get("thr_address") or ""
                    break

        blocks.append({
            "index": height,
            "hash": b.get("block_hash", ""),
            "thr_address": miner_address,
            "fee_burned": round(burn_from_split + fees_from_txs, 6),
            "reward_to_miner": round(reward_to_miner, 6),
            "reward_to_ai": round(reward_to_ai, 6),
            "reward": round(total_reward, 6),
            "is_stratum": bool(b.get("is_stratum")),
            "nonce": b.get("nonce", "-"),
            "transactions": block_txs,
            "timestamp": b.get("timestamp", "")
        })

    # PR-3: Dedupe blocks by hash before returning (keep last occurrence)
    seen_hashes = {}
    deduped = []
    for b in blocks:
        h = b.get("hash")
        if h:
            seen_hashes[h] = b  # Overwrites earlier duplicates
        else:
            deduped.append(b)  # Keep blocks without hash

    # Add deduplicated blocks back
    deduped.extend(seen_hashes.values())

    # PR-3: Also dedupe by index (optional, if hash-based dedupe isn't enough)
    seen_indexes = {}
    final_blocks = []
    for b in deduped:
        idx = b.get("index")
        if idx is not None:
            if idx not in seen_indexes:
                seen_indexes[idx] = b
                final_blocks.append(b)
        else:
            final_blocks.append(b)

    final_blocks.sort(key=lambda x: x["index"], reverse=True)

    # Filter orphan / phantom blocks: anything whose height is more than 1 above
    # the canonical tip (from last_block.json) is treated as an orphan and excluded
    # from the viewer. This prevents corrupted past mining state (e.g. ghost blocks
    # at heights 204773/204772 while real tip is 200285) from polluting the display.
    try:
        tip_snapshot = get_last_block_snapshot() or {}
        tip_height = int(tip_snapshot.get("height") or 0)
        if tip_height > 0:
            # Allow tip_height + 1 (block currently being mined) and tip_height itself.
            # Anything substantially above tip is an orphan.
            max_visible_height = tip_height + 1
            filtered = [b for b in final_blocks if int(b.get("index") or 0) <= max_visible_height]
            # If filtering would empty the list (e.g. fresh node), fall back to unfiltered.
            if filtered:
                final_blocks = filtered
    except Exception:
        pass  # On any error, return unfiltered list rather than empty.

    return final_blocks

def _tx_feed(include_pending: bool = True, include_bridge: bool = True) -> list[dict]:
    """Return normalized tx records from the shared ledger plus optional extras."""

    # Use load_tx_log directly - seeding happens at startup, not on every request
    records = list(load_tx_log())
    # Canonicalize kinds in case the ledger has legacy values
    for r in records:
        if isinstance(r, dict):
            r_kind = _canonical_kind(r.get("kind") or r.get("type") or "")
            r["kind"] = r_kind
            r.setdefault("type", r_kind)

    seen_ids = {r.get("tx_id") for r in records if r.get("tx_id")}

    if include_pending:
        for raw_tx in load_mempool():
            norm = _normalize_tx_for_display(raw_tx)
            if not norm:
                continue
            tx_id = norm.get("tx_id")
            if tx_id and tx_id in seen_ids:
                continue
            norm["status"] = "pending"
            records.append(norm)
            if tx_id:
                seen_ids.add(tx_id)

    if include_bridge:
        for bridge_tx in _load_bridge_txs():
            if not isinstance(bridge_tx, dict):
                continue
            bridge_tx.setdefault("type", "bridge")
            norm = _normalize_tx_for_display(bridge_tx)
            if not norm:
                continue
            tx_id = norm.get("tx_id")
            if tx_id and tx_id in seen_ids:
                continue
            records.append(norm)
            if tx_id:
                seen_ids.add(tx_id)

    records.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
    return records


def get_transactions_for_viewer():
    out = []
    _TX_TYPES = frozenset((
        "transfer",
        "coinbase",
        "service_payment",
        "ai_knowledge",
        "token_transfer",
        "token_create",
        "token_mint",
        "token_burn",
        "swap",
        "bridge",
        "ai_credits",
        "mail_attestation",
        "referral_earning",
        "l2e",
        "iot",
        "autopilot",
    ))
    for norm in _tx_feed():
        kind = _canonical_kind(norm.get("kind") or norm.get("type") or "")
        norm["kind"] = kind or "transfer"
        norm.setdefault("type", norm["kind"])
        if norm["kind"] not in _TX_TYPES:
            continue

        raw_note = norm.get("note") or ""
        details_payload = norm.get("details")
        details = details_payload if isinstance(details_payload, dict) else None

        if norm.get("kind") == "ai_credits" and not raw_note:
            payload = norm.get("ai_payload") or ""
            payload_obj: dict[str, Any] = {}
            if isinstance(payload, str):
                try:
                    payload_obj = json.loads(payload)
                except Exception:
                    payload_obj = {}

            raw_note = "Legacy AI TX (prompt_tail truncated)"
            if details is None:
                details = {
                    "kind": "ai_knowledge_legacy",
                    "provider": payload_obj.get("provider"),
                    "model": payload_obj.get("model"),
                    "has_prompt_tail": bool(payload_obj.get("prompt_tail")),
                    "has_response_tail": bool(payload_obj.get("response_tail")),
                }

        if details and details.get("kind") == "ai_interaction" and not raw_note:
            raw_note = "AI interaction transfer"

        norm.update({
            "details": details,
            "note": raw_note,
            "height": norm.get("height"),
        })

        out.append(norm)

    out.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
    return out


def ensure_ai_wallet():
    """
    Ensure the AI agent wallet exists on the main chain.
    This MUST ONLY run on the master node with write access.
    """
    # PR-182 FIX: Skip on replica/read-only nodes
    if READ_ONLY or NODE_ROLE != "master":
        print(f"[AI_WALLET] Skipping initialization on {NODE_ROLE} node (READ_ONLY={READ_ONLY})")
        return

    pledges = load_json(PLEDGE_CHAIN, [])
    ai_pledge = next((p for p in pledges if p.get("thr_address")==AI_WALLET_ADDRESS), None)
    if ai_pledge:
        print(f"ðŸ¤– AI Wallet {AI_WALLET_ADDRESS} ready.")
        return
    print(f"ðŸ¤– Initializing AI Agent Wallet: {AI_WALLET_ADDRESS}")
    send_seed      = secrets.token_hex(16)
    send_seed_hash = hashlib.sha256(send_seed.encode()).hexdigest()
    send_auth_hash = hashlib.sha256(f"{send_seed}:auth".encode()).hexdigest()
    new_pledge = {
        "btc_address":"SYSTEM_AI_RESERVE",
        "pledge_text":"Thronos AI Agent Genesis Allocation",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "pledge_hash":"AI_GENESIS_"+secrets.token_hex(8),
        "thr_address":AI_WALLET_ADDRESS,
        "send_seed_hash":send_seed_hash,
        "send_auth_hash":send_auth_hash,
        "has_passphrase":False,
        "is_system":True
    }
    pledges.append(new_pledge)
    save_json(PLEDGE_CHAIN, pledges)
    creds = {
        "thr_address":AI_WALLET_ADDRESS,
        "auth_secret":send_seed,
        "note":"Put these in ai_agent/agent_config.json"
    }
    save_json(AI_CREDS_FILE, creds)
    print(f"âœ… AI Wallet Registered. Credentials saved to {AI_CREDS_FILE}")


def decode_iot_steganography(image_path):
    try:
        img = Image.open(image_path)
        width, height = img.size
        pixels = img.load()
        delimiter = "###END###"
        chars=[]
        cur=""
        for y in range(height):
            for x in range(width):
                r,g,b = pixels[x,y]
                for val in (r,g,b):
                    cur += str(val & 1)
                    if len(cur)==8:
                        chars.append(chr(int(cur,2)))
                        cur=""
                        if len(chars)>=len(delimiter) and "".join(chars[-len(delimiter):])==delimiter:
                            json_str = "".join(chars[:-len(delimiter)])
                            return json.loads(json_str)
        return None
    except Exception as e:
        print("Stego Decode Error:", e)
        return None


# â”€â”€â”€ READ_ONLY ENFORCEMENT (reject all writes on replica) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
PRIMARY_PROXY = os.getenv("PRIMARY_PROXY", _BOOTSTRAP_PRIMARY)

@app.before_request
def enforce_read_only():
    """
    When READ_ONLY=1 reject all POST/PUT/PATCH/DELETE requests except
    health-check and bootstrap paths. Returns 403 with helpful message.
    """
    if not READ_ONLY:
        return None
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    # Allow health/bootstrap even as POST (for monitoring tools)
    safe_paths = ("/health", "/bootstrap.json", "/api/whoami")
    admin_ai_safe_paths = ("/api/admin/login", "/api/admin/ai/chat", "/api/admin/ai/health", "/api/admin/models", "/api/admin/models/toggle", "/api/admin/agents", "/api/admin/pytheia/state", "/api/admin/pytheia/control", "/api/admin/ai/voice_hook", "/api/voice/x9_webhook", "/api/delphi/")
    if request.path.startswith(safe_paths):
        return None
    if request.path.startswith(admin_ai_safe_paths):
        return None
    return jsonify({
        "ok": False,
        "error": "read_only_node",
        "message": "This node is read-only. Writes must go to the primary.",
        "primary": PRIMARY_PROXY,
        "node_role": NODE_ROLE,
    }), 403


# â”€â”€â”€ LEADER-ONLY WRITES (REPLICA FORWARDING) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.before_request
def forward_writes_to_leader():
    """
    Non-leader nodes must forward critical state-changing requests to the leader.
    """
    # AI core is an independent control-plane node and must not proxy writes
    # through chain leader forwarding middleware.
    if NODE_ROLE in ("master", "ai_core"):
        return None

    if request.method not in ["POST", "PUT", "DELETE", "PATCH"]:
        return None

    guarded_prefixes = (
        "/send",
        "/api/wallet/send",
        "/api/swap",
        "/api/bridge",
        "/submit_block",
        "/api/miner/submit",  # Miner block submissions must go to master
    )
    if not request.path.startswith(guarded_prefixes):
        return None

    target_url = f"{MASTER_INTERNAL_URL.rstrip('/')}{request.path}"
    headers = {k: v for k, v in request.headers if k.lower() not in {"host", "content-length"}}
    data = request.get_data()

    try:
        upstream = requests.request(
            method=request.method,
            url=target_url,
            params=request.args,
            data=data,
            headers=headers,
            timeout=15
        )
    except requests.RequestException as exc:
        return jsonify({
            "error": "leader_unavailable",
            "message": "Leader node unavailable for write operation",
            "detail": str(exc),
            "node_role": NODE_ROLE,
            "leader_url": MASTER_INTERNAL_URL
        }), 503

    excluded_headers = {"content-encoding", "content-length", "transfer-encoding", "connection"}
    response = Response(upstream.content, status=upstream.status_code)
    for key, value in upstream.headers.items():
        if key.lower() not in excluded_headers:
            response.headers[key] = value
    response.headers["X-Forwarded-To-Leader"] = "true"
    response.headers["X-Thronos-Leader"] = "1"
    return response


def _chain_ready() -> bool:
    """Return True if the local chain file has at least one block."""
    try:
        chain = load_json(CHAIN_FILE, [])
        return len(chain) > 0
    except Exception:
        return False


@app.before_request
def forward_reads_to_leader():
    """
    Non-leader nodes must proxy chain-dependent reads to the leader.
    Also proxies /api/* reads to PRIMARY_PROXY when local chain is empty.
    Never proxies /static, /health, /bootstrap.json.
    """
    # AI core must always serve local AI endpoints (models/providers/chat)
    # and should never depend on leader read-proxy behavior.
    if NODE_ROLE in ("master", "ai_core"):
        return None

    if request.method != "GET":
        return None

    # Never proxy static assets, health, bootstrap
    skip_prefixes = ("/static", "/health", "/bootstrap.json", "/favicon")
    if request.path.startswith(skip_prefixes):
        return None

    guarded_prefixes = (
        "/api/network_stats",
        "/api/network_live",
        "/api/blocks",
        "/api/tx_feed",
        "/api/history",
        "/api/dashboard",
        "/api/swap/quote",
        "/api/v1/status",
        "/api/v1/block",
        "/api/v1/blockhash",
        "/last_block",
        "/last_block_hash",
        "/token_chart",
        "/api/balances",      # Wallet balance queries
        "/api/miner/work",    # Miner work requests
        "/api/wallet",        # All wallet-related GET requests
    )

    # Always proxy guarded prefixes to leader
    should_proxy = request.path.startswith(guarded_prefixes)

    # Never proxy AI API reads; these should resolve locally (especially on ai_core)
    if request.path.startswith("/api/ai"):
        should_proxy = False

    # If chain is empty, proxy /api/* reads to primary, except AI APIs above.
    if not should_proxy and request.path.startswith("/api/") and not request.path.startswith("/api/ai") and not _chain_ready():
        should_proxy = True

    if not should_proxy:
        return None

    # Choose proxy target: LEADER_URL for replicas, PRIMARY_PROXY as fallback
    proxy_target = LEADER_URL or PRIMARY_PROXY
    target_url = f"{proxy_target.rstrip('/')}{request.path}"
    headers = {k: v for k, v in request.headers if k.lower() not in {"host", "content-length"}}

    try:
        upstream = requests.request(
            method="GET",
            url=target_url,
            params=request.args,
            headers=headers,
            timeout=15
        )
    except requests.RequestException as exc:
        return jsonify({
            "error": "leader_unavailable",
            "message": "Leader node unavailable for read operation",
            "detail": str(exc),
            "node_role": NODE_ROLE,
            "leader_url": proxy_target
        }), 503

    excluded_headers = {"content-encoding", "content-length", "transfer-encoding", "connection"}
    response = Response(upstream.content, status=upstream.status_code)
    for key, value in upstream.headers.items():
        if key.lower() not in excluded_headers:
            response.headers[key] = value
    response.headers["X-Forwarded-To-Leader"] = "true"
    response.headers["X-Thronos-Leader"] = "1"
    return response


@app.after_request
def add_node_headers(response):
    response.headers["X-Thronos-Node"] = NODE_ROLE
    response.headers["X-Thronos-Node-URL"] = request.host_url.rstrip("/")
    if "X-Thronos-Leader" not in response.headers:
        response.headers["X-Thronos-Leader"] = "1" if NODE_ROLE == "master" else "0"
    if request.path.startswith("/api/") and request.path != "/api/whoami":
        response.headers["Cache-Control"] = "no-store"
    return response


# â”€â”€â”€ Secret-scanner path blocking â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# Paths commonly probed by automated credential scanners.  We return 403
# immediately with no file content and log at DEBUG level only to keep logs clean.
_SCANNER_BLOCKED_PATHS = frozenset({
    "/.env", "/.env.local", "/.env.backup", "/.env.bak", "/.env.production",
    "/.env.staging", "/.env.development",
    "/wp-config.php", "/wp-config.txt", "/wp-config.php.bak",
    "/wordpress/wp-config.php",
    "/.aws/credentials", "/.aws/config",
    "/admin/config.php",
    "/.git/config", "/.git/HEAD",
    "/docker-compose.yml.bak", "/docker-compose.yaml.bak",
    "/.htpasswd", "/etc/passwd",
    "/config.php", "/configuration.php",
    "/phpinfo.php", "/info.php",
    "/backup.sql", "/database.sql", "/dump.sql",
})
_SCANNER_SUFFIXES = (".php.bak", ".bak", ".orig", ".swp", "~")
_scanner_blocked_count = 0


@app.before_request
def block_secret_scanners():
    """Return 403 for well-known credential/config scanner paths without logging noise."""
    global _scanner_blocked_count
    path = request.path
    if path in _SCANNER_BLOCKED_PATHS:
        _scanner_blocked_count += 1
        app.logger.debug("[scanner] blocked %s %s from %s",
                         request.method, path, request.remote_addr)
        return "", 403
    # Block common scanner path patterns without touching normal endpoints
    lower = path.lower()
    if lower.endswith(_SCANNER_SUFFIXES) and lower not in ("/", "/health"):
        _scanner_blocked_count += 1
        app.logger.debug("[scanner] blocked suffix %s %s from %s",
                         request.method, path, request.remote_addr)
        return "", 403
    return None


@app.route("/api/admin/security/scanner-stats", methods=["GET"])
def api_admin_scanner_stats():
    """Return count of scanner-blocked requests since last restart."""
    denied = require_admin()
    if denied:
        return denied
    return jsonify(ok=True, scanner_blocked_total=_scanner_blocked_count), 200
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@app.route("/api/whoami", methods=["GET"])
def api_whoami():
    return jsonify({
        "node_role": NODE_ROLE,
        "node_url": request.host_url.rstrip("/"),
        "master_url": MASTER_INTERNAL_URL,
        "leader_url": LEADER_URL,
    }), 200


@app.route("/bootstrap.json", methods=["GET"])
def bootstrap_json():
    """Service discovery endpoint â€“ canonical URLs for all Thronos services."""
    services = _bootstrap_service_map()

    health_refs = {}
    health_live_refs = {}
    for key, base in services.items():
        root = str(base or "").rstrip("/")
        if not root:
            continue
        health_refs[key] = f"{root}/health"
        if key in {"verifyid", "explorer"}:
            health_live_refs[key] = f"{root}/health.json"
        elif key in {"api", "ro_api", "ai", "sentinel", "btc_api"}:
            health_live_refs[key] = f"{root}/api/health"
        else:
            health_live_refs[key] = f"{root}/health"

    return jsonify({
        "primary":      _BOOTSTRAP_PRIMARY,
        "readonly":     _BOOTSTRAP_READONLY,
        "ro_api":       _BOOTSTRAP_READONLY,
        "explorer":     _BOOTSTRAP_EXPLORER,
        "verifyid":     _BOOTSTRAP_VERIFYID,
        "verifyid_api": _BOOTSTRAP_VERIFYID_API,
        "ai_core":      _BOOTSTRAP_AI_CORE,
        "ai":           _BOOTSTRAP_AI_CORE,
        "sentinel":     _BOOTSTRAP_SENTINEL,
        "btc_api":      _BOOTSTRAP_BTC_API,
        "builder":      _BOOTSTRAP_BUILDER,
        "health":       health_refs,
        "health_live":  health_live_refs,
        "source_of_truth": {
            "map_file": _BOOTSTRAP_MAP_FILE,
            "dns_expectations": {
                "api": "CNAME/ALIAS -> Railway primary API",
                "ro_api": "CNAME/ALIAS -> Railway read-only API",
                "verifyid": "CNAME -> Vercel VerifyID frontend",
                "verifyid_api": "CNAME/ALIAS -> Railway VerifyID API",
                "ai": "CNAME -> Render AI service",
                "explorer": "CNAME -> Vercel Explorer frontend",
                "sentinel": "CNAME -> Render Sentinel service",
                "btc_api": "CNAME/ALIAS -> Railway BTC API",
            },
        },
        "node_role": NODE_ROLE,
        "version": "3.6",
    }), 200


# â”€â”€â”€ BASIC PAGES â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route("/")
def home():
    return render_template(
        "index.html",
        game_panel_url=GAME_PANEL_URL,
        bootstrap={
            "primary":   _BOOTSTRAP_PRIMARY,
            "explorer":  _BOOTSTRAP_EXPLORER,
            "verifyid":  _BOOTSTRAP_VERIFYID,
            "ai_core":   _BOOTSTRAP_AI_CORE,
            "sentinel":  _BOOTSTRAP_SENTINEL,
        },
    )

@app.route("/contracts/<path:filename>")
def serve_contract(filename):
    safe_name = secure_filename(filename)
    full_path = os.path.join(CONTRACTS_DIR, safe_name)
    if not os.path.isfile(full_path):
        return jsonify({"ok": False, "error": "contract_not_found"}), 404
    return send_from_directory(CONTRACTS_DIR, safe_name)

@app.route("/media/<path:filename>")
def media(filename):
    """Serve persistent media assets from the data volume."""
    safe_name = filename.lstrip("/..")
    full_path = os.path.join(MEDIA_ROOT, safe_name)
    if not os.path.exists(full_path):
        return jsonify({"ok": False, "error": "media_not_found"}), 404
    return send_from_directory(MEDIA_ROOT, safe_name)

@app.route("/media/static/<path:filename>")
def media_static(filename):
    """Serve legacy /media/static paths from the data volume."""
    safe_name = filename.lstrip("/..")
    static_root = os.path.join(MEDIA_DIR, "static")
    if os.path.exists(os.path.join(static_root, safe_name)):
        return send_from_directory(static_root, safe_name)
    data_static_root = os.path.join(DATA_DIR, "static")
    if os.path.exists(os.path.join(data_static_root, safe_name)):
        return send_from_directory(data_static_root, safe_name)
    placeholder_dir = os.path.join(STATIC_DIR, "img")
    if os.path.exists(os.path.join(placeholder_dir, "logo.png")):
        return send_from_directory(placeholder_dir, "logo.png")
    return send_from_directory(MEDIA_DIR, safe_name)

@app.route("/viewer")
def viewer():
    """
    Blockchain viewer with client-side pagination.
    Data is fetched via /api/blocks and /api/transfers for consistency.
    """
    # Pass API base URL for frontend configuration
    api_base_url = os.getenv("API_BASE_URL", request.host_url.rstrip('/'))

    return render_template(
        "thronos_block_viewer.html",
        api_base_url=api_base_url
    )

@app.route("/api/viewer/search", methods=["GET"])
def api_viewer_search():
    """
    PR-5g: Search blocks and transactions by hash, tx_id, address, or height
    """
    query = (request.args.get("q") or "").strip()
    search_type = (request.args.get("type") or "all").lower()  # all, blocks, txs
    limit = min(request.args.get("limit", type=int, default=100), 500)

    if not query:
        return jsonify({"ok": False, "error": "Query required"}), 400

    results = {
        "query": query,
        "blocks": [],
        "transactions": []
    }

    # Search in blocks
    if search_type in ["all", "blocks"]:
        all_blocks = get_blocks_for_viewer()
        query_lower = query.lower()

        # Search by height (exact match)
        if query.isdigit():
            height = int(query)
            matching_blocks = [b for b in all_blocks if b.get("index") == height]
            results["blocks"].extend(matching_blocks[:limit])

        # Search by hash (partial match)
        if len(results["blocks"]) < limit:
            hash_matches = [b for b in all_blocks if query_lower in (b.get("hash") or "").lower()]
            for block in hash_matches:
                if block not in results["blocks"] and len(results["blocks"]) < limit:
                    results["blocks"].append(block)

    # Search in transactions
    if search_type in ["all", "txs"]:
        all_txs = _tx_feed()
        query_lower = query.lower()

        for tx in all_txs:
            if len(results["transactions"]) >= limit:
                break

            # Search by tx_id
            if query_lower in (tx.get("tx_id") or "").lower():
                results["transactions"].append(tx)
                continue

            # Search by address (from or to)
            from_addr = (tx.get("from") or "").lower()
            to_addr = (tx.get("to") or "").lower()
            if query_lower in from_addr or query_lower in to_addr:
                results["transactions"].append(tx)
                continue

    return jsonify({
        "ok": True,
        **results,
        "blocks_found": len(results["blocks"]),
        "txs_found": len(results["transactions"])
    }), 200

@app.route("/api/viewer/load_more", methods=["GET"])
def api_viewer_load_more():
    """
    PR-5g: Load more blocks or transactions with pagination
    """
    data_type = request.args.get("type", "blocks")  # blocks or txs
    offset = request.args.get("offset", type=int, default=0)
    limit = min(request.args.get("limit", type=int, default=50), 200)

    if data_type == "blocks":
        all_blocks = get_blocks_for_viewer()
        # Return blocks in reverse order (newest first) with offset
        start = max(0, len(all_blocks) - offset - limit)
        end = len(all_blocks) - offset
        blocks = all_blocks[start:end][::-1]  # Reverse to show newest first

        return jsonify({
            "ok": True,
            "blocks": blocks,
            "total": len(all_blocks),
            "offset": offset,
            "has_more": start > 0
        }), 200

    elif data_type == "txs":
        all_txs = _tx_feed()
        txs = all_txs[offset:offset + limit]

        return jsonify({
            "ok": True,
            "transactions": txs,
            "total": len(all_txs),
            "offset": offset,
            "has_more": offset + limit < len(all_txs)
        }), 200

    return jsonify({"ok": False, "error": "Invalid type"}), 400


# â”€â”€â”€ VIEWER IMPROVEMENTS (Issue: Fix blocks table & transfer stats) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@app.route("/api/blocks", methods=["GET"])
def api_blocks():
    """
    Get blocks with proper pagination (newest first).

    Query params:
    - offset: Starting index (default 0)
    - limit: Number of blocks to return (default 100, max 500)
    - from_height: Optional starting height
    - to_height: Optional ending height

    Returns blocks in descending order (newest first).
    """
    offset = request.args.get("offset", type=int, default=0)
    limit = min(request.args.get("limit", type=int, default=100), 500)
    from_height = request.args.get("from_height", type=int)
    to_height = request.args.get("to_height", type=int)

    # Get all blocks
    all_blocks = get_blocks_for_viewer()
    total = len(all_blocks)

    # Filter by height range if specified
    if from_height is not None or to_height is not None:
        filtered = []
        for b in all_blocks:
            h = b.get("index")
            if h is None:
                continue
            if from_height is not None and h < from_height:
                continue
            if to_height is not None and h > to_height:
                continue
            filtered.append(b)
        all_blocks = filtered
        total = len(all_blocks)

    # Apply pagination (blocks are already sorted newest first)
    blocks = all_blocks[offset:offset + limit]

    # Get min/max heights
    min_height = min((b.get("index", 0) for b in all_blocks), default=0)
    max_height = max((b.get("index", 0) for b in all_blocks), default=0)

    return jsonify({
        "ok": True,
        "blocks": blocks,
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_more": offset + limit < total,
        "min_height": min_height,
        "max_height": max_height
    }), 200


def _categorize_transaction(tx: dict) -> str:
    """
    Categorize a transaction into a specific type for filtering and statistics.

    Categories (matching frontend wallet history tabs):
    - thr: THR transfers
    - mining: Block mining rewards
    - tokens: Token operations
    - l2e: Learn-to-Earn rewards
    - ai_credits: AI Chat credits (consume, earn, spend)
    - architect: Architect/AI Jobs (THR billing)
    - iot: IoT device data/GPS/telemetry
    - bridge: Bridge in/out transactions
    - swaps: Pool swap operations
    - liquidity: Pool add/remove liquidity
    - gateway: Gateway operations
    - music: Music tips/plays/royalties
    - other: Everything else
    """
    tx_type = tx.get("type") or tx.get("kind") or ""
    tx_type_lower = tx_type.lower()

    # IoT (GPS telemetry, autopilot, parking, vehicle data) - check BEFORE music
    # because music_gps_telemetry contains "music" but belongs in IoT
    if tx_type_lower in {"iot_telemetry", "music_gps_telemetry", "iot_reward", "iot_mining_reward",
                         "gps_mining", "route_contribution", "autopilot", "parking",
                         "iot_autopilot", "iot_parking", "iot_parking_reservation"}:
        return "iot"
    if tx.get("category") == "iot" or "telemetry" in tx_type_lower:
        return "iot"

    # Music tips / stream / royalties
    if tx.get("category") in {"music_stream", "music_royalty", "music_tip"}:
        return str(tx.get("category"))
    if "music" in tx_type_lower or tx_type_lower in {"music_tip", "music_play_reward", "music_stream", "music_royalty"}:
        return "music_tip"

    # AI Credits (Chat billing) - must check BEFORE generic "ai" match
    if tx_type in ["credits_consume", "ai_credits", "ai_credit", "ai_credits_earned",
                   "ai_credits_spent", "ai_credits_refund", "service_payment", "ai_knowledge"]:
        return "ai_credits"

    # Architect / AI Jobs (THR billing + ai_reward for training providers)
    if tx_type in ["architect_payment", "architect_service", "ai_job_created",
                   "ai_job_progress", "ai_job_completed", "ai_job_reward",
                   "ai_reward", "t2e_architect_reward"] or tx_type_lower.startswith("ai_job"):
        return "architect_job"

    # Train2Earn contributions
    if "t2e" in tx_type_lower and "architect" not in tx_type_lower:
        return "t2e"

    # Learn-to-earn rewards
    if "l2e" in tx_type_lower or tx_type in ["l2e_reward", "l2e"]:
        return "l2e"

    # IoT fallback (catch anything with "iot" or "gps" not caught earlier)
    if "iot" in tx_type_lower or "gps" in tx_type_lower:
        return "iot"

    # Bridge operations
    if "bridge" in tx_type_lower or tx_type in ["bridge", "bridge_in", "bridge_out", "bridge_deposit", "bridge_withdraw", "crosschain", "wbtc_burn"]:
        return "bridge"

    # Pledges
    if "pledge" in tx_type_lower or tx_type in ["pledge", "btc_pledge"]:
        return "pledge"

    # Mining rewards
    if tx_type in ["coinbase", "mint", "mining_reward"]:
        return "mining"

    # Swaps (category: "swaps" to match frontend filter)
    if "swap" in tx_type_lower:
        return "swaps"

    # Liquidity (category: "liquidity" to match frontend filter)
    if "liquidity" in tx_type_lower or "pool" in tx_type_lower:
        return "liquidity"

    # Token operations (explicit token_* types)
    if tx_type in ["token_transfer", "token_create", "token_mint", "token_burn"]:
        return "token_transfer"

    # NFT operations (mint, buy, transfer)
    if "nft" in tx_type_lower or tx_type in ["nft_mint", "nft_buy", "nft_transfer"]:
        return "nft"

    # VerifyID / verification rewards
    if "verifyid" in tx_type_lower or "verify_id" in tx_type_lower or tx_type in [
        "hash_verification", "verifyid_reward", "device_verification", "device_registration"
    ]:
        return "verifyid"

    # Sentinel subscription payments
    if "sentinel" in tx_type_lower or tx_type in ["sentinel_subscription", "sentinel_fee", "sentinel_gift"]:
        return "sentinel"

    # Fiat gateway operations (buy, sell, deposit, withdrawal)
    if tx_type in [
        "fiat_buy", "fiat_deposit", "fiat_onramp",
        "fiat_sell_request", "fiat_withdrawal", "fiat_offramp",
        "iot_purchase",
    ] or tx.get("fiat_amount") is not None or tx.get("stripe_id") is not None:
        return "gateway"

    # Native THR transfers vs non-THR token transfers
    if tx_type in ["transfer", "send", "thr_transfer"]:
        symbol = (tx.get("symbol") or tx.get("asset_symbol") or "").upper()
        if symbol and symbol != "THR":
            return "token_transfer"
        return "thr"

    return "other"


def normalize_history_item(tx: dict) -> dict:
    sym = (tx.get("symbol") or tx.get("token_symbol") or tx.get("token") or "").upper()
    kind = (tx.get("kind") or tx.get("type") or "").lower()

    if sym == "CREDITS" and kind in ("token_transfer", "transfer", ""):
        tx["kind"] = "ai_credit"
        tx["category"] = "ai"
        tx["unit"] = "credits"

    if tx.get("reward") is not None and (tx.get("thr_address") or tx.get("miner")):
        tx["kind"] = "mining_reward"
        tx["category"] = tx.get("category") or "mining"

    return tx


@app.route("/transfers", methods=["GET"])
@app.route("/api/transfers", methods=["GET"])
def api_transfers():
    """
    Get transfers with filtering and statistics.

    Query params:
    - offset: Starting index (default 0)
    - limit: Number of transfers (default 100, max 500)
    - type: Filter by category (optional)
    - address: Filter by from/to address (optional)
    - stats_only: If true, return only statistics (default false)

    Returns adaptive statistics:
    - If total transfers < 10,000: all-time stats
    - Else: last 24h stats with indicator
    """
    offset = request.args.get("offset", type=int, default=0)
    limit = min(request.args.get("limit", type=int, default=100), 500)
    tx_type = request.args.get("type", "").lower()
    address = request.args.get("address", "").strip()
    stats_only = request.args.get("stats_only", "false").lower() == "true"

    # Get all transactions
    all_txs = _tx_feed(include_pending=True, include_bridge=True)

    # Categorize transactions
    for tx in all_txs:
        if "category" not in tx:
            tx["category"] = _categorize_transaction(tx)

    # Remove block-like events from transfers feed
    all_txs = [tx for tx in all_txs if not _is_block_event(tx)]

    total_txs = len(all_txs)

    # Determine time window for statistics
    use_time_filter = total_txs >= 10000
    if use_time_filter:
        # Last 24 hours
        now = time.time()
        cutoff_time = now - (24 * 3600)
        stats_txs = [tx for tx in all_txs if _parse_timestamp(tx.get("timestamp", "")) >= cutoff_time]
        stats_period = "24h"
    else:
        # All time
        stats_txs = all_txs
        stats_period = "all_time"

    # Compute statistics by category
    category_counts = {}
    for tx in stats_txs:
        cat = tx.get("category", "other")
        category_counts[cat] = category_counts.get(cat, 0) + 1

    # Get unique addresses from stats period
    unique_addresses = set()
    for tx in stats_txs:
        from_addr = tx.get("from", "")
        to_addr = tx.get("to", "")
        if from_addr:
            unique_addresses.add(from_addr)
        if to_addr:
            unique_addresses.add(to_addr)

    stats = {
        "total_transfers": len(stats_txs),
        "unique_addresses": len(unique_addresses),
        "period": stats_period,
        "by_category": category_counts,
        "use_time_filter": use_time_filter
    }

    if stats_only:
        return jsonify({
            "ok": True,
            "stats": stats
        }), 200

    # Filter transactions
    filtered_txs = all_txs

    # Filter by type/category
    if tx_type:
        filtered_txs = [tx for tx in filtered_txs if tx.get("category", "").lower() == tx_type]

    # Filter by address
    if address:
        filtered_txs = [
            tx for tx in filtered_txs
            if address.lower() in (tx.get("from") or "").lower()
            or address.lower() in (tx.get("to") or "").lower()
        ]

    total_filtered = len(filtered_txs)

    # Apply pagination
    transfers = filtered_txs[offset:offset + limit]

    return jsonify({
        "ok": True,
        "transfers": transfers,
        "total": total_filtered,
        "offset": offset,
        "limit": limit,
        "has_more": offset + limit < total_filtered,
        "stats": stats
    }), 200


def _parse_timestamp(ts_str: str) -> float:
    """Parse a timestamp string to Unix timestamp."""
    if not ts_str:
        return 0.0
    try:
        # Try ISO format first
        if "T" in ts_str or "Z" in ts_str:
            dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            return dt.timestamp()
        # Try "%Y-%m-%d %H:%M:%S UTC" format
        dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S UTC")
        return dt.timestamp()
    except:
        return 0.0


def _is_block_event(tx: dict) -> bool:
    tx_type = (tx.get("type") or "").lower()
    category = (tx.get("category") or "").lower()
    event = (tx.get("event") or "").lower()
    kind = (tx.get("kind") or "").lower()
    return (
        tx_type == "block"
        or category == "block"
        or event == "mined_block"
        or kind == "block"
    )


@app.route("/api/wallet/mining_stats", methods=["GET"])
def api_wallet_mining_stats():
    """
    Get mining statistics for a specific wallet address.

    Query params:
    - address: THR address of the miner

    Returns:
    - blocks_mined: Total blocks mined
    - total_block_reward: Total THR from block rewards
    - total_pool_burn: Total THR burned from this miner's blocks
    - total_ai_share: Total AI share from these blocks
    - last_block_height: Height of last mined block
    - last_block_time: Timestamp of last mined block
    - recent_blocks: List of last 10 mined blocks
    """
    address = request.args.get("address", "").strip()

    if not address:
        return jsonify({"ok": False, "error": "Address required"}), 400

    # Get all blocks
    all_blocks = get_blocks_for_viewer()

    # Filter blocks mined by this address
    mined_blocks = []
    total_block_reward = 0.0
    total_pool_burn = 0.0
    total_ai_share = 0.0

    for block in all_blocks:
        # Check miner address (stored in transactions within the block)
        block_txs = block.get("transactions", [])
        miner_addr = None

        # Find coinbase/mining reward transaction
        for tx in block_txs:
            if tx.get("type") in ["coinbase", "mining_reward", "mint"]:
                miner_addr = tx.get("to") or tx.get("thr_address")
                break

        # If no miner found in txs, check block metadata
        if not miner_addr:
            # Some blocks might have miner_address field
            miner_addr = block.get("miner_address") or block.get("miner_thr_address")

        if miner_addr and miner_addr.lower() == address.lower():
            mined_blocks.append(block)
            total_block_reward += float(block.get("reward_to_miner", 0.0))
            total_pool_burn += float(block.get("fee_burned", 0.0))
            total_ai_share += float(block.get("reward_to_ai", 0.0))

    # Sort by height descending
    mined_blocks.sort(key=lambda b: b.get("index", 0), reverse=True)

    # Get last block info
    last_block = mined_blocks[0] if mined_blocks else {}
    last_block_height = last_block.get("index")
    last_block_time = last_block.get("timestamp")

    # Get recent 10 blocks
    recent_blocks = []
    for block in mined_blocks[:10]:
        recent_blocks.append({
            "height": block.get("index"),
            "hash": block.get("hash"),
            "reward": block.get("reward_to_miner", 0.0),
            "fee_burned": block.get("fee_burned", 0.0),
            "timestamp": block.get("timestamp"),
            "is_stratum": block.get("is_stratum", False)
        })

    return jsonify({
        "ok": True,
        "address": address,
        "blocks_mined": len(mined_blocks),
        "total_block_reward": round(total_block_reward, 6),
        "total_pool_burn": round(total_pool_burn, 6),
        "total_ai_share": round(total_ai_share, 6),
        "last_block_height": last_block_height,
        "last_block_time": last_block_time,
        "recent_blocks": recent_blocks
    }), 200


def _collect_wallet_history_transactions(address: str, category_filter: str):
    # Load chain + tx_log ONCE (avoid the O(nÂ²) get_blocks_for_viewer call)
    chain = load_json(CHAIN_FILE, [])
    tx_log = load_tx_log()

    addr_lower = address.lower()

    # Category mapping used for all tx types
    category_map = {
        "thr": "thr",
        "token_transfer": "tokens",
        "music_tip": "music",
        "music_stream": "music",
        "music_royalty": "music",
        "ai_reward": "architect",
        "ai_credits": "ai_credits",
        "architect": "architect_job",
        "architect_job": "architect",
        "t2e": "t2e_reward_thr",
        "l2e": "l2e",
        "iot_telemetry": "iot",
        "iot": "iot",
        "bridge": "bridge",
        "pledge": "gateway",
        "mining": "mining",
        "swaps": "swaps",
        "swap": "swaps",
        "liquidity": "liquidity",
        "nft": "nft",
        "nft_mint": "nft",
        "nft_buy": "nft",
        "iot_reward": "iot",
        "iot_mining_reward": "iot",
        "music_gps_telemetry": "iot",
        "gps_mining": "iot",
        "verifyid": "verifyid",
        "other": "other",
        "gateway": "gateway",
        "fiat_buy": "gateway",
        "fiat_deposit": "gateway",
        "fiat_onramp": "gateway",
        "fiat_sell_request": "gateway",
        "fiat_withdrawal": "gateway",
        "fiat_offramp": "gateway",
        "iot_purchase": "gateway",
        "sentinel": "sentinel",
        "sentinel_subscription": "sentinel",
        "sentinel_fee": "sentinel",
        "sentinel_gift": "sentinel",
    }

    # Merge chain + tx_log, deduplicate by tx_id
    seen_tx_ids = set()
    all_txs = []
    for tx in chain:
        if not isinstance(tx, dict):
            continue
        tid = tx.get("tx_id") or tx.get("id")
        if tid and tid in seen_tx_ids:
            continue
        if tid:
            seen_tx_ids.add(tid)
        all_txs.append(tx)
    for tx in tx_log:
        if not isinstance(tx, dict):
            continue
        tid = tx.get("tx_id") or tx.get("id")
        if tid and tid in seen_tx_ids:
            continue
        if tid:
            seen_tx_ids.add(tid)
        all_txs.append(tx)

    wallet_txs = []
    mining_ids = set()

    # Single pass: collect regular txs AND mining rewards from chain entries
    for tx in all_txs:
        tx_type = (tx.get("type") or tx.get("kind") or "").lower()

        # --- Mining / coinbase entries â†’ extract block reward ---
        if tx_type in ("coinbase", "mining_reward", "mint"):
            miner_addr = tx.get("to") or tx.get("thr_address")
            if not miner_addr or miner_addr.lower() != addr_lower:
                continue
            block_hash = tx.get("block_hash") or tx.get("hash") or ""
            reward_id = f"reward:{block_hash}:{miner_addr}"
            if reward_id in mining_ids:
                continue
            mining_ids.add(reward_id)
            rsplit = tx.get("reward_split") or {}
            reward_amt = float(
                rsplit.get("miner")
                or tx.get("reward_to_miner")
                or tx.get("reward")
                or tx.get("amount")
                or 0.0
            )
            wallet_txs.append(normalize_history_item({
                "kind": "mining_reward",
                "type": "mining_reward",
                "category": "mining",
                "direction": "received",
                "from": "COINBASE",
                "to": miner_addr,
                "asset_symbol": "THR",
                "symbol": "THR",
                "amount": reward_amt,
                "timestamp": tx.get("timestamp"),
                "block_height": tx.get("height") or tx.get("index"),
                "block_hash": block_hash,
                "thr_address": miner_addr,
                "id": reward_id,
                "meta": {
                    "block_height": tx.get("height") or tx.get("index"),
                    "block_hash": block_hash,
                    "fee_burned": tx.get("fee_burned"),
                    "reward_to_miner": tx.get("reward_to_miner", tx.get("reward")),
                    "reward_to_ai": tx.get("reward_to_ai"),
                    "source": "stratum" if tx.get("is_stratum") else "legacy",
                },
            }))
            continue

        # --- Block entries (have "reward" key, no "type") â†’ extract miner reward ---
        if tx.get("reward") is not None and not tx_type:
            block_miner = tx.get("thr_address") or tx.get("miner_address") or tx.get("miner")
            if not block_miner or block_miner.lower() != addr_lower:
                continue
            block_hash = tx.get("block_hash") or ""
            reward_id = f"reward:{block_hash}:{block_miner}"
            if reward_id in mining_ids:
                continue
            mining_ids.add(reward_id)
            # Always render mining rewards with the CURRENT halving schedule (Phase C5: 8 THR + 80/10/5/5).
            # Pre-upgrade blocks have stale stored values (e.g. 1.0 THR / 90-10 split) â€” recompute for display.
            try:
                _height_for_reward = int(tx.get("height") or tx.get("index") or 0)
                scheduled_reward = calculate_reward(_height_for_reward)
            except Exception:
                scheduled_reward = 8.0

            stored_reward = float(tx.get("reward", 0.0) or 0.0)
            rsplit = tx.get("reward_split") or {}
            stored_split_total = (
                float(rsplit.get("miner", 0.0))
                + float(rsplit.get("ai", 0.0))
                + float(rsplit.get("burn", 0.0))
                + float(rsplit.get("full_nodes", 0.0))
                + float(rsplit.get("ecosystem", 0.0))
            ) if rsplit else 0.0

            if rsplit and abs(stored_split_total - scheduled_reward) < 0.001:
                total_reward = stored_split_total
                reward_to_miner = float(rsplit.get("miner", 0.0))
                reward_to_ai = float(rsplit.get("ai", 0.0))
            elif stored_reward > 0 and abs(stored_reward - scheduled_reward) < 0.001:
                total_reward = stored_reward
                reward_to_miner = total_reward * 0.80
                reward_to_ai = total_reward * 0.10
            else:
                total_reward = scheduled_reward
                reward_to_miner = total_reward * 0.80
                reward_to_ai = total_reward * 0.10
            wallet_txs.append(normalize_history_item({
                "kind": "mining_reward",
                "type": "mining_reward",
                "category": "mining",
                "direction": "received",
                "from": "COINBASE",
                "to": block_miner,
                "asset_symbol": "THR",
                "symbol": "THR",
                "amount": reward_to_miner,
                "timestamp": tx.get("timestamp"),
                "block_height": tx.get("height") or tx.get("index"),
                "block_hash": block_hash,
                "thr_address": block_miner,
                "id": reward_id,
                "meta": {
                    "block_height": tx.get("height") or tx.get("index"),
                    "block_hash": block_hash,
                    "fee_burned": tx.get("fee_burned"),
                    "reward_to_miner": reward_to_miner,
                    "reward_to_ai": reward_to_ai,
                    "source": "stratum" if tx.get("is_stratum") else "legacy",
                },
            }))
            continue

        # --- Regular transactions ---
        tx_from = tx.get("from") or tx.get("sender")
        tx_to = tx.get("to") or tx.get("recipient")
        tx_address = tx.get("address")  # IoT telemetry
        tx_meta = tx.get("meta") if isinstance(tx.get("meta"), dict) else {}

        parties = {
            tx_from,
            tx_to,
            tx_address,
            tx.get("thr_address"),
            tx.get("wallet"),
            tx.get("wallet_address"),
            tx.get("owner"),
            tx.get("user_wallet"),
            tx.get("sender_wallet"),
            tx.get("recipient_wallet"),
            # Fix: Include pool/swap participants so they appear in wallet history
            tx.get("trader"),
            tx.get("provider"),
            tx_meta.get("wallet"),
            tx_meta.get("wallet_address"),
            tx_meta.get("thr_address"),
            tx_meta.get("owner"),
            tx_meta.get("artist_wallet"),
            tx_meta.get("tipper_wallet"),
            tx_meta.get("trader"),
            tx_meta.get("provider"),
        }
        parties = {str(p).lower() for p in parties if p}
        if addr_lower not in parties:
            continue

        tx_copy = dict(tx)
        raw_category = _categorize_transaction(tx)
        tx_copy["category"] = category_map.get(raw_category, raw_category)

        # Normalize symbol: ensure 'symbol' is always set for frontend rendering
        if not tx_copy.get("symbol") and tx_copy.get("token_symbol"):
            tx_copy["symbol"] = tx_copy["token_symbol"]
        if not tx_copy.get("asset_symbol") and tx_copy.get("token_symbol"):
            tx_copy["asset_symbol"] = tx_copy["token_symbol"]

        if tx_to and str(tx_to).lower() == addr_lower:
            tx_copy["direction"] = "received"
        elif tx_from and str(tx_from).lower() == addr_lower:
            tx_copy["direction"] = "sent"
        else:
            tx_copy["direction"] = "related"

        wallet_txs.append(tx_copy)

    # Apply category filter
    if category_filter:
        wallet_txs = [tx for tx in wallet_txs if tx.get("category", "").lower() == category_filter]

    for tx in wallet_txs:
        for key in ("image_url", "logo_url", "audio_url", "cover_url"):
            if key in tx:
                tx[key] = normalize_media_url(str(tx.get(key) or ""))

    # Sort by timestamp descending
    wallet_txs.sort(key=lambda t: _parse_timestamp(t.get("timestamp", "")), reverse=True)

    # Calculate category summaries
    summary = {
        "total_mining": 0.0,
        "total_ai_rewards": 0.0,
        "total_music_tips_sent": 0.0,
        "total_music_tips_received": 0.0,
        "total_iot_rewards": 0.0,
        "total_sent": 0.0,
        "total_received": 0.0,
        "mining_count": 0,
        "ai_reward_count": 0,
        "music_tip_count": 0,
        "iot_count": 0
    }

    for tx in wallet_txs:
        category = tx.get("category", "other")
        direction = tx.get("direction", "related")
        try:
            amount = float(tx.get("amount", 0) or 0)
        except Exception:
            amount = 0.0

        if category == "mining":
            summary["total_mining"] += amount
            summary["mining_count"] += 1
        elif category == "ai_reward":
            summary["total_ai_rewards"] += amount
            summary["ai_reward_count"] += 1
        elif category == "music_tip":
            if direction == "sent":
                summary["total_music_tips_sent"] += amount
            elif direction == "received":
                summary["total_music_tips_received"] += amount
            summary["music_tip_count"] += 1
        elif category == "iot_telemetry":
            # IoT txs represent work done, rewards come via ai_reward
            summary["iot_count"] += 1
        elif category == "sentinel":
            summary["total_sentinel_spent"] += amount
            summary["sentinel_count"] += 1

        if direction == "received":
            summary["total_received"] += amount
        elif direction == "sent":
            summary["total_sent"] += amount

    # Round summary values
    for key in summary:
        if isinstance(summary[key], float):
            summary[key] = round(summary[key], 6)

    return wallet_txs, summary


def _build_wallet_history(address: str, category_filter: str, limit: int, cursor: int):
    wallet_txs, summary = _collect_wallet_history_transactions(address, category_filter)

    total = len(wallet_txs)
    paged = wallet_txs[cursor:cursor + limit]
    next_cursor = cursor + limit if cursor + limit < total else None

    return {
        "transactions": paged,
        "summary": summary,
        "total_transactions": total,
        "limit": limit,
        "cursor": cursor,
        "next_cursor": next_cursor,
    }


def _empty_wallet_history_summary() -> dict:
    return {
        "total_mining": 0.0,
        "total_ai_rewards": 0.0,
        "total_music_tips_sent": 0.0,
        "total_music_tips_received": 0.0,
        "total_iot_rewards": 0.0,
        "total_sentinel_spent": 0.0,
        "total_sent": 0.0,
        "total_received": 0.0,
        "mining_count": 0,
        "ai_reward_count": 0,
        "music_tip_count": 0,
        "iot_count": 0,
        "sentinel_count": 0,
    }


def _build_wallet_history_fallback(address: str, limit: int, cursor: int) -> dict:
    addr_lower = address.lower()
    entries: list[dict] = []
    feed = _tx_feed(include_pending=True, include_bridge=True)
    for tx in feed:
        if not isinstance(tx, dict):
            continue
        parties = set(tx.get("parties") or [])
        parties.update({tx.get("from"), tx.get("to"), tx.get("trader"), tx.get("thr_address")})
        parties = {str(p).lower() for p in parties if p}
        if addr_lower not in parties:
            continue
        tx_copy = dict(tx)
        tx_copy["category"] = tx_copy.get("category") or _categorize_transaction(tx_copy)
        tx_copy = normalize_history_item(tx_copy)
        tx_from = tx_copy.get("from")
        tx_to = tx_copy.get("to")
        if tx_to and str(tx_to).lower() == addr_lower:
            tx_copy["direction"] = "received"
        elif tx_from and str(tx_from).lower() == addr_lower:
            tx_copy["direction"] = "sent"
        else:
            tx_copy["direction"] = "related"
        for key in ("logo_url", "image_url", "cover_url", "audio_url", "token_logo"):
            if key in tx_copy:
                tx_copy[key] = normalize_media_url(str(tx_copy.get(key) or ""))
        entries.append(tx_copy)

    entries.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
    total = len(entries)
    paged = entries[cursor:cursor + limit]
    next_cursor = cursor + limit if cursor + limit < total else None
    return {
        "transactions": paged,
        "summary": _empty_wallet_history_summary(),
        "total_transactions": total,
        "limit": limit,
        "cursor": cursor,
        "next_cursor": next_cursor,
    }


@app.route("/history", methods=["GET"])
@app.route("/api/wallet/history", methods=["GET"])
def api_wallet_history():
    """
    Get wallet transaction history with category grouping and summaries (Phase 4).

    â”€â”€ Wallet history endpoint map â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    The codebase currently exposes FOUR history endpoints, each serving a
    distinct consumer. When wiring a new client, pick by intent:

      GET  /api/wallet/history?address=â€¦      (this handler)
          Phase 4 category-grouped format with summaries. Used by the
          legacy web wallet viewer. Query-param address.

      GET  /api/wallet/history/<thr_addr>     (api_v1_wallet_history)
          Path-param canonical format used by the PWA / mobile clients.
          Reads WALLET_HISTORY_FILE.

      GET  /api/wallet/history/normalized     (api_wallet_history_normalized)
          Full aggregation across all domains (music, AI, IoT, pledges,
          swaps, liquidity, NFT, gateway, Pythia, migration) for
          PWA / mobile / extensions that render the unified feed.

      GET  /api/v2/wallet/history             (api_v2_wallet_history)
          Optimised microservice endpoint intended to be offloaded to
          Node 3. Lightweight, cacheable.

    Prefer /api/wallet/history/normalized for new PWA/mobile UIs and
    /api/wallet/history/<addr> when a caller only needs the raw event list.
    â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


    Query params:
    - address: THR address
    - category: Optional filter (mining, ai_reward, music_tip, iot_telemetry, etc.)
    - limit: Max entries to return (default 200)
    - cursor: Offset cursor for pagination
    - exclude_source: Comma-separated sources to hide (default: none)
    - status: Filter by "pending" or "confirmed"
    """
    address = (request.args.get("address") or request.args.get("wallet") or "").strip()
    category_filter = request.args.get("category", "").strip().lower()
    exclude_source = request.args.get("exclude_source", "").strip().lower()
    status_filter = request.args.get("status", "").strip().lower()
    try:
        limit = min(int(request.args.get("limit", 200)), 500)
    except Exception:
        limit = 200
    try:
        cursor = max(int(request.args.get("cursor", 0)), 0)
    except Exception:
        cursor = 0

    if not address:
        return jsonify({"ok": False, "error": "Address required"}), 400

    try:
        payload = _build_wallet_history(address, category_filter, limit, cursor)
    except Exception as exc:
        logger.error("[wallet_history] failed: %s", exc)
        payload = _build_wallet_history_fallback(address, limit, cursor)

    # Enrich each tx with canonical type/status/source and apply filters
    exclude_set = {s.strip() for s in exclude_source.split(",") if s.strip()} if exclude_source else set()
    filtered = []
    for tx in payload.get("transactions", []):
        # Canonical fields
        if "type" not in tx:
            tx["type"] = tx.get("kind") or tx.get("tx_type") or tx.get("category") or "transfer"
        if "status" not in tx:
            tx["status"] = "pending" if tx.get("pending") else "confirmed"
        if "source" not in tx:
            tx["source"] = tx.get("category") or _categorize_transaction(tx)

        # Filter by status
        if status_filter and tx["status"] != status_filter:
            continue
        # Filter by excluded source
        if tx.get("source") in exclude_set:
            continue

        for key in ("logo_url", "image_url", "cover_url", "audio_url", "token_logo"):
            if key in tx:
                tx[key] = normalize_media_url(str(tx.get(key) or ""))
        filtered.append(tx)

    payload["transactions"] = filtered
    payload["total_transactions"] = len(filtered)
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    credits_balance = int(get_available_ai_credits(address) if not is_ai_core() else get_ai_credits(address))
    summary["ai_credits"] = credits_balance
    summary["credits"] = credits_balance
    payload["summary"] = summary

    return jsonify({
        "ok": True,
        "address": address,
        **payload,
    }), 200


@app.route("/ledger", methods=["GET"])
@app.route("/api/ledger", methods=["GET"])
def api_ledger_alias():
    wallet = (request.args.get("wallet") or request.args.get("address") or "").strip()
    limit = min(request.args.get("limit",×­ºãÍÊ×¬¢h­µçXÛÜœ™XÝŠCBˆžNƒBˆ\Ù\—Ý˜[H[
\Ù\—Ø[œÝÙ\ŠHYˆ\Ú[œÝ[˜ÙJ\Ù\—Ø[œÝÙ\‹ÝŠH[ÙH
HYˆ\Ù\—Ø[œÝÙ\ˆ[ÙH
CBˆ^Ù\
˜[YQ\œ›Ü‹\Q\œ›ÜŠNƒBˆ™]\›ˆ˜[ÙKÛÜœ™XÝØ[œÝÙ\ƒBˆ™]\›ˆ\Ù\—Ý˜[OHÛÜœ™XÝØ[œÝÙ\‹ÛÜœ™XÝØ[œÝÙ\ƒBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K“USWÔÑSPÕƒBˆÛÜœ™XÝØ[œÝÙ\ˆHÛÜY
Ù]
]Y\Ý[Û‹™Ù]
˜ÛÜœ™XÝŠHÜˆ×JJCBˆYˆ\Ú[œÝ[˜ÙJ\Ù\—Ø[œÝÙ\‹ÝŠNƒBˆžNƒBˆ\Ù\—Ø[œÝÙ\ˆHœÛÛ‹›ØYÊ\Ù\—Ø[œÝÙ\ŠCBˆ^Ù\^Ù\[ÛŽƒBˆ\Ù\—Ø[œÝÙ\ˆHÝ\Ù\—Ø[œÝÙ\—CBˆYˆ›Ý\Ú[œÝ[˜ÙJ\Ù\—Ø[œÝÙ\‹\Ý
NƒBˆ™]\›ˆ˜[ÙKÛÜœ™XÝØ[œÝÙ\ƒBˆžNƒBˆÚÜÙ[ˆHÛÜY
Ú[

H›Üˆ[ˆ\Ù\—Ø[œÝÙ\ˆYˆÝŠ
Kš\ÙYÚ]

_JCBˆ^Ù\^Ù\[ÛŽƒBˆ™]\›ˆ˜[ÙKÛÜœ™XÝØ[œÝÙ\ƒBˆ™]\›ˆÚÜÙ[ˆOHÛÜœ™XÝØ[œÝÙ\‹ÛÜœ™XÝØ[œÝÙ\ƒBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K”ÒÔ•ÐS”ÕÑTŽƒBˆ˜]×Ù^XÝYH]Y\Ý[Û‹™Ù]
˜ÛÜœ™XÝÝ^ŠHÜˆ]Y\Ý[Û‹™Ù]
˜ÛÜœ™XÝØ[œÝÙ\œÈŠHÜˆ]Y\Ý[Û‹™Ù]
˜ÛÜœ™XÝŠHÜˆ×CBˆYˆ\Ú[œÝ[˜ÙJ˜]×Ù^XÝYÝŠNƒBˆ^XÝYHÝœÝš\

K›ÝÙ\Š
H›Üˆ[ˆ˜]×Ù^XÝYœÜ]
‹ŠHYˆœÝš\

WCBˆ[ÙNƒBˆ^XÝYHÜÝŠ
KœÝš\

K›ÝÙ\Š
H›Üˆ[ˆ˜]×Ù^XÝYYˆÝŠ
KœÝš\

WCBˆ\Ù\—Ý˜[YHHÝŠ\Ù\—Ø[œÝÙ\ŠKœÝš\

K›ÝÙ\Š
HYˆ\Ù\—Ø[œÝÙ\ˆ[ÙHˆƒBˆ™]\›ˆ\Ù\—Ý˜[YH[ˆ^XÝY^XÝYBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K“PUÒS‘ÎƒBˆÈ\Ù\—Ø[œÝÙ\ˆÚÝ[™HHXÝÛ\ÝÙˆZ\œÈX\[™ÈY8¡¤œšYÚ[™XÙ\ÃBˆÈK™Ë‹ÈŒŽˆKŒHŽˆŒˆŽˆŸHÜˆÖÌWKÌKKÌ‹—WCBˆZ\œÈH]Y\Ý[Û‹™Ù]
œZ\œÈ‹×JCBˆÛÜœ™XÝÛX\[™ÈHÚNˆH›ÜˆH[ˆ˜[™ÙJ[ŠZ\œÊJ_HÈžHY˜][Z\œÖÚWVÌHX]Ú\ÈZ\œÖÚWVÌWCBƒBˆYˆ\Ú[œÝ[˜ÙJ\Ù\—Ø[œÝÙ\‹XÝ
NƒBˆžNƒBˆ\Ù\—ÛX\[™ÈHÚ[
ÊNˆ[
ŠH›ÜˆËˆ[ˆ\Ù\—Ø[œÝÙ\‹š][\Ê
_CBˆ^Ù\
˜[YQ\œ›Ü‹\Q\œ›ÜŠNƒBˆ™]\›ˆ˜[ÙKÛÜœ™XÝÛX\[™ÃBˆ[Yˆ\Ú[œÝ[˜ÙJ\Ù\—Ø[œÝÙ\‹\Ý
NƒBˆžNƒBˆ\Ù\—ÛX\[™ÈHÚ[
Z\–ÌJNˆ[
Z\–ÌWJH›ÜˆZ\ˆ[ˆ\Ù\—Ø[œÝÙ\ŸCBˆ^Ù\
˜[YQ\œ›Ü‹\Q\œ›Ü‹[™^\œ›ÜŠNƒBˆ™]\›ˆ˜[ÙKÛÜœ™XÝÛX\[™ÃBˆ[Yˆ\Ú[œÝ[˜ÙJ\Ù\—Ø[œÝÙ\‹ÝŠNƒBˆžNƒBˆ\œÙYHœÛÛ‹›ØYÊ\Ù\—Ø[œÝÙ\ŠCBˆYˆ\Ú[œÝ[˜ÙJ\œÙYXÝ
NƒBˆ\Ù\—ÛX\[™ÈHÚ[
ÊNˆ[
ŠH›ÜˆËˆ[ˆ\œÙYš][\Ê
_CBˆ[ÙNƒBˆ\Ù\—ÛX\[™ÈHÚ[
Z\–ÌJNˆ[
Z\–ÌWJH›ÜˆZ\ˆ[ˆ\œÙYCBˆ^Ù\^Ù\[ÛŽƒBˆ™]\›ˆ˜[ÙKÛÜœ™XÝÛX\[™ÃBˆ[ÙNƒBˆ™]\›ˆ˜[ÙKÛÜœ™XÝÛX\[™ÃBƒBˆ\×ØÛÜœ™XÝH\Ù\—ÛX\[™ÈOHÛÜœ™XÝÛX\[™ÃBˆ™]\›ˆ\×ØÛÜœ™XÝÛÜœ™XÝÛX\[™ÃBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K“Ô‘T’S‘ÎƒBˆÈ\Ù\—Ø[œÝÙ\ˆÚÝ[™HH\ÝÙˆ[™XÙ\È[ˆHÜ™\ˆÚÜÙ[ˆžH\Ù\ƒBˆÈK™Ë‹Ì‹K×HYX[œÈ][H]ÜšYÚ[˜[[™^ˆ\Èš\œÝ]ËƒBˆ][\ÈH]Y\Ý[Û‹™Ù]
š][\ÈŠHÜˆ]Y\Ý[Û‹™Ù]
›Ü[ÛœÈ‹×JCBˆÛÜœ™XÝÛÜ™\ˆH]Y\Ý[Û‹™Ù]
˜ÛÜœ™XÝÛÜ™\ˆŠCBˆYˆÛÜœ™XÝÛÜ™\ˆ\È›Û™NƒBˆÈ][\È\™H[ˆÛÜœ™XÝÜ™\‹ÛÈÛÜœ™XÝÛÜ™\ˆHÌK‹‹‹—CBˆÛÜœ™XÝÛÜ™\ˆH\Ý
˜[™ÙJ[Š][\ÊJJCBƒBˆYˆ\Ú[œÝ[˜ÙJ\Ù\—Ø[œÝÙ\‹ÝŠNƒBˆžNƒBˆ\Ù\—Ø[œÝÙ\ˆHœÛÛ‹›ØYÊ\Ù\—Ø[œÝÙ\ŠCBˆ^Ù\^Ù\[ÛŽƒBˆ™]\›ˆ˜[ÙKÛÜœ™XÝÛÜ™\ƒBƒBˆYˆ›Ý\Ú[œÝ[˜ÙJ\Ù\—Ø[œÝÙ\‹\Ý
NƒBˆ™]\›ˆ˜[ÙKÛÜœ™XÝÛÜ™\ƒBƒBˆžNƒBˆ\Ù\—ÛÜ™\ˆHÚ[

H›Üˆ[ˆ\Ù\—Ø[œÝÙ\—CBˆ^Ù\
˜[YQ\œ›Ü‹\Q\œ›ÜŠNƒBˆ™]\›ˆ˜[ÙKÛÜœ™XÝÛÜ™\ƒBƒBˆ™]\›ˆ\Ù\—ÛÜ™\ˆOHÛÜœ™XÝÛÜ™\‹ÛÜœ™XÝÛÜ™\ƒBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K‘’SÐ“S’ÎƒBˆÈ\Ù\—Ø[œÝÙ\ˆÚÝ[™HH\ÝÙˆÝš[™ÜÈ›ÜˆXXÚ›[šÃBˆÈK™Ë‹È˜[œÝÙ\ŒH‹˜[œÝÙ\Œˆ—CBˆ›[šÜÈH]Y\Ý[Û‹™Ù]
˜›[šÜÈ‹×JCBˆYˆ\Ú[œÝ[˜ÙJ\Ù\—Ø[œÝÙ\‹ÝŠNƒBˆžNƒBˆ\Ù\—Ø[œÝÙ\ˆHœÛÛ‹›ØYÊ\Ù\—Ø[œÝÙ\ŠCBˆ^Ù\^Ù\[ÛŽƒBˆ\Ù\—Ø[œÝÙ\ˆHÝ\Ù\—Ø[œÝÙ\—CBƒBˆYˆ›Ý\Ú[œÝ[˜ÙJ\Ù\—Ø[œÝÙ\‹\Ý
NƒBˆ™]\›ˆ˜[ÙKØ‹™Ù]
˜[œÝÙ\ˆŠHÜˆˆ›Üˆˆ[ˆ›[šÜ×CBƒBˆYˆ[Š\Ù\—Ø[œÝÙ\ŠHOH[Š›[šÜÊNƒBˆ™]\›ˆ˜[ÙKØ‹™Ù]
˜[œÝÙ\ˆŠHÜˆˆ›Üˆˆ[ˆ›[šÜ×CBƒBˆ[ØÛÜœ™XÝHYCBˆÛÜœ™XÝØ[œÝÙ\œÈH×CBˆ›ÜˆK›[šÈ[ˆ[[Y\˜]J›[šÜÊNƒBˆÈXXÚ›[šÈØ[ˆ™HHÝš[™ÈÜˆXÝÚ]˜[œÝÙ\ˆˆ[™Ü[Û˜[˜[\›˜]]™\ÈƒBˆYˆ\Ú[œÝ[˜ÙJ›[šËXÝ
NƒBˆ^XÝYHØ›[šË™Ù]
˜[œÝÙ\ˆ‹ˆŠKœÝš\

K›ÝÙ\Š
WCBˆ[\›˜]]™\ÈH›[šË™Ù]
˜[\›˜]]™\È‹×JCBˆ^XÝY™^[™
ÜÝŠJKœÝš\

K›ÝÙ\Š
H›ÜˆH[ˆ[\›˜]]™\×JCBˆÛÜœ™XÝØ[œÝÙ\œË˜\[™
›[šË™Ù]
˜[œÝÙ\ˆ‹ˆŠJCBˆ[ÙNƒBˆ^XÝYHÜÝŠ›[šÊKœÝš\

K›ÝÙ\Š
WCBˆÛÜœ™XÝØ[œÝÙ\œË˜\[™
ÝŠ›[šÊJCBƒBˆ\Ù\—Ý˜[HÝŠ\Ù\—Ø[œÝÙ\–ÚWJKœÝš\

K›ÝÙ\Š
HYˆH[Š\Ù\—Ø[œÝÙ\ŠH[ÙHˆƒBˆYˆ\Ù\—Ý˜[›Ý[ˆ^XÝYƒBˆ[ØÛÜœ™XÝH˜[ÙCBƒBˆ™]\›ˆ[ØÛÜœ™XÝÛÜœ™XÝØ[œÝÙ\œÃBƒBˆÈ[šÛ›ÝÛˆ\HH˜Z[Bˆ™]\›ˆ˜[ÙK›Û™CBƒBƒB™YˆÙ]ØÛÝ\œÙWÜ]Z^ŠÛÝ\œÙWÚYˆÝŠNƒBˆˆˆ”™]\›ˆ›Ü›X[^™Y]Z^ˆ^[ØYœ›ÛHÛÝ\œÙHY]Y]HÜˆ]Z^ž™\ËšœÛÛ‹ˆˆˆƒBˆÛÝ\œÙ\ÈHØYØÛÝ\œÙ\Ê
CBˆÛÝ\œÙHH™^

È›ÜˆÈ[ˆÛÝ\œÙ\ÈYˆË™Ù]
šYŠHOHÛÝ\œÙWÚY
K›Û™JCBˆY]Y]WÜ]Z^ˆHÛÝ\œÙK™Ù]
›Y]Y]H‹ßJK™Ù]
œ]Z^ˆŠHYˆÛÝ\œÙH[ÙH›Û™CBƒBˆYˆY]Y]WÜ]Z^ŽƒBˆ›Ü›X[^™YÜ]Y\Ý[ÛœÈH×CBˆ›ÜˆYH[ˆ[[Y\˜]JY]Y]WÜ]Z^‹™Ù]
œ]Y\Ý[ÛœÈ‹×JKÝ\LJNƒBˆÜ[ÛœÈHK™Ù]
›Ü[ÛœÈ‹×JCBˆ]\HH›Ü›X[^™WÜ]Z^—Ü]Y\Ý[Û—Ý\JK™Ù]
\HŠKÛÝ\œÙWÚYXÛÝ\œÙWÚY]Y\Ý[Û—ÚYZY
CBˆYˆ]\H›Ý[ˆ]Y\Ý[Û•\KSÕTTÎƒBˆ\›ÙÙÙ\‹Ø\›š[™Ê•[œÝ\ÜY]Z^ˆ]Y\Ý[Ûˆ\NÈ›Ü˜Ú[™È][\WØÚÚXÙH‹^˜O^ÃBˆ˜ÛÝ\œÙWÚYŽˆÛÝ\œÙWÚYBˆœ]Y\Ý[Û—ÚYŽˆK™Ù]
šYŠHÜˆYBˆ\HŽˆ]\KBˆJCBˆ]\HH]Y\Ý[Û•\K“USTWÐÒÒPÑCBƒBˆ›Ü›X[^™YHÃBˆšYŽˆK™Ù]
šYŠHÜˆYBˆ\HŽˆ]\KBˆœ]Y\Ý[ÛˆŽˆK™Ù]
^ŠHÜˆK™Ù]
œ]Y\Ý[ÛˆŠHÜˆK™Ù]
œ›Û\ŠKBˆœ›Û\ŽˆK™Ù]
œ›Û\ŠHÜˆK™Ù]
^ŠHÜˆK™Ù]
œ]Y\Ý[ÛˆŠKBˆ›Ü[ÛœÈŽˆÜ[ÛœËBˆœÚY™›HŽˆK™Ù]
œÚY™›H‹˜[ÙJKBˆCBƒBˆÈ\K\ÜXÚYšXÈ›Ü›X[^˜][ÛƒBˆYˆ]\HOH]Y\Ý[Û•\K“USWÔÑSPÕƒBˆ˜]×ØÛÜœ™XÝHK™Ù]
˜ÛÜœ™XÝŠHÜˆK™Ù]
˜ÛÜœ™XÝÚ[™^\ÈŠHÜˆK™Ù]
˜ÛÜœ™XÝÚ[™XÙ\ÈŠHÜˆ×CBˆYˆ\Ú[œÝ[˜ÙJ˜]×ØÛÜœ™XÝ
[ÝŠJNƒBˆ˜]×ØÛÜœ™XÝHÜ˜]×ØÛÜœ™XÝCBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝ—HHÚ[

H›Üˆ[ˆ˜]×ØÛÜœ™XÝYˆÝŠ
Kš\ÙYÚ]

WCBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K”ÒÔ•ÐS”ÕÑTŽƒBˆ˜]×Ý^HK™Ù]
˜ÛÜœ™XÝÝ^ŠHÜˆK™Ù]
˜ÛÜœ™XÝØ[œÝÙ\œÈŠHÜˆK™Ù]
˜ÛÜœ™XÝŠHÜˆˆƒBˆYˆ\Ú[œÝ[˜ÙJ˜]×Ý^ÝŠNƒBˆ^ÈHÝœÝš\

H›Üˆ[ˆ˜]×Ý^œÜ]
‹ŠHYˆœÝš\

WCBˆ[ÙNƒBˆ^ÈHÜÝŠ
KœÝš\

H›Üˆ[ˆ˜]×Ý^YˆÝŠ
KœÝš\

WCBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝÝ^—HH^ÃBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K“PUÒS‘ÎƒBˆZ\œÈHK™Ù]
œZ\œÈ‹×JCBˆ›Ü›X[^™YÈœZ\œÈ—HHZ\œÃBˆÈÛ‰Ý[˜ÛYHÛÜœ™XÝX\[™È[ˆÝY[šY]ÃBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K“Ô‘T’S‘ÎƒBˆ][\ÈHK™Ù]
š][\ÈŠHÜˆK™Ù]
›Ü[ÛœÈ‹×JCBˆ›Ü›X[^™YÈš][\È—HH][\ÃBˆÛÜœ™XÝÛÜ™\ˆHK™Ù]
˜ÛÜœ™XÝÛÜ™\ˆŠCBˆYˆÛÜœ™XÝÛÜ™\ˆ\È›Û™NƒBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝÛÜ™\ˆ—HH\Ý
˜[™ÙJ[Š][\ÊJJCBˆ[ÙNƒBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝÛÜ™\ˆ—HHÛÜœ™XÝÛÜ™\ƒBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K‘’SÐ“S’ÎƒBˆ^ÝÚ]Ø›[šÜÈHK™Ù]
^ÝÚ]Ø›[šÜÈŠHÜˆK™Ù]
œ›Û\ŠHÜˆK™Ù]
^ŠHÜˆˆƒBˆ›[šÜÈHK™Ù]
˜›[šÜÈ‹×JCBˆ›Ü›X[^™YÈ^ÝÚ]Ø›[šÜÈ—HH^ÝÚ]Ø›[šÜÃBˆ›Ü›X[^™YÈ˜›[šÜÈ—HH›[šÜÃBƒBˆ[ÙNƒBˆÈ][\HÚÚXÙHÈYKQ˜[ÙCBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝ—HH[
K™Ù]
˜ÛÜœ™XÝ‹K™Ù]
˜ÛÜœ™XÝÚ[™^‹
JJCBƒBˆ›Ü›X[^™YÜ]Y\Ý[ÛœË˜\[™
›Ü›X[^™Y
CBˆ™]\›ˆÃBˆ˜ÛÝ\œÙWÚYŽˆÛÝ\œÙWÚYBˆ]HŽˆY]Y]WÜ]Z^‹™Ù]
]HŠHÜˆ
ÛÝ\œÙK™Ù]
]HŠHYˆÛÝ\œÙH[ÙHÛÝ\œÙHŠH
Èˆ]Z^ˆ‹Bˆœ\Ü×ÜØÛÜ™HŽˆY]Y]WÜ]Z^‹™Ù]
œ\Ü×ÜØÛÜ™H‹Y]Y]WÜ]Z^‹™Ù]
œ\ÜÚ[™×ÜØÛÜ™H‹
JKBˆœ]Y\Ý[ÛœÈŽˆ›Ü›X[^™YÜ]Y\Ý[ÛœËBˆCBƒBˆ]Z^ž™\ÈHØYÜ]Z^ž™\Ê
CBˆ]Z^ˆH]Z^ž™\Ë™Ù]
ÛÝ\œÙWÚY
CBˆYˆ]Z^ŽƒBˆ›Ü›X[^™YÜ]Y\Ý[ÛœÈH×CBˆ›ÜˆYH[ˆ[[Y\˜]J]Z^‹™Ù]
œ]Y\Ý[ÛœÈ‹×JKÝ\LJNƒBˆ]\HH›Ü›X[^™WÜ]Z^—Ü]Y\Ý[Û—Ý\JK™Ù]
\HŠKÛÝ\œÙWÚYXÛÝ\œÙWÚY]Y\Ý[Û—ÚYZY
CBˆYˆ]\H›Ý[ˆ]Y\Ý[Û•\KSÕTTÎƒBˆ\›ÙÙÙ\‹Ø\›š[™Ê•[œÝ\ÜY]Z^ˆ]Y\Ý[Ûˆ\NÈ›Ü˜Ú[™È][\WØÚÚXÙH‹^˜O^ÃBˆ˜ÛÝ\œÙWÚYŽˆÛÝ\œÙWÚYBˆœ]Y\Ý[Û—ÚYŽˆK™Ù]
šYŠHÜˆYBˆ\HŽˆ]\KBˆJCBˆ]\HH]Y\Ý[Û•\K“USTWÐÒÒPÑCBƒBˆ›Ü›X[^™YHÃBˆšYŽˆK™Ù]
šYŠHÜˆYBˆ\HŽˆ]\KBˆœ]Y\Ý[ÛˆŽˆK™Ù]
œ]Y\Ý[ÛˆŠHÜˆK™Ù]
^ŠHÜˆK™Ù]
œ›Û\ŠKBˆœ›Û\ŽˆK™Ù]
œ›Û\ŠHÜˆK™Ù]
œ]Y\Ý[ÛˆŠHÜˆK™Ù]
^ŠKBˆ›Ü[ÛœÈŽˆK™Ù]
›Ü[ÛœÈ‹×JKBˆœÚY™›HŽˆK™Ù]
œÚY™›H‹˜[ÙJKBˆCBƒBˆÈ\K\ÜXÚYšXÈ›Ü›X[^˜][ÛƒBˆYˆ]\HOH]Y\Ý[Û•\K“USWÔÑSPÕƒBˆ˜]×ØÛÜœ™XÝHK™Ù]
˜ÛÜœ™XÝŠHÜˆK™Ù]
˜ÛÜœ™XÝÚ[™^\ÈŠHÜˆK™Ù]
˜ÛÜœ™XÝÚ[™XÙ\ÈŠHÜˆ×CBˆYˆ\Ú[œÝ[˜ÙJ˜]×ØÛÜœ™XÝ
[ÝŠJNƒBˆ˜]×ØÛÜœ™XÝHÜ˜]×ØÛÜœ™XÝCBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝ—HHÚ[

H›Üˆ[ˆ˜]×ØÛÜœ™XÝYˆÝŠ
Kš\ÙYÚ]

WCBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K”ÒÔ•ÐS”ÕÑTŽƒBˆ˜]×Ý^HK™Ù]
˜ÛÜœ™XÝÝ^ŠHÜˆK™Ù]
˜ÛÜœ™XÝØ[œÝÙ\œÈŠHÜˆK™Ù]
˜ÛÜœ™XÝŠHÜˆˆƒBˆYˆ\Ú[œÝ[˜ÙJ˜]×Ý^ÝŠNƒBˆ^ÈHÝœÝš\

H›Üˆ[ˆ˜]×Ý^œÜ]
‹ŠHYˆœÝš\

WCBˆ[ÙNƒBˆ^ÈHÜÝŠ
KœÝš\

H›Üˆ[ˆ˜]×Ý^YˆÝŠ
KœÝš\

WCBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝÝ^—HH^ÃBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K“PUÒS‘ÎƒBˆZ\œÈHK™Ù]
œZ\œÈ‹×JCBˆ›Ü›X[^™YÈœZ\œÈ—HHZ\œÃBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K“Ô‘T’S‘ÎƒBˆ][\ÈHK™Ù]
š][\ÈŠHÜˆK™Ù]
›Ü[ÛœÈ‹×JCBˆ›Ü›X[^™YÈš][\È—HH][\ÃBˆÛÜœ™XÝÛÜ™\ˆHK™Ù]
˜ÛÜœ™XÝÛÜ™\ˆŠCBˆYˆÛÜœ™XÝÛÜ™\ˆ\È›Û™NƒBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝÛÜ™\ˆ—HH\Ý
˜[™ÙJ[Š][\ÊJJCBˆ[ÙNƒBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝÛÜ™\ˆ—HHÛÜœ™XÝÛÜ™\ƒBƒBˆ[Yˆ]\HOH]Y\Ý[Û•\K‘’SÐ“S’ÎƒBˆ^ÝÚ]Ø›[šÜÈHK™Ù]
^ÝÚ]Ø›[šÜÈŠHÜˆK™Ù]
œ›Û\ŠHÜˆK™Ù]
^ŠHÜˆˆƒBˆ›[šÜÈHK™Ù]
˜›[šÜÈ‹×JCBˆ›Ü›X[^™YÈ^ÝÚ]Ø›[šÜÈ—HH^ÝÚ]Ø›[šÜÃBˆ›Ü›X[^™YÈ˜›[šÜÈ—HH›[šÜÃBƒBˆ[ÙNƒBˆÈ][\HÚÚXÙHÈYKQ˜[ÙCBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝ—HH[
K™Ù]
˜ÛÜœ™XÝ‹
JCBƒBˆ›Ü›X[^™YÜ]Y\Ý[ÛœË˜\[™
›Ü›X[^™Y
CBƒBˆ™]\›ˆÃBˆ˜ÛÝ\œÙWÚYŽˆÛÝ\œÙWÚYBˆ]HŽˆ]Z^‹™Ù]
]H‹ÛÝ\œÙH]Z^ˆŠKBˆœ\Ü×ÜØÛÜ™HŽˆ]Z^‹™Ù]
œ\ÜÚ[™×ÜØÛÜ™H‹
KBˆœ]Y\Ý[ÛœÈŽˆ›Ü›X[^™YÜ]Y\Ý[ÛœËBˆCBˆ™]\›ˆ›Û™CBƒBƒB\œ›Ý]J‹Ø\KÝŒKÜ]Y\Ý[Û—Ý\\È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝŒWÜ]Y\Ý[Û—Ý\\Ê
NƒBˆˆˆ”™]\›ˆ[Ý\ÜY]Y\Ý[Ûˆ\\ÈÚ]X™[È›ÜˆRKˆˆˆƒBˆ\\×Û\ÝH×CBˆ›Üˆ]\H[ˆ]Y\Ý[Û•\KSÕTTÎƒBˆX™[ÈH]Y\Ý[Û•\K“P‘SË™Ù]
]\KÈ™[ˆŽˆ]\K™[Žˆ]\_JCBˆ\\×Û\Ý˜\[™
ÃBˆ\HŽˆ]\KBˆ›X™[Ù[ˆŽˆX™[Ë™Ù]
™[ˆ‹]\JKBˆ›X™[Ù[ŽˆX™[Ë™Ù]
™[‹]\JKBˆJCBˆÈÛÜžHHÙ[œÚX›HÜ™\ƒBˆÜ™\ˆHÃBˆ]Y\Ý[Û•\K“USTWÐÒÒPÑKBˆ]Y\Ý[Û•\K••QWÑSÑKBˆ]Y\Ý[Û•\K“USWÔÑSPÕBˆ]Y\Ý[Û•\K“PUÒS‘ËBˆ]Y\Ý[Û•\K“Ô‘T’S‘ËBˆ]Y\Ý[Û•\K‘’SÐ“S’ËBˆ]Y\Ý[Û•\K”ÒÔ•ÐS”ÕÑT‹BˆCBˆ\\×Û\ÝœÛÜ
Ù^O[[X™HˆÜ™\‹š[™^
È\H—JHYˆÈ\H—H[ˆÜ™\ˆ[ÙHNNJCBˆ™]\›ˆœÛÛšYžJÚÏUYK\\Ï]\\×Û\Ý
KŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKØÛÝ\œÙ\ËÏÝš[™Î˜ÛÝ\œÙWÚY‹Ü]Z^ˆ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝŒWÙÙ]Ü]Z^ŠÛÝ\œÙWÚYˆÝŠNƒBˆˆˆ”™]\›ˆH]Z^ˆ›ÜˆHÛÝ\œÙH
Ú]Ý]ÛÜœ™XÝ[œÝÙ\œÈ›ÜˆÝY[ÊKˆˆˆƒBˆ]Z^ˆHÙ]ØÛÝ\œÙWÜ]Z^ŠÛÝ\œÙWÚY
CBˆYˆ›Ý]Z^ŽƒBˆ™]\›ˆœÛÛšYžJ]Z^S›Û™KY\ÜØYÙOH“›È]Z^ˆ›Üˆ\ÈÛÝ\œÙHŠKŒBƒBˆØY™WÜ]Y\Ý[ÛœÈH×CBˆ[ÝÙYÝ\\ÈHÈ›][\WØÚÚXÙH‹YWÙ˜[ÙH‹›][WÜÙ[XÝ‹œÚÜØ[œÝÙ\ˆŸCBˆ›ÜˆYH[ˆ[[Y\˜]J]Z^‹™Ù]
œ]Y\Ý[ÛœÈ‹×JKÝ\LJNƒBˆ]\HH›Ü›X[^™WÜ]Z^—Ü]Y\Ý[Û—Ý\JK™Ù]
\HŠKÛÝ\œÙWÚYXÛÝ\œÙWÚY]Y\Ý[Û—ÚYZY
CBˆYˆ]\H›Ý[ˆ[ÝÙYÝ\\ÎƒBˆ\›ÙÙÙ\‹Ø\›š[™Ê•[œÝ\ÜY]Z^ˆ]Y\Ý[Ûˆ\NÈ›Ü˜Ú[™È][\WØÚÚXÙH‹^˜O^ÃBˆ˜ÛÝ\œÙWÚYŽˆÛÝ\œÙWÚYBˆœ]Y\Ý[Û—ÚYŽˆK™Ù]
šYŠHÜˆYBˆ\HŽˆ]\KBˆJCBˆ]\HH›][\WØÚÚXÙHƒBˆØY™WÜ]Y\Ý[ÛœË˜\[™
ÃBˆšYŽˆK™Ù]
šYŠKBˆœ]Y\Ý[ÛˆŽˆK™Ù]
œ]Y\Ý[ÛˆŠKBˆ›Ü[ÛœÈŽˆK™Ù]
›Ü[ÛœÈ‹×JKBˆ\HŽˆ]\CBˆJCBƒBˆ™]\›ˆœÛÛšYžJ]Z^^ÃBˆ˜ÛÝ\œÙWÚYŽˆÛÝ\œÙWÚYBˆ]HŽˆ]Z^‹™Ù]
]H‹ÛÝ\œÙH]Z^ˆŠKBˆœ\ÜÚ[™×ÜØÛÜ™HŽˆ]Z^‹™Ù]
œ\Ü×ÜØÛÜ™H‹
KBˆœ]Y\Ý[ÛœÈŽˆØY™WÜ]Y\Ý[ÛœÃBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KØÛÝ\œÙ\ËÏÝš[™Î˜ÛÝ\œÙWÚY‹Ü]Z^ˆ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØÛÝ\œÙ\×ÙÙ]Ü]Z^—Ø[X\ÊÛÝ\œÙWÚYˆÝŠNƒBˆˆˆ[X\È›Üˆ]Z^ˆ™]šY]˜[Ú]Ý]™\œÚ[Û™Y™Yš^ˆˆˆƒBˆ™]\›ˆ\WÝŒWÙÙ]Ü]Z^ŠÛÝ\œÙWÚY
CBƒBƒB\œ›Ý]J‹Ø\KÝŒKØÛÝ\œÙ\ËÏÝš[™Î˜ÛÝ\œÙWÚY‹Ü]Z^‹ÙY]‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÙÙ]Ü]Z^—Ù›Ü—ÙY]
ÛÝ\œÙWÚYˆÝŠNƒBˆˆˆ”™]\›ˆH]Z^ˆ›ÜˆY][™È
[˜ÛY\ÈÛÜœ™XÝ[œÝÙ\œÊKˆXXÚ\ˆÛ›KˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆXXÚ\ˆH
]K™Ù]
XXÚ\—ÝˆŠHÜˆˆŠKœÝš\

CBˆ]]ÜÙXÜ™]H
]K™Ù]
˜]]ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH
]K™Ù]
œ\ÜÜ˜\ÙHŠHÜˆˆŠKœÝš\

CBƒBˆYˆ›ÝXXÚ\ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™ÈXXÚ\ˆŠKBƒBˆÛÝ\œÙ\ÈHØYØÛÝ\œÙ\Ê
CBˆÛÝ\œÙHH™^

È›ÜˆÈ[ˆÛÝ\œÙ\ÈYˆË™Ù]
šYŠHOHÛÝ\œÙWÚY
K›Û™JCBˆYˆ›ÝÛÝ\œÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÛÝ\œÙH›Ý›Ý[™ŠKBˆYˆÛÝ\œÙK™Ù]
XXÚ\ˆŠHOHXXÚ\ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“›ÝHÛÝ\œÙHXXÚ\ˆŠKÃBƒBˆÚYÛ™YÝH]K™Ù]
œÚYÛ™YÝŠHÜˆ]K™Ù]
Ø[]ÝŒWÜÚYÛ™YÝŠCBˆÚË\œ›Ü—ÚÙ^HH˜[Y]WØÛÝ\œÙWØXÝÜ—Ø]]
XXÚ\‹]]ÜÙXÜ™]\ÜÜ˜\ÙKÚYÛ™YÝ^XÝYÝÏYˆÓÕT”ÑWÔURVŽžØÛÝ\œÙWÚYHŠCBˆYˆ›ÝÚÎƒBˆ™]\›ˆØÛÝ\œÙWØ]]Ù\œ›Ü—Ü™\ÜÛœÙJ\œ›Ü—ÚÙ^K•XXÚ\ˆŠCBƒBˆ]Z^ˆHØYÜ]Z^ž™\Ê
K™Ù]
ÛÝ\œÙWÚY
CBˆYˆ]Z^ŽƒBˆ›Ü›X[^™YÜ]Y\Ý[ÛœÈH×CBˆ[ÝÙYÝ\\ÈHÈ›][\WØÚÚXÙH‹YWÙ˜[ÙH‹›][WÜÙ[XÝ‹œÚÜØ[œÝÙ\ˆŸCBˆ›ÜˆYH[ˆ[[Y\˜]J]Z^‹™Ù]
œ]Y\Ý[ÛœÈ‹×JKÝ\LJNƒBˆ]\HH›Ü›X[^™WÜ]Z^—Ü]Y\Ý[Û—Ý\JK™Ù]
\HŠKÛÝ\œÙWÚYXÛÝ\œÙWÚY]Y\Ý[Û—ÚYZY
CBˆYˆ]\H›Ý[ˆ[ÝÙYÝ\\ÎƒBˆ\›ÙÙÙ\‹Ø\›š[™Ê•[œÝ\ÜY]Z^ˆ]Y\Ý[Ûˆ\NÈ›Ü˜Ú[™È][\WØÚÚXÙH‹^˜O^ÃBˆ˜ÛÝ\œÙWÚYŽˆÛÝ\œÙWÚYBˆœ]Y\Ý[Û—ÚYŽˆK™Ù]
šYŠHÜˆYBˆ\HŽˆ]\KBˆJCBˆ]\HH›][\WØÚÚXÙHƒBˆ›Ü›X[^™YHÃBˆšYŽˆK™Ù]
šYŠKBˆ\HŽˆ]\KBˆœ]Y\Ý[ÛˆŽˆK™Ù]
œ]Y\Ý[ÛˆŠKBˆœ]Y\Ý[Û—Ù[ŽˆK™Ù]
œ]Y\Ý[Û—Ù[ŠKBˆ›Ü[ÛœÈŽˆK™Ù]
›Ü[ÛœÈ‹×JKBˆ›Ü[Ûœ×Ù[ŽˆK™Ù]
›Ü[Ûœ×Ù[‹K™Ù]
›Ü[ÛœÈ‹×JJKBˆ™^[˜][ÛˆŽˆK™Ù]
™^[˜][Ûˆ‹ˆŠKÈXXÚ\‰ÜÈ^[˜][ÛƒBˆ™^[˜][Û—Ù[ŽˆK™Ù]
™^[˜][Û—Ù[‹K™Ù]
™^[˜][Ûˆ‹ˆŠJKBˆCBˆYˆ]\HOH›][WÜÙ[XÝŽƒBˆ˜]×ØÛÜœ™XÝHK™Ù]
˜ÛÜœ™XÝŠHÜˆK™Ù]
˜ÛÜœ™XÝÚ[™^\ÈŠHÜˆK™Ù]
˜ÛÜœ™XÝÚ[™XÙ\ÈŠHÜˆ×CBˆYˆ\Ú[œÝ[˜ÙJ˜]×ØÛÜœ™XÝ
[ÝŠJNƒBˆ˜]×ØÛÜœ™XÝHÜ˜]×ØÛÜœ™XÝCBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝ—HHÚ[

H›Üˆ[ˆ˜]×ØÛÜœ™XÝYˆÝŠ
Kš\ÙYÚ]

WCBˆ[Yˆ]\HOHœÚÜØ[œÝÙ\ˆŽƒBˆ˜]×Ý^HK™Ù]
˜ÛÜœ™XÝÝ^ŠHÜˆK™Ù]
˜ÛÜœ™XÝØ[œÝÙ\œÈŠHÜˆK™Ù]
˜ÛÜœ™XÝŠHÜˆˆƒBˆYˆ\Ú[œÝ[˜ÙJ˜]×Ý^ÝŠNƒBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝÝ^—HHÝœÝš\

H›Üˆ[ˆ˜]×Ý^œÜ]
‹ŠHYˆœÝš\

WCBˆ[ÙNƒBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝÝ^—HHÜÝŠ
KœÝš\

H›Üˆ[ˆ˜]×Ý^YˆÝŠ
KœÝš\

WCBˆ[ÙNƒBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝ—HHK™Ù]
˜ÛÜœ™XÝ‹
CBˆ›Ü›X[^™YÜ]Y\Ý[ÛœË˜\[™
›Ü›X[^™Y
CBˆ]Z^—Ü^[ØYH]Z^‹˜ÛÜJ
CBˆ]Z^—Ü^[ØYÈœ]Y\Ý[ÛœÈ—HH›Ü›X[^™YÜ]Y\Ý[ÛœÃBˆ™]\›ˆœÛÛšYžJ]Z^\]Z^—Ü^[ØY
KŒBƒBˆY]Y]WÜ]Z^ˆHÛÝ\œÙK™Ù]
›Y]Y]H‹ßJK™Ù]
œ]Z^ˆŠCBˆYˆ›ÝY]Y]WÜ]Z^ŽƒBˆ™]\›ˆœÛÛšYžJ]Z^S›Û™KY\ÜØYÙOH“›È]Z^ˆ›Üˆ\ÈÛÝ\œÙHŠKŒBƒBˆ›Ü›X[^™YÜ]Y\Ý[ÛœÈH×CBˆ[ÝÙYÝ\\ÈHÈ›][\WØÚÚXÙH‹YWÙ˜[ÙH‹›][WÜÙ[XÝ‹œÚÜØ[œÝÙ\ˆŸCBˆ›ÜˆYH[ˆ[[Y\˜]JY]Y]WÜ]Z^‹™Ù]
œ]Y\Ý[ÛœÈ‹×JKÝ\LJNƒBˆÜ[ÛœÈHK™Ù]
›Ü[ÛœÈ‹×JCBˆ]\HH›Ü›X[^™WÜ]Z^—Ü]Y\Ý[Û—Ý\JK™Ù]
\HŠKÛÝ\œÙWÚYXÛÝ\œÙWÚY]Y\Ý[Û—ÚYZY
CBˆYˆ]\H›Ý[ˆ[ÝÙYÝ\\ÎƒBˆ\›ÙÙÙ\‹Ø\›š[™Ê•[œÝ\ÜY]Z^ˆ]Y\Ý[Ûˆ\NÈ›Ü˜Ú[™È][\WØÚÚXÙH‹^˜O^ÃBˆ˜ÛÝ\œÙWÚYŽˆÛÝ\œÙWÚYBˆœ]Y\Ý[Û—ÚYŽˆK™Ù]
šYŠHÜˆYBˆ\HŽˆ]\KBˆJCBˆ]\HH›][\WØÚÚXÙHƒBˆ›Ü›X[^™YHÃBˆšYŽˆK™Ù]
šYŠHÜˆYBˆ\HŽˆ]\KBˆœ]Y\Ý[ÛˆŽˆK™Ù]
^ŠHÜˆK™Ù]
œ]Y\Ý[ÛˆŠKBˆœ]Y\Ý[Û—Ù[ŽˆK™Ù]
œ]Y\Ý[Û—Ù[ŠKBˆ›Ü[ÛœÈŽˆÜ[ÛœËBˆ›Ü[Ûœ×Ù[ŽˆK™Ù]
›Ü[Ûœ×Ù[‹Ü[ÛœÊKBˆCBˆYˆ]\HOH›][WÜÙ[XÝŽƒBˆ˜]×ØÛÜœ™XÝHK™Ù]
˜ÛÜœ™XÝŠHÜˆK™Ù]
˜ÛÜœ™XÝÚ[™^\ÈŠHÜˆK™Ù]
˜ÛÜœ™XÝÚ[™XÙ\ÈŠHÜˆ×CBˆYˆ\Ú[œÝ[˜ÙJ˜]×ØÛÜœ™XÝ
[ÝŠJNƒBˆ˜]×ØÛÜœ™XÝHÜ˜]×ØÛÜœ™XÝCBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝ—HHÚ[

H›Üˆ[ˆ˜]×ØÛÜœ™XÝYˆÝŠ
Kš\ÙYÚ]

WCBˆ[Yˆ]\HOHœÚÜØ[œÝÙ\ˆŽƒBˆ˜]×Ý^HK™Ù]
˜ÛÜœ™XÝÝ^ŠHÜˆK™Ù]
˜ÛÜœ™XÝØ[œÝÙ\œÈŠHÜˆK™Ù]
˜ÛÜœ™XÝŠHÜˆˆƒBˆYˆ\Ú[œÝ[˜ÙJ˜]×Ý^ÝŠNƒBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝÝ^—HHÝœÝš\

H›Üˆ[ˆ˜]×Ý^œÜ]
‹ŠHYˆœÝš\

WCBˆ[ÙNƒBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝÝ^—HHÜÝŠ
KœÝš\

H›Üˆ[ˆ˜]×Ý^YˆÝŠ
KœÝš\

WCBˆ[ÙNƒBˆ›Ü›X[^™YÈ˜ÛÜœ™XÝ—HH[
K™Ù]
˜ÛÜœ™XÝ‹K™Ù]
˜ÛÜœ™XÝÚ[™^‹
JJCBˆ›Ü›X[^™YÜ]Y\Ý[ÛœË˜\[™
›Ü›X[^™Y
CBƒBˆ]Z^—Ü^[ØYHÃBˆ˜ÛÝ\œÙWÚYŽˆÛÝ\œÙWÚYBˆ]HŽˆY]Y]WÜ]Z^‹™Ù]
]HŠHÜˆ
ÛÝ\œÙK™Ù]
]HŠHYˆÛÝ\œÙH[ÙHÛÝ\œÙHŠH
Èˆ]Z^ˆ‹Bˆ]WÙ[ŽˆY]Y]WÜ]Z^‹™Ù]
]WÙ[‹”]Z^ˆ3§3¬s®3«³¯3¬sá3¯óàˆŠKBˆœ\ÜÚ[™×ÜØÛÜ™HŽˆY]Y]WÜ]Z^‹™Ù]
œ\Ü×ÜØÛÜ™H‹Y]Y]WÜ]Z^‹™Ù]
œ\ÜÚ[™×ÜØÛÜ™H‹
JKBˆœ]Y\Ý[ÛœÈŽˆ›Ü›X[^™YÜ]Y\Ý[ÛœËBˆCBƒBˆ™]\›ˆœÛÛšYžJ]Z^\]Z^—Ü^[ØY
KŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKØÛÝ\œÙ\ËÏÝš[™Î˜ÛÝ\œÙWÚY‹Ü]Z^ˆ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWØÜ™X]WÜ]Z^ŠÛÝ\œÙWÚYˆÝŠNƒBˆˆˆÜ™X]HÜˆ\]HH]Z^ˆ›ÜˆHÛÝ\œÙKˆXXÚ\ˆÛ›KˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆXXÚ\ˆH
]K™Ù]
XXÚ\—ÝˆŠHÜˆˆŠKœÝš\

CBˆ]]ÜÙXÜ™]H
]K™Ù]
˜]]ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH
]K™Ù]
œ\ÜÜ˜\ÙHŠHÜˆˆŠKœÝš\

CBˆ]Y\Ý[ÛœÈH]K™Ù]
œ]Y\Ý[ÛœÈ‹×JCBƒBˆYˆ›ÝXXÚ\ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™ÈXXÚ\ˆŠKBƒBˆÈ™\šYžHÛÝ\œÙH^\ÝÈ[™XXÚ\ˆÝÛœÈ]BˆÛÝ\œÙ\ÈHØYØÛÝ\œÙ\Ê
CBˆÛÝ\œÙHH™^

È›ÜˆÈ[ˆÛÝ\œÙ\ÈYˆË™Ù]
šYŠHOHÛÝ\œÙWÚY
K›Û™JCBˆYˆ›ÝÛÝ\œÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÛÝ\œÙH›Ý›Ý[™ŠKBˆYˆÛÝ\œÙK™Ù]
XXÚ\ˆŠHOHXXÚ\ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“›ÝHÛÝ\œÙHXXÚ\ˆŠKÃBƒBˆÈ]][XØ]HXXÚ\ˆ
YØXÞHÙ[™ÜÙXÜ™]ÜˆØ[]ŒHÚYÛ™YXÝ[ÛŠCBˆÚYÛ™YÝH]K™Ù]
œÚYÛ™YÝŠHÜˆ]K™Ù]
Ø[]ÝŒWÜÚYÛ™YÝŠCBˆÚË\œ›Ü—ÚÙ^HH˜[Y]WØÛÝ\œÙWØXÝÜ—Ø]]
XXÚ\‹]]ÜÙXÜ™]\ÜÜ˜\ÙKÚYÛ™YÝ^XÝYÝÏYˆÓÕT”ÑWÔURVŽžØÛÝ\œÙWÚYHŠCBˆYˆ›ÝÚÎƒBˆ™]\›ˆØÛÝ\œÙWØ]]Ù\œ›Ü—Ü™\ÜÛœÙJ\œ›Ü—ÚÙ^K•XXÚ\ˆŠCBƒBˆÈUQTÕˆ˜[Y]H]Y\Ý[ÛœÈ›Ü›X]
PÔHÈYKQ˜[ÙJCBˆ˜[Y]YÜ]Y\Ý[ÛœÈH×CBˆ›ÜˆKH[ˆ[[Y\˜]J]Y\Ý[ÛœÊNƒBˆ]\HH›Ü›X[^™WÜ]Z^—Ü]Y\Ý[Û—Ý\JK™Ù]
\HŠKÛÝ\œÙWÚYXÛÝ\œÙWÚY]Y\Ý[Û—ÚYZH
ÈJCBˆ]Y\Ý[Û—Ý^HK™Ù]
œ]Y\Ý[ÛˆŠCBƒBˆYˆ›Ý]Y\Ý[Û—Ý^ƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOYˆ’[˜[Y]Y\Ý[ÛˆÞÚJÌ_NˆZ\ÜÚ[™È]Y\Ý[Ûˆ^ŠKBƒBˆ˜\ÙWÜ]Y\Ý[ÛˆHÃBˆšYŽˆH
ÈKBˆ\HŽˆ]\KBˆœ]Y\Ý[ÛˆŽˆ]Y\Ý[Û—Ý^Bˆœ]Y\Ý[Û—Ù[ŽˆK™Ù]
œ]Y\Ý[Û—Ù[‹]Y\Ý[Û—Ý^
KBˆÙZYÚŽˆ›Ø]
K™Ù]
ÙZYÚ‹KŒ
HÜˆKŒ
KBˆ™^[˜][ÛˆŽˆK™Ù]
™^[˜][Ûˆ‹ˆŠKÈXXÚ\‰ÜÈ^[˜][Ûˆ›ÜˆH[œÝÙ\ƒBˆ™^[˜][Û—Ù[ŽˆK™Ù]
™^[˜][Û—Ù[‹K™Ù]
™^[˜][Ûˆ‹ˆŠJHÈÜ™YZÈ^[˜][ÛƒBˆCBˆYˆ˜\ÙWÜ]Y\Ý[Û–ÈÙZYÚ—HHƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOYˆ”]Y\Ý[ÛˆÞÚJÌ_NˆÙZYÚ]\Ý™HˆŠKBƒBˆÈ˜[Y]H˜\ÙYÛˆ\CBˆYˆ]\HOH›][\WØÚÚXÙHŽƒBˆYˆ›ÝK™Ù]
›Ü[ÛœÈŠHÜˆK™Ù]
˜ÛÜœ™XÝŠH\È›Û™NƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOYˆ”]Y\Ý[ÛˆÞÚJÌ_Nˆ][\HÚÚXÙH™\]Z\™\ÈÜ[ÛœÈ[™ÛÜœ™XÝ[™^ŠKBˆ˜\ÙWÜ]Y\Ý[Û‹\]JÃBˆ›Ü[ÛœÈŽˆK™Ù]
›Ü[ÛœÈŠKBˆ›Ü[Ûœ×Ù[ŽˆK™Ù]
›Ü[Ûœ×Ù[‹K™Ù]
›Ü[ÛœÈŠJKBˆ˜ÛÜœ™XÝŽˆ[
K™Ù]
˜ÛÜœ™XÝŠJCBˆJCBˆ[Yˆ]\HOHYWÙ˜[ÙHŽƒBˆYˆK™Ù]
˜ÛÜœ™XÝŠH\È›Û™NƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOYˆ”]Y\Ý[ÛˆÞÚJÌ_NˆYKÙ˜[ÙH™\]Z\™\ÈÛÜœ™XÝ
ÜˆJHŠKBˆ˜\ÙWÜ]Y\Ý[Û‹\]JÃBˆ›Ü[ÛœÈŽˆÈ‘˜[ÙH‹•YH—KBˆ˜ÛÜœ™XÝŽˆ[
K™Ù]
˜ÛÜœ™XÝŠJCBˆJCBˆ[Yˆ]\HOH›][WÜÙ[XÝŽƒBˆÜ[ÛœÈHK™Ù]
›Ü[ÛœÈŠHÜˆ×CBˆ˜]×ØÛÜœ™XÝHK™Ù]
˜ÛÜœ™XÝŠHÜˆK™Ù]
˜ÛÜœ™XÝÚ[™^\ÈŠHÜˆK™Ù]
˜ÛÜœ™XÝÚ[™XÙ\ÈŠHÜˆ×CBˆYˆ\Ú[œÝ[˜ÙJ˜]×ØÛÜœ™XÝ
[ÝŠJNƒBˆ˜]×ØÛÜœ™XÝHÜ˜]×ØÛÜœ™XÝCBˆÛÜœ™XÝÝ˜[Y\ÈHÚ[

H›Üˆ[ˆ˜]×ØÛÜœ™XÝYˆÝŠ
Kš\ÙYÚ]

WCBˆYˆ›ÝÜ[ÛœÈÜˆ›ÝÛÜœ™XÝÝ˜[Y\ÎƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOYˆ”]Y\Ý[ÛˆÞÚJÌ_Nˆ][K\Ù[XÝ™\]Z\™\ÈÜ[ÛœÈ[™ÛÜœ™XÝ[™XÙ\ÈŠKBˆ˜\ÙWÜ]Y\Ý[Û‹\]JÃBˆ›Ü[ÛœÈŽˆÜ[ÛœËBˆ›Ü[Ûœ×Ù[ŽˆK™Ù]
›Ü[Ûœ×Ù[‹Ü[ÛœÊKBˆ˜ÛÜœ™XÝŽˆÛÜY
Ù]
ÛÜœ™XÝÝ˜[Y\ÊJKBˆJCBˆ[Yˆ]\HOHœÚÜØ[œÝÙ\ˆŽƒBˆ˜]×Ý^HK™Ù]
˜ÛÜœ™XÝÝ^ŠHÜˆK™Ù]
˜ÛÜœ™XÝØ[œÝÙ\œÈŠHÜˆK™Ù]
˜ÛÜœ™XÝŠHÜˆˆƒBˆYˆ\Ú[œÝ[˜ÙJ˜]×Ý^ÝŠNƒBˆ^ÈHÝœÝš\

H›Üˆ[ˆ˜]×Ý^œÜ]
‹ŠHYˆœÝš\

WCBˆ[ÙNƒBˆ^ÈHÜÝŠ
KœÝš\

H›Üˆ[ˆ˜]×Ý^YˆÝŠ
KœÝš\

WCBˆYˆ›Ý^ÎƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOYˆ”]Y\Ý[ÛˆÞÚJÌ_NˆÚÜ[œÝÙ\ˆ™\]Z\™\È^XÝY^ŠKBˆ˜\ÙWÜ]Y\Ý[Û‹\]JÃBˆ›Ü[ÛœÈŽˆ×KBˆ˜ÛÜœ™XÝÝ^Žˆ^ËBˆJCBˆ[ÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOYˆ”]Y\Ý[ÛˆÞÚJÌ_Nˆ[œÝ\ÜY\H	ÞÜ]\_IÈŠKBƒBˆ˜[Y]YÜ]Y\Ý[ÛœË˜\[™
˜\ÙWÜ]Y\Ý[ÛŠCBƒBˆÈ’VŒNˆØ]™H]Z^ˆÚ]]Z^—ÚY[™\]YØ]›ÜˆØXÚH\Ý[™ÃBˆ[\Ü]ZYBˆ]Z^ž™\ÈHØYÜ]Z^ž™\Ê
CBˆ^\Ý[™×Ü]Z^ˆH]Z^ž™\Ë™Ù]
ÛÝ\œÙWÚYßJCBˆ]Z^—ÚYH^\Ý[™×Ü]Z^‹™Ù]
œ]Z^—ÚY‹ÝŠ]ZY]ZY

JJCBƒBˆ]Z^ž™\ÖØÛÝ\œÙWÚYHHÃBˆœ]Z^—ÚYŽˆ]Z^—ÚYBˆ˜ÛÝ\œÙWÚYŽˆÛÝ\œÙWÚYBˆ]HŽˆ]K™Ù]
]H‹ÛÝ\œÙH]Z^ˆŠKBˆ]WÙ[Žˆ]K™Ù]
]WÙ[‹”]Z^ˆ3§3¬s®3«³¯3¬sá3¯óàˆŠKBˆœ\ÜÚ[™×ÜØÛÜ™HŽˆ[
]K™Ù]
œ\ÜÚ[™×ÜØÛÜ™H‹
JKBˆœ\Ü×Ý™\ÚÛÜØÛÜ™HŽˆ[
]K™Ù]
œ\Ü×Ý™\ÚÛÜØÛÜ™H‹]K™Ù]
œ\ÜÚ[™×ÜØÛÜ™H‹
JJKBˆœ]Y\Ý[ÛœÈŽˆ˜[Y]YÜ]Y\Ý[ÛœËBˆ˜Ü™X]YØ]Žˆ^\Ý[™×Ü]Z^‹™Ù]
˜Ü™X]YØ]‹[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JJKBˆ\]YØ]Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆ™\œÚ[ÛˆŽˆ^\Ý[™×Ü]Z^‹™Ù]
™\œÚ[Ûˆ‹
H
ÈCBˆCBˆØ]™WÜ]Z^ž™\Ê]Z^ž™\ÊCBƒBˆ\›ÙÙÙ\‹š[™›Êˆ”]Z^ˆØ]™Y›ÜˆÛÝ\œÙHØÛÝ\œÙWÚYNˆÛ[Š˜[Y]YÜ]Y\Ý[ÛœÊ_H]Y\Ý[ÛœË™\œÚ[ÛˆÜ]Z^ž™\ÖØÛÝ\œÙWÚYVÉÝ™\œÚ[Û‰×_HŠCBƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏHœÝXØÙ\ÜÈ‹Y\ÜØYÙOH”]Z^ˆØ]™YŠKŒCBƒBƒBˆÈ8¥ 8¥ 8¥ QHÚÙ[ˆ[\œÈ
Ù\™\‹\ÚYHY[]H™\šYšXØ][ÛŠH8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BƒB™YˆÜ™X]WÙYWÜÝY[ÝÚÙ[ŠÝY[ÚYÛÝ\œÙWÚYÙXÜ™]S›Û™JNƒBˆˆˆ’\ÜÝYH[ˆPPËTÒLMˆÚYÛ™YÚÙ[ˆš[™[™ÈHÝY[È[ˆ^XÝÛÝ\œÙKƒBˆÚÙ[ˆ›Ü›X]ˆÝY[ÚYŽÛÝ\œÙWÚYŽ^\žWÝÏŽ›Û˜ÙOŽÚYÛ˜]\™OƒBˆ˜[Y›ÜˆHÝ\‹ˆ›Û‹\™\^XX›H
›Û˜ÙH˜XÚÙY[ˆ\˜X›HÝ]JKˆ™]\›œÈ›Û™HYˆÙXÜ™]\È›ÝÛÛ™šYÝ\™YˆˆˆƒBˆÙXÈHÙXÜ™]ÜˆQWÔURV—ÔÑPÔ‘UBˆYˆ›ÝÙXÎƒBˆ™]\›ˆ›Û™CBˆYˆÛÝ\œÙWÚYOHŠˆŽƒBˆ™]\›ˆ›Û™CBˆ^\žHH[
[YK[YJ
JH
ÈÍŒBˆ›Û˜ÙHH]ZY]ZY

Kš^Bˆ^[ØYHˆžÜÝY[ÚYNžØÛÝ\œÙWÚYNžÙ^\ž_NžÛ›Û˜Ù_HƒBˆÚYÈHXXË›™]ÊÙXË™[˜ÛÙJ
K^[ØY™[˜ÛÙJ
K\ÚX‹œÚLMŠKš^YÙ\Ý

CBˆÝ]HHÛØYÙYWÝÚÙ[—ÜÝ]J
CBˆÝ]KœÙ]Y˜][
››Û˜Ù\È‹ßJVÛ›Û˜ÙWHH^\žCBˆÜØ]™WÙYWÝÚÙ[—ÜÝ]JÝ]JCBˆ™]\›ˆˆžÜÝY[ÚYNžØÛÝ\œÙWÚYNžÙ^\ž_NžÛ›Û˜Ù_NžÜÚYßHƒBƒBƒB™Yˆ™\šYžWÙYWÜÝY[ÝÚÙ[ŠÚÙ[‹^XÝYØÛÝ\œÙWÚYS›Û™KÙXÜ™]S›Û™JNƒBˆˆˆ•™\šYžHHÝY[ÚÙ[ˆ[™™]\›ˆHÝY[ÚYÜˆ›Û™HYˆ[˜[YÙ^\™YƒBˆ™Z™XÝÈÚ[Ø\™ÛÝ\œÙHÚÙ[œÈ[™™]›ÚÙYÝ[šÛ›ÝÛˆ›Û˜Ù\Ëˆ\Ù\È\˜X›HÝ]KˆˆˆƒBˆÙXÈHÙXÜ™]ÜˆQWÔURV—ÔÑPÔ‘UBˆYˆ›ÝÙXÎƒBˆ™]\›ˆ›Û™CBˆ\ÈH
ÚÙ[ˆÜˆˆŠKœÜ]
ŽˆŠCBˆYˆ[Š\ÊHOHNƒBˆ™]\›ˆ›Û™CBˆÝY[ÚYÛÝ\œÙWÚY^\žWÜÝ‹›Û˜ÙKÚYÈH\ÃBˆYˆÛÝ\œÙWÚYOHŠˆŽƒBˆ™]\›ˆ›Û™CBˆžNƒBˆ^\žHH[
^\žWÜÝŠCBˆ^Ù\˜[YQ\œ›ÜŽƒBˆ™]\›ˆ›Û™CBˆYˆ[YK[YJ
Hˆ^\žNƒBˆ™]\›ˆ›Û™CBˆ^XÝYHXXË›™]ÊÙXË™[˜ÛÙJ
KˆžÜÝY[ÚYNžØÛÝ\œÙWÚYNžÙ^\žWÜÝŸNžÛ›Û˜Ù_H‹™[˜ÛÙJ
K\ÚX‹œÚLMŠKš^YÙ\Ý

CBˆYˆ›ÝXXË˜ÛÛ\\™WÙYÙ\Ý
ÚYË^XÝY
NƒBˆ™]\›ˆ›Û™CBˆÝ]HHÛØYÙYWÝÚÙ[—ÜÝ]J
CBˆYˆ›Û˜ÙH[ˆÙ]
Ý]K™Ù]
œ™]›ÚÙY‹×JJNƒBˆ™]\›ˆ›Û™CBˆYˆ›Û˜ÙH›Ý[ˆÝ]K™Ù]
››Û˜Ù\È‹ßJNƒBˆ™]\›ˆ›Û™CBˆYˆ^XÝYØÛÝ\œÙWÚY[™ÛÝ\œÙWÚYOH^XÝYØÛÝ\œÙWÚYƒBˆ™]\›ˆ›Û™CBˆ™]\›ˆÝY[ÚYBƒBƒB™YˆÜ™X]WÙYWÝXXÚ\—ÝÚÙ[ŠXXÚ\—ÚYÛÝ\œÙWÚYÙXÜ™]S›Û™JNƒBˆˆˆ’\ÜÝYH[ˆPPËTÒLMˆÚYÛ™YÚÙ[ˆš[™[™ÈHXXÚ\ˆÈ[ˆ^XÝÛÝ\œÙKˆ˜[YZˆ\˜X›HÝ]KˆˆˆƒBˆÙXÈHÙXÜ™]ÜˆQWÔURV—ÔÑPÔ‘UBˆYˆ›ÝÙXÎƒBˆ™]\›ˆ›Û™CBˆYˆÛÝ\œÙWÚYOHŠˆŽƒBˆ™]\›ˆ›Û™CBˆ^\žHH[
[YK[YJ
JH
ÈÍŒBˆ›Û˜ÙHH]ZY]ZY

Kš^Bˆ^[ØYHˆXXÚ\ŽžÝXXÚ\—ÚYNžØÛÝ\œÙWÚYNžÙ^\ž_NžÛ›Û˜Ù_HƒBˆÚYÈHXXË›™]ÊÙXË™[˜ÛÙJ
K^[ØY™[˜ÛÙJ
K\ÚX‹œÚLMŠKš^YÙ\Ý

CBˆÝ]HHÛØYÙYWÝÚÙ[—ÜÝ]J
CBˆÝ]KœÙ]Y˜][
››Û˜Ù\È‹ßJVÛ›Û˜ÙWHH^\žCBˆÜØ]™WÙYWÝÚÙ[—ÜÝ]JÝ]JCBˆ™]\›ˆˆXXÚ\ŽžÝXXÚ\—ÚYNžØÛÝ\œÙWÚYNžÙ^\ž_NžÛ›Û˜Ù_NžÜÚYßHƒBƒBƒB™Yˆ™\šYžWÙYWÝXXÚ\—ÝÚÙ[ŠÚÙ[‹^XÝYØÛÝ\œÙWÚYS›Û™KÙXÜ™]S›Û™JNƒBˆˆˆ•™\šYžHHXXÚ\ˆÚÙ[ˆ[™™]\›ˆHXXÚ\—ÚYÜˆ›Û™HYˆ[˜[YÙ^\™YƒBˆ™Z™XÝÈÚ[Ø\™ÛÝ\œÙHÚÙ[œÈ[™™]›ÚÙYÝ[šÛ›ÝÛˆ›Û˜Ù\Ëˆ\Ù\È\˜X›HÝ]KˆˆˆƒBˆÙXÈHÙXÜ™]ÜˆQWÔURV—ÔÑPÔ‘UBˆYˆ›ÝÙXÎƒBˆ™]\›ˆ›Û™CBˆ\ÈH
ÚÙ[ˆÜˆˆŠKœÜ]
ŽˆŠCBˆYˆ[Š\ÊHOHˆÜˆ\ÖÌHOHXXÚ\ˆŽƒBˆ™]\›ˆ›Û™CBˆËXXÚ\—ÚYÛÝ\œÙWÚY^\žWÜÝ‹›Û˜ÙKÚYÈH\ÃBˆYˆÛÝ\œÙWÚYOHŠˆŽƒBˆ™]\›ˆ›Û™CBˆžNƒBˆ^\žHH[
^\žWÜÝŠCBˆ^Ù\˜[YQ\œ›ÜŽƒBˆ™]\›ˆ›Û™CBˆYˆ[YK[YJ
Hˆ^\žNƒBˆ™]\›ˆ›Û™CBˆ^XÝYHXXË›™]ÊÙXË™[˜ÛÙJ
KˆXXÚ\ŽžÝXXÚ\—ÚYNžØÛÝ\œÙWÚYNžÙ^\žWÜÝŸNžÛ›Û˜Ù_H‹™[˜ÛÙJ
K\ÚX‹œÚLMŠKš^YÙ\Ý

CBˆYˆ›ÝXXË˜ÛÛ\\™WÙYÙ\Ý
ÚYË^XÝY
NƒBˆ™]\›ˆ›Û™CBˆÝ]HHÛØYÙYWÝÚÙ[—ÜÝ]J
CBˆYˆ›Û˜ÙH[ˆÙ]
Ý]K™Ù]
œ™]›ÚÙY‹×JJNƒBˆ™]\›ˆ›Û™CBˆYˆ›Û˜ÙH›Ý[ˆÝ]K™Ù]
››Û˜Ù\È‹ßJNƒBˆ™]\›ˆ›Û™CBˆYˆ^XÝYØÛÝ\œÙWÚY[™ÛÝ\œÙWÚYOH^XÝYØÛÝ\œÙWÚYƒBˆ™]\›ˆ›Û™CBˆ™]\›ˆXXÚ\—ÚYBƒBƒB™YˆÜ™\]Z\™WÝXXÚ\—ÛÜ—ØYZ[ŠÛÝ\œÙK™\]Y\ÝÛØšŠNƒBˆˆˆÚXÚÈUXXÚ\‹UÚÙ[ˆXY\ˆÜˆPYZ[‹TÙXÜ™]›ÜˆÙ\™\‹\ÚYH]]ƒBˆ™]\›œÈ
XXÚ\—ÚY›Û™JHÛˆÝXØÙ\ÜËÜˆ
›Û™K\œ›Ü—Ü™\ÜÛœÙJHÛˆ˜Z[\™KƒBˆQRS—ÔÑPÔ‘U]\Ý™H›Û‹Y[\H›ÜˆHYZ[ˆž\\ÜÈÈÛÜšÈ
˜Z[XÛÜÙY
KˆˆˆƒBˆYZ[—ÜÙXÜ™]ÚXY\ˆH™\]Y\ÝÛØš‹šXY\œË™Ù]
–PYZ[‹TÙXÜ™]‹ˆŠCBˆYˆQRS—ÔÑPÔ‘U[™YZ[—ÜÙXÜ™]ÚXY\ˆ[™XXË˜ÛÛ\\™WÙYÙ\Ý
YZ[—ÜÙXÜ™]ÚXY\‹QRS—ÔÑPÔ‘U
NƒBˆ™]\›ˆ
—×ØYZ[—×È‹›Û™JCBˆXXÚ\—ÝÚÙ[ˆH™\]Y\ÝÛØš‹šXY\œË™Ù]
–UXXÚ\‹UÚÙ[ˆ‹ˆŠCBˆYˆ›ÝXXÚ\—ÝÚÙ[ŽƒBˆ™]\›ˆ
›Û™K
œÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•XXÚ\ˆÚÙ[ˆÜˆYZ[ˆÙXÜ™]™\]Z\™YŠKJJCBˆÛÝ\œÙWÚYHÛÝ\œÙK™Ù]
šYŠCBˆXXÚ\—ÚYH™\šYžWÙYWÝXXÚ\—ÝÚÙ[ŠXXÚ\—ÝÚÙ[‹^XÝYØÛÝ\œÙWÚYXÛÝ\œÙWÚY
CBˆYˆ›ÝXXÚ\—ÚYƒBˆ™]\›ˆ
›Û™K
œÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[YÜˆ^\™YXXÚ\ˆÚÙ[ˆŠKJJCBˆYˆXXÚ\—ÚYOHÛÝ\œÙK™Ù]
XXÚ\ˆŠNƒBˆ™]\›ˆ
›Û™K
œÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“›ÝHÛÝ\œÙHXXÚ\ˆŠKÊJCBˆ™]\›ˆ
XXÚ\—ÚY›Û™JCBƒBƒB\œ›Ý]J‹Ø\KÝŒKØÛÝ\œÙ\ËÏÝš[™Î˜ÛÝ\œÙWÚY‹Ü]Z^‹ÜÝX›Z]‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÜÝX›Z]Ü]Z^ŠÛÝ\œÙWÚYˆÝŠNƒBˆˆˆ”ÝX›Z]]Z^ˆ[œÝÙ\œÈ[™Ù]ØÛÜ™Kˆ™XÛÜ™È\ÜÚ[™ÈÝ]\ËˆˆˆƒBˆYˆ›ÝQWÔURV—ÔÑPÔ‘UƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH‘QWÔURV—ÔÑPÔ‘U›ÝÛÛ™šYÝ\™YŠKLÃBƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆÝY[ÝˆH
]K™Ù]
œÝY[ÝˆŠHÜˆˆŠKœÝš\

CBˆX\›™\—ÚYH
]K™Ù]
›X\›™\—ÚYŠHÜˆˆŠKœÝš\

CBˆ[œÝÙ\œÈH]K™Ù]
˜[œÝÙ\œÈ‹ßJCBƒBˆÈÙ\™\‹\ÚYHY[]H™\šYšXØ][ÛˆšXHTÝY[UÚÙ[ˆ
™\]Z\™Y›Üˆ[\Ù\œÊCBˆÝY[ÝÚÙ[ˆH™\]Y\ÝšXY\œË™Ù]
–TÝY[UÚÙ[ˆ‹ˆŠCBˆYˆ›ÝÝY[ÝÚÙ[ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH–TÝY[UÚÙ[ˆXY\ˆ™\]Z\™YŠKCBˆ™\šYšYYÚYH™\šYžWÙYWÜÝY[ÝÚÙ[ŠÝY[ÝÚÙ[‹^XÝYØÛÝ\œÙWÚYXÛÝ\œÙWÚY
CBˆYˆ›Ý™\šYšYYÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[Y^\™YÜˆÜ›Û™ËXÛÝ\œÙHÝY[ÚÙ[ˆŠKCBˆ›ÙWÚYHÝY[ÝˆÜˆX\›™\—ÚYBˆYˆ›ÙWÚY[™›ÙWÚYOH™\šYšYYÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•ÚÙ[ˆY[]HZ\ÛX]ÚŠKÃBˆÝY[H™\šYšYYÚYBƒBˆÈÚ[™ÛK]\ÙNˆÛÛœÝ[YHHÚÙ[ˆ›Û˜ÙHÛÈ]Ø[››Ý™H™\^YYBˆÚÙ[—Ü\ÈHÝY[ÝÚÙ[‹œÜ]
ŽˆŠCBˆYˆ[ŠÚÙ[—Ü\ÊHOHNƒBˆÚÙ[—Û›Û˜ÙHHÚÙ[—Ü\ÖÌ×CBˆYˆ›ÝØÛÛœÝ[YWÙYWÝÚÙ[—Û›Û˜ÙJÚÙ[—Û›Û˜ÙJNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•ÚÙ[ˆ[™XYHÛÛœÝ[YYŠKCBƒBˆÈÙ]]Z^ƒBˆ]Z^ˆHÙ]ØÛÝ\œÙWÜ]Z^ŠÛÝ\œÙWÚY
CBˆYˆ›Ý]Z^ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“›È]Z^ˆ›Üˆ\ÈÛÝ\œÙHŠKBƒBˆÈÚXÚÈ[œ›ÛY[BˆÛÝ\œÙ\ÈHØYØÛÝ\œÙ\Ê
CBˆÛÝ\œÙHH™^

È›ÜˆÈ[ˆÛÝ\œÙ\ÈYˆË™Ù]
šYŠHOHÛÝ\œÙWÚY
K›Û™JCBˆYˆ›ÝÛÝ\œÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÛÝ\œÙH›Ý›Ý[™ŠKBˆYˆÝY[›Ý[ˆÛÝ\œÙK™Ù]
œÝY[È‹×JNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“›Ý[œ›ÛYŠKÃBƒBˆÈUQTÕˆØ[Ý[]HØÛÜ™HÚ]Ý\Ü›Üˆ[]Y\Ý[Ûˆ\\È
[˜ÛY[™ÈX]Ú[™ËÜ™\š[™Ëš[Ø›[šÊCBˆ]Y\Ý[ÛœÈH]Z^‹™Ù]
œ]Y\Ý[ÛœÈ‹×JCBˆÝ[H[Š]Y\Ý[ÛœÊCBˆYˆÝ[OHƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH”]Z^ˆ\È›È]Y\Ý[ÛœÈŠKLBƒBˆÛÜœ™XÝHBˆÙZYÚYØÛÜœ™XÝHŒBˆÙZYÚYÝÝ[HŒBˆ™\Ý[ÈH×CBƒBˆ›ÜˆH[ˆ]Y\Ý[ÛœÎƒBˆZYHÝŠK™Ù]
šYŠJCBˆ]\HH›Ü›X[^™WÜ]Z^—Ü]Y\Ý[Û—Ý\JK™Ù]
\HŠKÛÝ\œÙWÚYXÛÝ\œÙWÚY]Y\Ý[Û—ÚY\K™Ù]
šYŠJCBˆ\Ù\—Ø[œÝÙ\ˆH[œÝÙ\œË™Ù]
ZY
CBˆWÝÙZYÚH›Ø]
K™Ù]
ÙZYÚ‹KŒ
HÜˆKŒ
CBˆYˆWÝÙZYÚHƒBˆWÝÙZYÚHKŒBˆÙZYÚYÝÝ[
ÏHWÝÙZYÚBƒBˆYˆ]\H›Ý[ˆ]Y\Ý[Û•\KSÕTTÎƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOYˆ•[œÝ\ÜY]Y\Ý[Ûˆ\H	ÞÜ]\_IÈŠKBƒBˆYˆ\Ù\—Ø[œÝÙ\ˆ\È›Û™NƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOYˆ“Z\ÜÚ[™È[œÝÙ\ˆ›Üˆ]Y\Ý[ÛˆÜZYHŠKBƒBˆÈ\ÙHÙ[˜[^™YÜ˜Y[™È[˜Ý[ÛƒBˆ\×ØÛÜœ™XÝÛÜœ™XÝØ[œÝÙ\ˆHÜ˜YWÜ]Y\Ý[ÛŠK\Ù\—Ø[œÝÙ\‹]\JCBƒBˆYˆ\×ØÛÜœ™XÝƒBˆÛÜœ™XÝ
ÏHCBˆÙZYÚYØÛÜœ™XÝ
ÏHWÝÙZYÚBƒBˆ™\Ý[Ë˜\[™
ÃBˆœ]Y\Ý[Û—ÚYŽˆZYBˆ\HŽˆ]\KBˆÙZYÚŽˆWÝÙZYÚBˆ˜ÛÜœ™XÝŽˆ\×ØÛÜœ™XÝBˆž[Ý\—Ø[œÝÙ\ˆŽˆ\Ù\—Ø[œÝÙ\‹Bˆ˜ÛÜœ™XÝØ[œÝÙ\ˆŽˆÛÜœ™XÝØ[œÝÙ\‹Bˆ™^[˜][ÛˆŽˆK™Ù]
™^[˜][Ûˆ‹ˆŠKÈXXÚ\‰ÜÈ^[˜][Ûˆ›ÜˆÝY[Bˆ™^[˜][Û—Ù[ŽˆK™Ù]
™^[˜][Û—Ù[‹K™Ù]
™^[˜][Ûˆ‹ˆŠJCBˆJCBƒBˆYˆÙZYÚYÝÝ[HƒBˆÙZYÚYÝÝ[H›Ø]
Ý[ÜˆJCBˆØÛÜ™HH›Ý[™

ÙZYÚYØÛÜœ™XÝÈÙZYÚYÝÝ[
H
ˆL
CBˆ\ÜÚ[™×ÜØÛÜ™HH[
]Z^‹™Ù]
œ\Ü×Ý™\ÚÛÜØÛÜ™H‹]Z^‹™Ù]
œ\Ü×ÜØÛÜ™H‹
JJCBˆ\ÜÙYHØÛÜ™HH\ÜÚ[™×ÜØÛÜ™CBƒBˆÈ™XÛÜ™]Z^ˆ][\Bˆ]Z^—Ø][\ÈHØYÚœÛÛŠÜËœ]š›Ú[ŠUWÑT‹œ]Z^—Ø][\ËšœÛÛˆŠKßJCBˆYˆÛÝ\œÙWÚY›Ý[ˆ]Z^—Ø][\ÎƒBˆ]Z^—Ø][\ÖØÛÝ\œÙWÚYHHßCBˆ]Z^—Ø][\ÖØÛÝ\œÙWÚYVÜÝY[HHÃBˆ˜ÛÛ\][Û—ÜÝ]\ÈŽˆ˜ÛÛ\]YˆYˆ\ÜÙY[ÙHš[˜ÛÛ\]H‹Bˆœ]Z^—ÜØÛÜ™HŽˆØÛÜ™KBˆœ\Ü×Ù˜Z[ÜÝ]\ÈŽˆœ\ÜÈˆYˆ\ÜÙY[ÙH™˜Z[‹Bˆ˜Ù\YšXØ]WÙ[YÚXš[]HŽˆ˜[ÙKBˆœ™]Ø\™Ù[YÚXš[]HŽˆ›ÛÛ
ÝY[ÝŠKBˆœØÛÜ™HŽˆØÛÜ™KBˆœ\ÜÙYŽˆ\ÜÙYBˆ˜][\ÈŽˆ]Z^—Ø][\Ë™Ù]
ÛÝ\œÙWÚYßJK™Ù]
ÝY[ßJK™Ù]
˜][\È‹
H
ÈKBˆ›\ÝØ][\Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆCBˆØ]™WÚœÛÛŠÜËœ]š›Ú[ŠUWÑT‹œ]Z^—Ø][\ËšœÛÛˆŠK]Z^—Ø][\ÊCBƒBˆÈ^[™ÛÛ\][Û‹Ü™\Ý[Ý]\ÈÚ]Ý]]]Ë\™]Ø\™\ÜÝX[˜ÙKƒBˆ]]×ØÛÛ\]YH˜[ÙCBˆ™]Ø\™ØÜ™Y]YH˜[ÙCBˆ™]Ø\™Ø[[Ý[HŒBˆ™]Ø\™ÝYH›Û™CBˆÙ\YšXØ]WÙ[YÚXš[]HH˜[ÙCBˆÙ\YšXØ]WÜÝ]\ÈH››ÝÙ[YÚX›HƒBˆ\Ü×Ù˜Z[ÜÝ]\ÈHœ\ÜÈˆYˆ\ÜÙY[ÙH™˜Z[ƒBˆÛÛ\][Û—ÜÝ]\ÈH˜ÛÛ\]YˆYˆ\ÜÙY[ÙHš[˜ÛÛ\]HƒBˆ™]Ø\™ØÛZ[XXš[]HH››ÝØÛZ[XX›HƒBƒBˆ[œ›ÛY[ÈHØYÙ[œ›ÛY[Ê
CBˆ[œ›ÛY[ËœÙ]Y˜][
ÛÝ\œÙWÚYßJKœÙ]Y˜][
ÝY[ßJCBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈœ]Z^—ÜØÛÜ™H—HHØÛÜ™CBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈœ\Ü×Ù˜Z[ÜÝ]\È—HH\Ü×Ù˜Z[ÜÝ]\ÃBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈ˜ÛÛ\][Û—ÜÝ]\È—HHÛÛ\][Û—ÜÝ]\ÃBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈœ™]Ø\™Ù[YÚXš[]H—HH™[YÚX›HˆYˆ›ÛÛ
ÝY[ÝŠH[ÙH››ÝÙ[YÚX›HƒBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈœ™]Ø\™Ù[YÚX›H—HH›ÛÛ
ÝY[ÝŠCBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈœ™]Ø\™ÜÛXÞH—HHÛÝ\œÙK™Ù]
œ™]Ø\™ÜÛXÞH‹›X[X[ØÛZ[HŠCBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈ˜Ù\YšXØ]WÝ[\]WÛ˜[YH—HHÛÝ\œÙK™Ù]
˜Ù\YšXØ]WÝ[\]WÛ˜[YHŠCBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈ˜Ù\YšXØ]WÚ\ÜÝY\—ÚY[]H—HHÛÝ\œÙK™Ù]
˜Ù\YšXØ]WÚ\ÜÝY\—ÚY[]HŠHÜˆÛÝ\œÙK™Ù]
XXÚ\ˆŠCBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈ[˜[ÚY—HHÛÝ\œÙK™Ù]
[˜[ÚYŠCBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈš[œÝ]][Û—ÚY—HHÛÝ\œÙK™Ù]
š[œÝ]][Û—ÚYŠCBƒBˆYˆ\ÜÙYƒBˆÈX\šÈ\È]Z^—Ü\ÜÙY[ˆÛÝ\œÙCBˆYˆœ]Z^—Ü\ÜÙYˆ›Ý[ˆÛÝ\œÙNƒBˆÛÝ\œÙVÈœ]Z^—Ü\ÜÙY—HH×CBˆYˆÝY[›Ý[ˆÛÝ\œÙVÈœ]Z^—Ü\ÜÙY—NƒBˆÛÝ\œÙVÈœ]Z^—Ü\ÜÙY—K˜\[™
ÝY[
CBƒBˆÈX\šÈÛÝ\œÙHÛÛ\]YBˆÛÝ\œÙKœÙ]Y˜][
˜ÛÛ\]Y‹×JCBˆYˆÝY[›Ý[ˆÛÝ\œÙVÈ˜ÛÛ\]Y—NƒBˆÛÝ\œÙVÈ˜ÛÛ\]Y—K˜\[™
ÝY[
CBƒBˆÈ\]H[œ›ÛY[ÈÝ]H
ÛÛ\][Ûˆ
ÈÛZ[XXš[]JK]È›Ý\ÜÝYH™]Ø\™È\™KƒBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈ˜ÛÛ\]Y—HHYCBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈ˜ÛÛ\]YØ]—HH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈœ]Z^—ÜØÛÜ™H—HHØÛÜ™CBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈœ\Ü×Ù˜Z[ÜÝ]\È—HH\Ü×Ù˜Z[ÜÝ]\ÃBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈœ™]Ø\™ÜÛXÞH—HHÛÝ\œÙK™Ù]
œ™]Ø\™ÜÛXÞH‹›X[X[ØÛZ[HŠCBˆYˆÛÝ\œÙK™Ù]
œ™]Ø\™ÜÛXÞHŠH[ˆÈXXÚ\—Ø\›Ý˜[‹˜YZ[—Ø\›Ý˜[ŸNƒBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈœ™]Ø\™ÜÛXÞWØ\›Ý™Y—HH˜[ÙCBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[HHÜ™Yœ™\ÚÙ[œ›ÛY[Ü™]Ø\™Ù›YÜÊ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[KÛÝ\œÙOXÛÝ\œÙJCBˆ™]Ø\™ØÛZ[XXš[]HH[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[K™Ù]
œ™]Ø\™ØÛZ[XXš[]H‹››ÝØÛZ[XX›HŠCBƒBˆ™\ÚÛH[
ÛÝ\œÙK™Ù]
˜Ù\YšXØ]WÝ™\ÚÛÜØÛÜ™H‹\ÜÚ[™×ÜØÛÜ™JHÜˆ\ÜÚ[™×ÜØÛÜ™JCBˆÙ\YšXØ]WÙ[YÚXš[]HH›ÛÛ
ÛÝ\œÙK™Ù]
˜Ù\YšXØ]WÙ[˜X›YŠJH[™ØÛÜ™HH™\ÚÛBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈ˜Ù\YšXØ]WÙ[YÚXš[]H—HHÙ\YšXØ]WÙ[YÚXš[]CBƒBˆØ]™WØÛÝ\œÙ\ÊÛÝ\œÙ\ÊCBˆ]]×ØÛÛ\]YHYCBˆ\›ÙÙÙ\‹š[™›Êˆ”UQTÕˆUUËPÓÓTUNˆÝY[ÜÝY[HÛÛ\]YÛÝ\œÙHØÛÝ\œÙWÚYHŠCBˆÛÛ\][ÛœÈHÛÝ\œÙKœÙ]Y˜][
˜ÛÛ\][ÛœÈ‹ßJCBˆš[ÜˆHÛÛ\][ÛœË™Ù]
ÝY[ßJCBˆÛÛ\][ÛœÖÜÝY[HHÃBˆ˜ÛÛ\]YŽˆYKBˆœ™]Ø\™ÜZYŽˆš[Ü‹™Ù]
œ™]Ø\™ÜZY‹˜[ÙJKBˆœ™]Ø\™ÝYŽˆš[Ü‹™Ù]
œ™]Ø\™ÝYŠKBˆ˜™\ÝÜØÛÜ™HŽˆX^
ØÛÜ™Kš[Ü‹™Ù]
˜™\ÝÜØÛÜ™H‹
JKBˆ˜ÛÛ\][Û—Ù]HŽˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆ˜Ù\YšXØ]WÙ[YÚXš[]HŽˆÙ\YšXØ]WÙ[YÚXš[]KBˆ˜Ù\YšXØ]WÜÝ]\ÈŽˆÙ\YšXØ]WÜÝ]\ËBˆCBˆØ]™WØÛÝ\œÙ\ÊÛÝ\œÙ\ÊCBƒBˆÈÙ\YšXØ]H
È™]Ø\™›YÜÈ™Yœ™\ÚY›Üˆ›Ý\ÜÈ[™˜Z[Ý]\ËƒBˆYˆ›Ý\ÜÙYƒBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[VÈ˜Ù\YšXØ]WÙ[YÚXš[]H—HH˜[ÙCBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[HHÜ™Yœ™\ÚÙ[œ›ÛY[Ü™]Ø\™Ù›YÜÊ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[KÛÝ\œÙOXÛÝ\œÙJCBˆ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[HHÜ™Yœ™\ÚØÙ\YšXØ]WÙ›YÜÊ[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[KÛÝ\œÙOXÛÝ\œÙJCBˆ™]Ø\™ØÛZ[XXš[]HH[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[K™Ù]
œ™]Ø\™ØÛZ[XXš[]H‹››ÝØÛZ[XX›HŠCBˆÙ\YšXØ]WÜÝ]\ÈH[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[K™Ù]
˜Ù\YšXØ]WÜÝ]\È‹››ÝÙ[˜X›YŠCBˆ™\Ý[ÜÝ]HHØZ[ØXØY[ZX×Ü™\Ý[ÜÝ]J[œ›ÛY[ÖØÛÝ\œÙWÚYVÜÝY[KÛÝ\œÙOXÛÝ\œÙJCBˆØ]™WÙ[œ›ÛY[Ê[œ›ÛY[ÊCBƒBˆ™]\›ˆœÛÛšYžJBˆÝ]\ÏHœÝXØÙ\ÜÈ‹BˆÛÛ\][Û—ÜÝ]\ÏXÛÛ\][Û—ÜÝ]\ËBˆ]Z^—ÜØÛÜ™O\ØÛÜ™KBˆ\Ü×Ù˜Z[ÜÝ]\Ï\\Ü×Ù˜Z[ÜÝ]\ËBˆÙ\YšXØ]WÙ[YÚXš[]OXÙ\YšXØ]WÙ[YÚXš[]KBˆÙ\YšXØ]WÜÝ]\ÏXÙ\YšXØ]WÜÝ]\ËBˆ™]Ø\™Ù[YÚXš[]OX›ÛÛ
ÝY[ÝŠKBˆ™]Ø\™ØÛZ[XXš[]O\™]Ø\™ØÛZ[XXš[]KBˆØÛÜ™O\ØÛÜ™KBˆÛÜœ™XÝXÛÜœ™XÝBˆÝ[]Ý[BˆÙZYÚYÝÝ[]ÙZYÚYÝÝ[BˆÙZYÚYØÛÜœ™XÝ]ÙZYÚYØÛÜœ™XÝBˆ\ÜÙY\\ÜÙYBˆ\ÜÚ[™×ÜØÛÜ™O\\ÜÚ[™×ÜØÛÜ™KBˆ™\Ý[Ï\™\Ý[ËBˆ]]×ØÛÛ\]YX]]×ØÛÛ\]YBˆ™]Ø\™ØÜ™Y]Y\™]Ø\™ØÜ™Y]YBˆ™]Ø\™Ø[[Ý[\™]Ø\™Ø[[Ý[Bˆ™]Ø\™ÝY\™]Ø\™ÝYBˆ™\Ý[ÜÝ]O\™\Ý[ÜÝ]CBˆ
KŒBƒBƒB\œ›Ý]J‹Ø\KÛ™KÜÝX›Z]Ü]Z^ˆ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ™WÜÝX›Z]Ü]Z^Š
NƒBˆˆˆ[X\ÈÈŒH]Z^ˆÝX›Z][™Ú[
^[™Y[Ù[›È]]Ë\™]Ø\™\ÜÝX[˜ÙJKˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆÛÝ\œÙWÚYH
]K™Ù]
˜ÛÝ\œÙWÚYŠHÜˆ]K™Ù]
šYŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝÛÝ\œÙWÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™ÈÛÝ\œÙWÚYŠKBˆ™]\›ˆ\WÝŒWÜÝX›Z]Ü]Z^ŠÛÝ\œÙWÚY
CBƒBƒB\œ›Ý]J‹Ø\KØÛÝ\œÙ\ËÜ]Z^‹ÜÝX›Z]‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØÛÝ\œÙ\×Ü]Z^—ÜÝX›Z]Ø[X\Ê
NƒBˆˆˆ[X\ÈÜ˜\\ˆ›ÜˆÝX›Z][™ÈÛÝ\œÙH]Z^ž™\ÈÚ]Ý]HŒH™Yš^ˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆÛÝ\œÙWÚYH
]K™Ù]
˜ÛÝ\œÙWÚYŠHÜˆ]K™Ù]
šYŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝÛÝ\œÙWÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™ÈÛÝ\œÙWÚYŠKBˆ™]\›ˆ\WÝŒWÜÝX›Z]Ü]Z^ŠÛÝ\œÙWÚY
CBƒBƒB\œ›Ý]J‹Ø\KÝŒKÙYKÝØ[]XÚ[[™ÙH‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÙYWÝØ[]ØÚ[[™ÙJ
NƒBˆˆˆ’\ÜÝYHHÙ\™\‹\ÚYKÚÜ[]™YÛ™K][YHÚYÛ™YÚ[[™ÙH›ÜˆØ[]]]ƒBˆ›Ý[™Îˆ\œÜÙKØ[]Y™\ÜËÛÝ\œÙWÚY^\žK›Û˜ÙKˆˆˆƒBˆYˆ›ÝQWÔURV—ÔÑPÔ‘UƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH‘QWÔURV—ÔÑPÔ‘U›ÝÛÛ™šYÝ\™YŠKLÃBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆØ[]ØY™\ÜÈH
]K™Ù]
Ø[]ØY™\ÜÈŠHÜˆˆŠKœÝš\

CBˆÛÝ\œÙWÚYH
]K™Ù]
˜ÛÝ\œÙWÚYŠHÜˆˆŠKœÝš\

CBˆ\œÜÙHH
]K™Ù]
œ\œÜÙHŠHÜˆÚÙ[—Ú\ÜÝX[˜ÙHŠKœÝš\

CBˆYˆ\œÜÙH›Ý[ˆ
ÚÙ[—Ú\ÜÝX[˜ÙH‹XXÚ\—ÝÚÙ[ˆŠNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[Y\œÜÙHŠKBˆYˆ›ÝØ[]ØY™\ÜÈÜˆ›ÝÛÝ\œÙWÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHØ[]ØY™\ÜÈ[™ÛÝ\œÙWÚY™\]Z\™YŠKBƒBˆÛÝ\œÙ\ÈHØYØÛÝ\œÙ\Ê
CBˆÛÝ\œÙHH™^

È›ÜˆÈ[ˆÛÝ\œÙ\ÈYˆË™Ù]
šYŠHOHÛÝ\œÙWÚY
K›Û™JCBˆYˆ›ÝÛÝ\œÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÛÝ\œÙH›Ý›Ý[™ŠKBˆYˆ\œÜÙHOHXXÚ\—ÝÚÙ[ˆŽƒBˆYˆÛÝ\œÙK™Ù]
XXÚ\ˆŠHOHØ[]ØY™\ÜÎƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“›ÝHÛÝ\œÙHXXÚ\ˆŠKÃBˆ[ÙNƒBˆYˆØ[]ØY™\ÜÈ›Ý[ˆÛÝ\œÙK™Ù]
œÝY[È‹×JNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“›Ý[œ›ÛY[ˆ\ÈÛÝ\œÙHŠKÃBƒBˆ›Û˜ÙHH]ZY]ZY

Kš^Bˆ^\žHH[
[YK[YJ
JH
ÈÌBˆÚ[[™ÙWÜ^[ØYHˆžÜ\œÜÙ_NžÝØ[]ØY™\ÜßNžØÛÝ\œÙWÚYNžÙ^\ž_NžÛ›Û˜Ù_HƒBˆÚ[[™ÙWÜÚYÈHXXË›™]ÊQWÔURV—ÔÑPÔ‘U™[˜ÛÙJ
KÚ[[™ÙWÜ^[ØY™[˜ÛÙJ
K\ÚX‹œÚLMŠKš^YÙ\Ý

CBƒBˆÚ[[™Ù\ÈHÛØYÝØ[]ØÚ[[™Ù\Ê
CBˆ›ÝÈH[YK[YJ
CBˆÚ[[™Ù\ÈHÚÎˆˆ›ÜˆËˆ[ˆÚ[[™Ù\Ëš][\Ê
HYˆ‹™Ù]
™^\žH‹
Hˆ›ÝßCBˆÚ[[™Ù\ÖÛ›Û˜ÙWHHÃBˆœ\œÜÙHŽˆ\œÜÙKBˆØ[]ØY™\ÜÈŽˆØ[]ØY™\ÜËBˆ˜ÛÝ\œÙWÚYŽˆÛÝ\œÙWÚYBˆ™^\žHŽˆ^\žKBˆ˜ÛÛœÝ[YYŽˆ˜[ÙKBˆCBˆÜØ]™WÝØ[]ØÚ[[™Ù\ÊÚ[[™Ù\ÊCBƒBˆ™]\›ˆœÛÛšYžJBˆÝ]\ÏH›ÚÈ‹BˆÚ[[™ÙOXÚ[[™ÙWÜ^[ØYBˆÚ[[™ÙWÜÚYÏXÚ[[™ÙWÜÚYËBˆ›Û˜ÙO[›Û˜ÙKBˆ^\™\×Ú[LÌBˆ
CBƒBƒB\œ›Ý]J‹Ø\KÝŒKØÛÝ\œÙ\ËÏÝš[™Î˜ÛÝ\œÙWÚY‹ÝÚÙ[‹Ú\ÜÝYH‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÚ\ÜÝYWÜÝY[ÝÚÙ[ŠÛÝ\œÙWÚY
NƒBˆˆˆ’\ÜÝYHHÛÝ\œÙK\ØÛÜYÝY[ÚÙ[‹ˆ™\]Z\™\È]][XØ]YY[]H
È[œ›ÛY[ƒBˆØ[]X\›™\œÎˆÙ\™\‹Z\ÜÝYYÚ[[™ÙH
ÈØ[]ÚYÛ˜]\™KƒBˆ[XZ[X\›™\œÎˆÙ\™\‹\ÚYH\ÜÝX[˜ÙHÛ›H
PYZ[‹TÙXÜ™]
KY[]Hœ›ÛHÙ\™\ˆÙ\ÜÚ[Û‹ˆˆˆƒBˆYˆ›ÝQWÔURV—ÔÑPÔ‘UƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH‘QWÔURV—ÔÑPÔ‘U›ÝÛÛ™šYÝ\™YŠKLÃBƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆÝY[ÚYH
]K™Ù]
œÝY[ÝˆŠHÜˆ]K™Ù]
›X\›™\—ÚYŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝÝY[ÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHœÝY[ÝˆÜˆX\›™\—ÚY™\]Z\™YŠKBƒBˆØ[]Ü›ÛÙˆH]K™Ù]
Ø[]Ü›ÛÙˆŠCBˆYˆÝY[ÚYœÝ\ÝÚ]
•ˆŠHÜˆÝY[ÚYœÝ\ÝÚ]
™YˆŠNƒBˆÈØ[]X\›™\Žˆ™\]Z\™HÙ\™\‹Z\ÜÝYYÛ™K][YHÚ[[™ÙH
ÈØ[]ÚYÛ˜]\™CBˆYˆ›ÝØ[]Ü›ÛÙˆÜˆ›Ý\Ú[œÝ[˜ÙJØ[]Ü›ÛÙ‹XÝ
NƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•Ø[]X\›™\œÈ]\Ý›ÝšYHØ[]Ü›ÛÙˆÚ]HÙ\™\‹Z\ÜÝYYÚ[[™ÙHŠKCBˆÚ[[™ÙWÛ›Û˜ÙHH
Ø[]Ü›ÛÙ‹™Ù]
˜Ú[[™ÙWÛ›Û˜ÙHŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝÚ[[™ÙWÛ›Û˜ÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHØ[]Ü›ÛÙ‹˜Ú[[™ÙWÛ›Û˜ÙH™\]Z\™Y
Ø[Ø\KÝŒKÙYKÝØ[]XÚ[[™ÙHš\œÝ
HŠKCBˆÚ[[™Ù\ÈHÛØYÝØ[]ØÚ[[™Ù\Ê
CBˆÚ[[™ÙHHÚ[[™Ù\Ë™Ù]
Ú[[™ÙWÛ›Û˜ÙJCBˆYˆ›ÝÚ[[™ÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•[šÛ›ÝÛˆÜˆ^\™YÚ[[™ÙHŠKCBˆYˆÚ[[™ÙK™Ù]
˜ÛÛœÝ[YYŠNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÚ[[™ÙH[™XYH\ÙYŠKCBˆYˆ[YK[YJ
HˆÚ[[™ÙK™Ù]
™^\žH‹
NƒBˆÚ[[™Ù\ËœÜ
Ú[[™ÙWÛ›Û˜ÙK›Û™JCBˆÜØ]™WÝØ[]ØÚ[[™Ù\ÊÚ[[™Ù\ÊCBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÚ[[™ÙH^\™YŠKCBˆYˆÚ[[™ÙK™Ù]
Ø[]ØY™\ÜÈŠHOHÝY[ÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÚ[[™ÙH›Ý›Ý[™È\ÈØ[]ŠKÃBˆYˆÚ[[™ÙK™Ù]
˜ÛÝ\œÙWÚYŠHOHÛÝ\œÙWÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÚ[[™ÙH›Ý›Ý[™È\ÈÛÝ\œÙHŠKÃBˆYˆÚ[[™ÙK™Ù]
œ\œÜÙHŠHOHÚÙ[—Ú\ÜÝX[˜ÙHŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÚ[[™ÙH\œÜÙHZ\ÛX]ÚŠKÃBˆÈ™\šYžHØ[]ÚYÛ˜]\™CBˆžNƒBˆ[\ÜØ[]ÝŒWÜ›ÙXÝ[Û—Ùš[˜[\ÈØ[]ÝŒWÜ›ÙBˆ›ÛÙ—Ùœ›ÛHH
Ø[]Ü›ÛÙ‹™Ù]
™œ›ÛHŠHÜˆˆŠKœÝš\

CBˆYˆ›ÛÙ—Ùœ›ÛHOHÝY[ÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHØ[]Ü›ÛÙ‹™œ›ÛHÙ\È›ÝX]ÚÝY[Y[]HŠKÃBˆ›Üˆ™\šYšY\ˆ[ˆ
BˆØ[]ÝŒWÜ›Ù™\šYžWÜ™\]Z\™YÙšY[ËBˆØ[]ÝŒWÜ›Ù™\šYžWÛ›×Ù›Ü˜šY[—ÙšY[ËBˆØ[]ÝŒWÜ›Ù™\šYžWÙXÙØWÜÚYÛ˜]\™KBˆØ[]ÝŒWÜ›Ù™\šYžWÜX›XÚÙ^WÛX]Ú\×ØY™\ÜËBˆØ[]ÝŒWÜ›Ù™\šYžWÝ[Y\Ý[\Bˆ
NƒBˆYˆ™\šYšY\ˆ\ÈØ[]ÝŒWÜ›Ù™\šYžWÝ[Y\Ý[\ƒBˆÚË\œˆH™\šYšY\ŠØ[]Ü›ÛÙ‹™Ù]
[Y\Ý[\ŠJCBˆ[ÙNƒBˆÚË\œˆH™\šYšY\ŠØ[]Ü›ÛÙŠCBˆYˆ›ÝÚÎƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[YØ[]›ÛÙˆŠKCBˆ^Ù\[\Ü\œ›ÜŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•Ø[]™\šYšXØ][Ûˆ[˜]˜Z[X›HŠKLÃBˆÈÛÛœÝ[YHÚ[[™ÙH
Û™K][YH\ÙJCBˆÚ[[™Ù\ÖØÚ[[™ÙWÛ›Û˜ÙWVÈ˜ÛÛœÝ[YY—HHYCBˆÜØ]™WÝØ[]ØÚ[[™Ù\ÊÚ[[™Ù\ÊCBˆ[ÙNƒBˆÈ[XZ[X\›™\ŽˆY[]H\š]™Yœ›ÛH]][XØ]YÙ\™\ˆÙ\ÜÚ[Û‹ƒBˆÈÛ›HHÙ\™\‹ØYZ[ˆØ[ˆ\ÜÝYHÚÙ[œÈ›Üˆ[XZ[X\›™\œËƒBˆYZ[—ÚXY\ˆH™\]Y\ÝšXY\œË™Ù]
–PYZ[‹TÙXÜ™]‹ˆŠCBˆYˆ›ÝQRS—ÔÑPÔ‘UÜˆ›ÝYZ[—ÚXY\ˆÜˆ›ÝXXË˜ÛÛ\\™WÙYÙ\Ý
YZ[—ÚXY\‹QRS—ÔÑPÔ‘U
NƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH‘[XZ[X\›™\ˆÚÙ[œÈ™\]Z\™HÙ\™\‹\ÚYH\ÜÝX[˜ÙHšXHPYZ[‹TÙXÜ™]ŠKCBƒBˆÛÝ\œÙ\ÈHØYØÛÝ\œÙ\Ê
CBˆÛÝ\œÙHH™^

È›ÜˆÈ[ˆÛÝ\œÙ\ÈYˆË™Ù]
šYŠHOHÛÝ\œÙWÚY
K›Û™JCBˆYˆ›ÝÛÝ\œÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÛÝ\œÙH›Ý›Ý[™ŠKBˆYˆÝY[ÚY›Ý[ˆÛÝ\œÙK™Ù]
œÝY[È‹×JNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“›Ý[œ›ÛY[ˆ\ÈÛÝ\œÙHŠKÃBƒBˆØÛX[\Ù^\™YÛ›Û˜Ù\Ê
CBˆÚÙ[ˆHÜ™X]WÙYWÜÝY[ÝÚÙ[ŠÝY[ÚYÛÝ\œÙWÚYXÛÝ\œÙWÚY
CBˆYˆ›ÝÚÙ[ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•ÚÙ[ˆÜ™X][Ûˆ˜Z[YŠKLBˆ™]\›ˆœÛÛšYžJÝ]\ÏH›ÚÈ‹ÚÙ[]ÚÙ[‹^\™\×Ú[LÍŒ
CBƒBƒB\œ›Ý]J‹Ø\KÝŒKØÛÝ\œÙ\ËÏÝš[™Î˜ÛÝ\œÙWÚY‹ÝXXÚ\‹]ÚÙ[‹Ú\ÜÝYH‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÚ\ÜÝYWÝXXÚ\—ÝÚÙ[ŠÛÝ\œÙWÚY
NƒBˆˆˆ’\ÜÝYHHÛÝ\œÙK\ØÛÜYXXÚ\ˆÚÙ[‹ˆ™\]Z\™\ÈÙ\™\‹Z\ÜÝYYÚ[[™ÙH
ÈØ[]›ÛÙˆ
ÈÛÝ\œÙHÝÛ™\œÚ\ˆˆˆƒBˆYˆ›ÝQWÔURV—ÔÑPÔ‘UƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH‘QWÔURV—ÔÑPÔ‘U›ÝÛÛ™šYÝ\™YŠKLÃBƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆXXÚ\—ÚYH
]K™Ù]
XXÚ\—ÝˆŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝXXÚ\—ÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHXXÚ\—Ýˆ™\]Z\™YŠKBƒBˆØ[]Ü›ÛÙˆH]K™Ù]
Ø[]Ü›ÛÙˆŠCBˆYˆ›ÝØ[]Ü›ÛÙˆÜˆ›Ý\Ú[œÝ[˜ÙJØ[]Ü›ÛÙ‹XÝ
NƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•XXÚ\œÈ]\Ý›ÝšYHØ[]Ü›ÛÙˆÚ]HÙ\™\‹Z\ÜÝYYÚ[[™ÙHŠKCBƒBˆÈ™\šYžHÙ\™\‹Z\ÜÝYYÚ[[™ÙH
Û™K][YK\œÜÙKX›Ý[™
CBˆÚ[[™ÙWÛ›Û˜ÙHH
Ø[]Ü›ÛÙ‹™Ù]
˜Ú[[™ÙWÛ›Û˜ÙHŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝÚ[[™ÙWÛ›Û˜ÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHØ[]Ü›ÛÙ‹˜Ú[[™ÙWÛ›Û˜ÙH™\]Z\™Y
Ø[Ø\KÝŒKÙYKÝØ[]XÚ[[™ÙHš\œÝ
HŠKCBˆÚ[[™Ù\ÈHÛØYÝØ[]ØÚ[[™Ù\Ê
CBˆÚ[[™ÙHHÚ[[™Ù\Ë™Ù]
Ú[[™ÙWÛ›Û˜ÙJCBˆYˆ›ÝÚ[[™ÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•[šÛ›ÝÛˆÜˆ^\™YÚ[[™ÙHŠKCBˆYˆÚ[[™ÙK™Ù]
˜ÛÛœÝ[YYŠNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÚ[[™ÙH[™XYH\ÙYŠKCBˆYˆ[YK[YJ
HˆÚ[[™ÙK™Ù]
™^\žH‹
NƒBˆÚ[[™Ù\ËœÜ
Ú[[™ÙWÛ›Û˜ÙK›Û™JCBˆÜØ]™WÝØ[]ØÚ[[™Ù\ÊÚ[[™Ù\ÊCBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÚ[[™ÙH^\™YŠKCBˆYˆÚ[[™ÙK™Ù]
Ø[]ØY™\ÜÈŠHOHXXÚ\—ÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÚ[[™ÙH›Ý›Ý[™È\ÈØ[]ŠKÃBˆYˆÚ[[™ÙK™Ù]
˜ÛÝ\œÙWÚYŠHOHÛÝ\œÙWÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÚ[[™ÙH›Ý›Ý[™È\ÈÛÝ\œÙHŠKÃBˆYˆÚ[[™ÙK™Ù]
œ\œÜÙHŠHOHXXÚ\—ÝÚÙ[ˆŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÚ[[™ÙH\œÜÙHZ\ÛX]ÚŠKÃBƒBˆÈ™\šYžHØ[]ÚYÛ˜]\™CBˆžNƒBˆ[\ÜØ[]ÝŒWÜ›ÙXÝ[Û—Ùš[˜[\ÈØ[]ÝŒWÜ›ÙBˆ›ÛÙ—Ùœ›ÛHH
Ø[]Ü›ÛÙ‹™Ù]
™œ›ÛHŠHÜˆˆŠKœÝš\

CBˆYˆ›ÛÙ—Ùœ›ÛHOHXXÚ\—ÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHØ[]Ü›ÛÙ‹™œ›ÛHÙ\È›ÝX]ÚXXÚ\ˆY[]HŠKÃBˆ›Üˆ™\šYšY\ˆ[ˆ
BˆØ[]ÝŒWÜ›Ù™\šYžWÜ™\]Z\™YÙšY[ËBˆØ[]ÝŒWÜ›Ù™\šYžWÛ›×Ù›Ü˜šY[—ÙšY[ËBˆØ[]ÝŒWÜ›Ù™\šYžWÙXÙØWÜÚYÛ˜]\™KBˆØ[]ÝŒWÜ›Ù™\šYžWÜX›XÚÙ^WÛX]Ú\×ØY™\ÜËBˆØ[]ÝŒWÜ›Ù™\šYžWÝ[Y\Ý[\Bˆ
NƒBˆYˆ™\šYšY\ˆ\ÈØ[]ÝŒWÜ›Ù™\šYžWÝ[Y\Ý[\ƒBˆÚË\œˆH™\šYšY\ŠØ[]Ü›ÛÙ‹™Ù]
[Y\Ý[\ŠJCBˆ[ÙNƒBˆÚË\œˆH™\šYšY\ŠØ[]Ü›ÛÙŠCBˆYˆ›ÝÚÎƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[YØ[]›ÛÙˆŠKCBˆ^Ù\[\Ü\œ›ÜŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•Ø[]™\šYšXØ][Ûˆ[˜]˜Z[X›HŠKLÃBƒBˆÈÛÛœÝ[YHÚ[[™ÙH
Û™K][YH\ÙJCBˆÚ[[™Ù\ÖØÚ[[™ÙWÛ›Û˜ÙWVÈ˜ÛÛœÝ[YY—HHYCBˆÜØ]™WÝØ[]ØÚ[[™Ù\ÊÚ[[™Ù\ÊCBƒBˆÛÝ\œÙ\ÈHØYØÛÝ\œÙ\Ê
CBˆÛÝ\œÙHH™^

È›ÜˆÈ[ˆÛÝ\œÙ\ÈYˆË™Ù]
šYŠHOHÛÝ\œÙWÚY
K›Û™JCBˆYˆ›ÝÛÝ\œÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÛÝ\œÙH›Ý›Ý[™ŠKBˆYˆÛÝ\œÙK™Ù]
XXÚ\ˆŠHOHXXÚ\—ÚYƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“›ÝHÛÝ\œÙHXXÚ\ˆŠKÃBƒBˆØÛX[\Ù^\™YÛ›Û˜Ù\Ê
CBˆÚÙ[ˆHÜ™X]WÙYWÝXXÚ\—ÝÚÙ[ŠXXÚ\—ÚYÛÝ\œÙWÚYXÛÝ\œÙWÚY
CBˆYˆ›ÝÚÙ[ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•ÚÙ[ˆÜ™X][Ûˆ˜Z[YŠKLBˆ™]\›ˆœÛÛšYžJÝ]\ÏH›ÚÈ‹ÚÙ[]ÚÙ[‹^\™\×Ú[LÍŒ
CBƒBƒB\œ›Ý]J‹Ø\KÝŒKÙYKÝÚÙ[‹Ü™]›ÚÙH‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÙYWÜ™]›ÚÙWÝÚÙ[Š
NƒBˆˆˆ”™]›ÚÙH[ˆ\ÜÝYYQHÚÙ[ˆžH]È›Û˜ÙKˆYZ[‹[Û›Kˆ\˜X›HÝ]KˆˆˆƒBˆYˆ›ÝQWÔURV—ÔÑPÔ‘UƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH‘QWÔURV—ÔÑPÔ‘U›ÝÛÛ™šYÝ\™YŠKLÃBˆYˆ›ÝQRS—ÔÑPÔ‘UƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHQRS—ÔÑPÔ‘U›ÝÛÛ™šYÝ\™YŠKLÃBˆYZ[—ÜÙXÜ™]ÚXY\ˆH™\]Y\ÝšXY\œË™Ù]
–PYZ[‹TÙXÜ™]‹ˆŠCBˆYˆ›ÝYZ[—ÜÙXÜ™]ÚXY\ˆÜˆ›ÝXXË˜ÛÛ\\™WÙYÙ\Ý
YZ[—ÜÙXÜ™]ÚXY\‹QRS—ÔÑPÔ‘U
NƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHYZ[ˆ]][XØ][Ûˆ™\]Z\™YŠKCBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ›Û˜ÙHH
]K™Ù]
››Û˜ÙHŠHÜˆˆŠKœÝš\

CBˆYˆ›Ý›Û˜ÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH››Û˜ÙH™\]Z\™YŠKBˆÝ]HHÛØYÙYWÝÚÙ[—ÜÝ]J
CBˆ™]›ÚÙYHÙ]
Ý]K™Ù]
œ™]›ÚÙY‹×JJCBˆ™]›ÚÙY˜Y
›Û˜ÙJCBˆÝ]VÈœ™]›ÚÙY—HH\Ý
™]›ÚÙY
CBˆÝ]K™Ù]
››Û˜Ù\È‹ßJKœÜ
›Û˜ÙK›Û™JCBˆÜØ]™WÙYWÝÚÙ[—ÜÝ]JÝ]JCBˆ™]\›ˆœÛÛšYžJÝ]\ÏH›ÚÈ‹Y\ÜØYÙOH•ÚÙ[ˆ™]›ÚÙYŠCBƒBƒB\œ›Ý]J‹Ø\KÝŒKØÛÝ\œÙ\ËÏÝš[™Î˜ÛÝ\œÙWÚY‹Ü]Z^‹ÜÝ]\ËÏÝš[™ÎœÝY[ˆ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝŒWÜ]Z^—ÜÝ]\ÊÛÝ\œÙWÚYˆÝ‹ÝY[ˆÝŠNƒBˆˆˆÚXÚÈYˆHÝY[\È\ÜÙYH]Z^‹ˆˆˆƒBˆ]Z^—Ø][\ÈHØYÚœÛÛŠÜËœ]š›Ú[ŠUWÑT‹œ]Z^—Ø][\ËšœÛÛˆŠKßJCBˆ][\H]Z^—Ø][\Ë™Ù]
ÛÝ\œÙWÚYßJK™Ù]
ÝY[ßJCBƒBˆ™]\›ˆœÛÛšYžJBˆ\×Ø][\YX›ÛÛ
][\
KBˆ\ÜÙYX][\™Ù]
œ\ÜÙY‹˜[ÙJKBˆØÛÜ™OX][\™Ù]
œØÛÜ™H‹
KBˆ][\ÏX][\™Ù]
˜][\È‹
KBˆÛÛ\][Û—ÜÝ]\ÏX][\™Ù]
˜ÛÛ\][Û—ÜÝ]\ÈŠKBˆ]Z^—ÜØÛÜ™OX][\™Ù]
œ]Z^—ÜØÛÜ™H‹][\™Ù]
œØÛÜ™H‹
JKBˆ\Ü×Ù˜Z[ÜÝ]\ÏX][\™Ù]
œ\Ü×Ù˜Z[ÜÝ]\ÈŠKBˆÙ\YšXØ]WÙ[YÚXš[]OX][\™Ù]
˜Ù\YšXØ]WÙ[YÚXš[]H‹˜[ÙJKBˆ™]Ø\™Ù[YÚXš[]OX][\™Ù]
œ™]Ø\™Ù[YÚXš[]H‹˜[ÙJCBˆ
KŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKØÛÝ\œÙ\ËÏÝš[™Î˜ÛÝ\œÙWÚY‹ÝXXÚ\—Ù\Ú›Ø\™‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝŒWØÛÝ\œÙWÝXXÚ\—Ù\Ú›Ø\™
ÛÝ\œÙWÚYˆÝŠNƒBˆˆˆ”™]\›ˆ\‹\ÝY[Ý]\È›ÜˆHXXÚ\ˆ\Ú›Ø\™
Z][Û‹ØÛÜ™K™]Ø\™
KˆˆˆƒBˆXXÚ\ˆH
™\]Y\Ý˜\™ÜË™Ù]
XXÚ\ˆŠHÜˆˆŠKœÝš\

CBƒBˆÛÝ\œÙ\ÈHØYØÛÝ\œÙ\Ê
CBˆÛÝ\œÙHH™^

È›ÜˆÈ[ˆÛÝ\œÙ\ÈYˆË™Ù]
šYŠHOHÛÝ\œÙWÚY
K›Û™JCBˆYˆ›ÝÛÝ\œÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÛÝ\œÙH›Ý›Ý[™ŠKBƒBˆYˆXXÚ\ˆ[™ÛÝ\œÙK™Ù]
XXÚ\ˆŠHOHXXÚ\ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•XXÚ\ˆZ\ÛX]ÚŠKÃBƒBˆ[œ›ÛY[ÈHØYÙ[œ›ÛY[Ê
CBˆ]Z^—Ø][\ÈHØYÚœÛÛŠÜËœ]š›Ú[ŠUWÑT‹œ]Z^—Ø][\ËšœÛÛˆŠKßJCBˆÛÝ\œÙWÙ[œ›ÛY[ÈH[œ›ÛY[Ë™Ù]
ÛÝ\œÙWÚYßJCBˆÛÛ\][ÛœÈHÛÝ\œÙK™Ù]
˜ÛÛ\][ÛœÈ‹ßJCBƒBˆÝY[ÈHÙ]
ÛÝ\œÙK™Ù]
œÝY[È‹×JJHÙ]
ÛÝ\œÙWÙ[œ›ÛY[ËšÙ^\Ê
JCBˆ›ÝÜÈH×CBˆ›ÜˆÝY[[ˆÛÜY
ÝY[ÊNƒBˆ][\H]Z^—Ø][\Ë™Ù]
ÛÝ\œÙWÚYßJK™Ù]
ÝY[ßJCBˆÛÛ\][ÛˆHÛÛ\][ÛœË™Ù]
ÝY[ßJCBˆ›ÝÜË˜\[™
ÃBˆœÝY[ŽˆÝY[BˆZ][Û—ÜZYŽˆÝY[[ˆÛÝ\œÙK™Ù]
œÝY[È‹×JKBˆ˜™\ÝÜØÛÜ™HŽˆ][\™Ù]
œØÛÜ™H‹
KBˆœ\ÜÙYŽˆ][\™Ù]
œ\ÜÙY‹˜[ÙJKBˆœ™]Ø\™ÜZYŽˆÛÛ\][Û‹™Ù]
œ™]Ø\™ÜZY‹˜[ÙJKBˆœ™]Ø\™ÝYŽˆÛÛ\][Û‹™Ù]
œ™]Ø\™ÝYŠKBˆJCBƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏHœÝXØÙ\ÜÈ‹ÝY[Ï\›ÝÜÊKŒBƒBƒBˆÈ8¥ 8¥ 8¥ ÚÙ[œÈ	ˆÛÛÈTH8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BˆÃBˆÈ\ÙH[™Ú[È[\[Y[HZ[š[X[QšH^Y\ˆ›ÜˆÛÛ[][š]x $Z\ÜÝYYBˆÈÚÙ[œÈ[™\]ZY]HÛÛËˆ^H\™H^\š[Y[[[™ÝXš™XÝÃBˆÈÚ[™ÙH[ˆ]\™H™[X\Ù\ËƒBƒB\œ›Ý]J‹Ø\KÝŒKÝÚÙ[œÈ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝŒWÙÙ]ÝÚÙ[œÊ
NƒBˆˆˆƒBˆ\Ý[\ÜÝYYÚÙ[œËˆXXÚÚÙ[ˆ[žH[˜ÛY\È]ÈÞ[X›ÛBˆ˜[YKÝ[Ý\KXÚ[X[È[™ÝÛ™\‹ƒBˆˆˆƒBˆØ[]H
™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

HÜˆ›Û™CBˆÚÙ[œÈHÙ]Ø[ÝÚÙ[œÊ
CBƒBˆYˆØ[]ƒBˆ˜[[˜Ù\ÈHÙ]ÝØ[]Ø˜[[˜Ù\ÊØ[]
CBˆÚÙ[—ÛX\HÝ™Ù]
œÞ[X›ÛŠNˆ›Üˆ[ˆÚÙ[œßCBˆ›Üˆ[ˆ˜[[˜Ù\Ë™Ù]
ÚÙ[œÈ‹×JNƒBˆÞ[HH™Ù]
œÞ[X›ÛŠCBˆYˆ›ÝÞ[NƒBˆÛÛ[YCBˆ[žHHÚÙ[—ÛX\œÙ]Y˜][
Þ[KßJCBˆ[žK\]JÚÎˆˆ›ÜˆËˆ[ˆš][\Ê
HYˆÈ›Ý[ˆ[ž_JCBƒBˆ™]\›ˆœÛÛšYžJÚÙ[œÏ]ÚÙ[œÊKŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÝÚÙ[œÈ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWØÜ™X]WÝÚÙ[Š
NƒBˆˆˆƒBˆÜ™X]HH™]È[™ÚX›HÚÙ[ˆ
Y[YHÛÚ[ŠKˆ^[ØY]\Ý[˜ÛYNƒBˆH˜[YNˆ[X[¸ $\™XYX›HÚÙ[ˆ˜[YCBˆHÞ[X›Ûˆ\\˜Ø\ÙHÞ[X›Û
x $NÚ\œÊK[š\]YH[[Û™ÈÚÙ[œÈ[™\Ý[˜Ýœ›ÛHƒBˆHÝ[ÜÝ\NˆÜÚ]]™H[X™\ˆÙˆ[š]ÈÈZ[BˆHXÚ[X[Îˆ[X™\ˆÙˆXÚ[X[XÙ\È
8 $LN
CBˆHÜ™X]Ü—ÝŽˆˆY™\ÜÈÙˆHÚÙ[ˆ\ÜÝY\ƒBˆH]]ÜÙXÜ™]	ˆÜ[Û˜[\ÜÜ˜\ÙNˆ›Üˆ]][XØ][™ÈHÜ™X]ÜƒBƒBˆÛˆÝXØÙ\ÜËHÚÙ[ˆ\È™XÛÜ™Y[ˆÚÙ[œËšœÛÛ˜[™H[\™CBˆÝ\H\È\ÜÚYÛ™YÈHÜ™X]Üˆ[ˆÚÙ[—Ø˜[[˜Ù\ËšœÛÛ˜ˆCBˆÚÙ[—ØÜ™X]X˜[œØXÝ[Ûˆ\È\[™YÈHÚZ[ˆ›Üˆ]Y]Xš[]KƒBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ˜[YHH
]K™Ù]
›˜[YHŠHÜˆˆŠKœÝš\

CBˆÞ[X›ÛH
]K™Ù]
œÞ[X›ÛŠHÜˆˆŠKœÝš\

K\\Š
CBˆÝ[Ü˜]ÈH]K™Ù]
Ý[ÜÝ\H‹
CBˆXÚ[X[ÈH]K™Ù]
™XÚ[X[È‹
CBˆÜ™X]ÜˆH
]K™Ù]
˜Ü™X]Ü—ÝˆŠHÜˆˆŠKœÝš\

CBˆ]]ÜÙXÜ™]H
]K™Ù]
˜]]ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH
]K™Ù]
œ\ÜÜ˜\ÙHŠHÜˆˆŠKœÝš\

CBˆÈ˜[Y]H[œ]ÃBˆžNƒBˆÝ[ÜÝ\HH›Ø]
Ý[Ü˜]ÊCBˆ^Ù\
\Q\œ›Ü‹˜[YQ\œ›ÜŠNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[YÝ[ÜÝ\HŠKBˆYˆ›Ý˜[YHÜˆ›ÝÞ[X›ÛÜˆÝ[ÜÝ\HHƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™ÈÜˆ[˜[YšY[ÈŠKBˆYˆ›ÝÜ™X]ÜŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™ÈÜ™X]ÜˆŠKBˆYˆ[ŠÞ[X›Û
HˆÜˆ›ÝÞ[X›Ûš\Ø[[J
NƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH”Þ[X›Û]\Ý™Hx $N[[[Y\šXÈÚ\œÈŠKBˆYˆÞ[X›Û[ˆ
•ˆ‹•Ð•ÈŠNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH”Þ[X›Û™\Ù\™YŠKBˆžNƒBˆXÚ[X[×Ú[H[
XÚ[X[ÊCBˆ^Ù\
\Q\œ›Ü‹˜[YQ\œ›ÜŠNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[YXÚ[X[ÈŠKBˆYˆXÚ[X[×Ú[ÜˆXÚ[X[×Ú[ˆNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH‘XÚ[X[ÈÝ]Ùˆ˜[™ÙH
8 $LN
HŠKBˆÈÚXÚÈ[š\]Y[™\ÜÃBˆÚÙ[œÈHØYÝÚÙ[œÊ
CBˆYˆ[žJ™Ù]
œÞ[X›ÛŠHOHÞ[X›Û›Üˆ[ˆÚÙ[œÊNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•ÚÙ[ˆÞ[X›Û[™XYH^\ÝÈŠKBˆÈ]][XØ]HÜ™X]ÜˆšXHYÙHÙ[™]]BˆÚËË\œ›Ü—ÚÙ^HH˜[Y]WÙY™™XÝ]™WØ]]
Ü™X]Ü‹]]ÜÙXÜ™]\ÜÜ˜\ÙJCBˆYˆ›ÝÚÎƒBˆYˆ\œ›Ü—ÚÙ^HOH››×ÙY™™XÝ]™WÜYÙHŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÜ™X]Üˆ\È›ÈY™™XÝ]™HYÙHXØÙ\ÜÈŠKÃBˆYˆ\œ›Ü—ÚÙ^HOH›Z\ÜÚ[™×Ø]]ÜÙXÜ™]ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™È]]ÜÙXÜ™]ŠKBˆYˆ\œ›Ü—ÚÙ^HOH›Z\ÜÚ[™×ÜYÙHŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÜ™X]Üˆ\È›ÝYÙYŠKBˆYˆ\œ›Ü—ÚÙ^HOHœÙ[™Û›ÝÙ[˜X›YŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHÜ™X]ÜˆÙ[™›Ý[˜X›YŠKBˆYˆ\œ›Ü—ÚÙ^HOHœ\ÜÜ˜\ÙWÜ™\]Z\™YŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH”\ÜÜ˜\ÙH™\]Z\™YŠKBˆYˆ\œ›Ü—ÚÙ^HOHš[˜[YØ]]ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[Y]]ŠKÃBˆÈÜ™X]HÚÙ[ƒBˆÚÙ[—ÚYHÝŠ]ZY]ZY

JCBˆ™]×ÝÚÙ[ˆHÃBˆšYŽˆÚÙ[—ÚYBˆ›˜[YHŽˆ˜[YKBˆœÞ[X›ÛŽˆÞ[X›ÛBˆÝ[ÜÝ\HŽˆ›Ý[™
Ý[ÜÝ\KXÚ[X[×Ú[
KBˆ™XÚ[X[ÈŽˆXÚ[X[×Ú[Bˆ›ÝÛ™\ˆŽˆÜ™X]ÜƒBˆCBˆÚÙ[œË˜\[™
™]×ÝÚÙ[ŠCBˆØ]™WÝÚÙ[œÊÚÙ[œÊCBˆÈ\]HÚÙ[ˆ˜[[˜Ù\ÃBˆ˜[[˜Ù\ÈHØYÝÚÙ[—Ø˜[[˜Ù\Ê
CBˆYˆÞ[X›Û›Ý[ˆ˜[[˜Ù\ÎƒBˆ˜[[˜Ù\ÖÜÞ[X›ÛHHßCBˆ˜[[˜Ù\ÖÜÞ[X›ÛVØÜ™X]Ü—HH›Ý[™
Ý[ÜÝ\KXÚ[X[×Ú[
CBˆØ]™WÝÚÙ[—Ø˜[[˜Ù\Ê˜[[˜Ù\ÊCBˆÈ™XÛÜ™˜[œØXÝ[Ûˆ[ˆÚZ[ƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÚYHˆ•ÒÑS‹PÔ‘PUK^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆHÃBˆ\HŽˆÚÙ[—ØÜ™X]H‹BˆœÞ[X›ÛŽˆÞ[X›ÛBˆ›˜[YHŽˆ˜[YKBˆ™XÚ[X[ÈŽˆXÚ[X[×Ú[Bˆ›ÝÛ™\ˆŽˆÜ™X]Ü‹BˆÝ[ÜÝ\HŽˆ›Ý[™
Ý[ÜÝ\KXÚ[X[×Ú[
KBˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YYƒBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆ\]WÛ\ÝØ›ØÚÊ\×Ø›ØÚÏQ˜[ÙJCBˆžNƒBˆœ›ØYØ\ÝÝ

CBˆ^Ù\^Ù\[ÛŽƒBˆ\ÜÃBˆ™]\›ˆœÛÛšYžJÝ]\ÏHœÝXØÙ\ÜÈ‹ÚÙ[[™]×ÝÚÙ[ŠKŒCBƒBƒB\œ›Ý]J‹Ø\KÝŒKÜÛÛÈ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝŒWÙÙ]ÜÛÛÊ
NƒBˆˆˆ”™]\›ˆH\ÝÙˆ[\]ZY]HÛÛËˆˆˆƒBˆÛÛÈHØYÜÛÛÊ
CBˆžNƒBˆ×Ù]HH™]ÚØ×ÜšXÙJ
CBˆ×Ý\ÙH›Ø]
×Ù]K™Ù]
\ÙŠHÜˆ×Ù]K™Ù]
™]\ˆŠHÜˆ
CBˆ^Ù\^Ù\[ÛŽƒBˆ×Ý\ÙHŒBˆ—Ý\ÙH×Ý\Ù
ˆŒHYˆ×Ý\Ù[ÙHŒBƒBˆ›ÜˆÛÛ[ˆÛÛÎƒBˆžNƒBˆ™\Ù\™\×ØHH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×ØH‹
JCBˆ™\Ù\™\×ØˆH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×Øˆ‹
JCBˆYˆ™\Ù\™\×ØHˆ[™™\Ù\™\×ØˆˆƒBˆÛÛÈœšXÙWØWÝ×Øˆ—HH›Ý[™
™\Ù\™\×ØˆÈ™\Ù\™\×ØKŠCBˆÛÛÈœšXÙWØ—Ý×ØH—HH›Ý[™
™\Ù\™\×ØHÈ™\Ù\™\×Ø‹ŠCBƒBˆÈš^ˆ[Ø^\ÈÙ]Ú[™Ý[\ˆšY[[X\Ù\È›Üˆ]ZXKÝšY]Ù\ˆÛÛ\]BˆÈ]™[ˆÚ[ˆšXÙH™YYÈ\™H[˜]˜Z[X›CBˆÛÛÈœ™\Ù\™WØH—HHÛÛ™Ù]
œ™\Ù\™\×ØH‹
CBˆÛÛÈœ™\Ù\™WØˆ—HHÛÛ™Ù]
œ™\Ù\™\×Øˆ‹
CBƒBˆšXÙWØWÝˆHÙ]ÝÚÙ[—ÜšXÙWÚ[—ÝŠÛÛ™Ù]
ÚÙ[—ØH‹•ˆŠJCBˆšXÙWØ—ÝˆHÙ]ÝÚÙ[—ÜšXÙWÚ[—ÝŠÛÛ™Ù]
ÚÙ[—Øˆ‹•ˆŠJCBƒBˆÈš^ˆ\ÙHŒ˜[˜XÚÈ[œÝXYÙˆÚÚ\[™ÈHÛÛ[\™[CBˆYˆšXÙWØWÝˆ\È›Û™NƒBˆšXÙWØWÝˆHŒBˆYˆšXÙWØ—Ýˆ\È›Û™NƒBˆšXÙWØ—ÝˆHŒBƒBˆ›ÝˆH
™\Ù\™\×ØH
ˆšXÙWØWÝŠH
È
™\Ù\™\×Øˆ
ˆšXÙWØ—ÝŠCBˆÛÛÈ›Ýˆ—HH›Ý[™
›Ý‹ŠCBˆÛÛÈ›ØÈ—HH›Ý[™
›Ýˆ
ˆŒK
CBˆÛÛÈ›Ý\Ù—HH›Ý[™
›Ýˆ
ˆ—Ý\ÙŠHYˆ—Ý\Ù[ÙHŒBƒBˆÈš^ˆœ›ÛY[™ÛÛÈšY]È[Ø^\ÈÚÝÙY“‹ÐHˆTH™XØ]\ÙH\ÃBˆÈšY[Ø\È™]™\ˆÜ[]Yˆ\Ý[X]Hœ›ÛH›Û[YH[™ÛÛ™YKƒBˆ™YWØœ×Ý˜[HÛÛÙ™YWØœÊÛÛ
CBˆÛÛÈ™™YWØœÈ—HH™YWØœ×Ý˜[Bˆ›Û[YWÌØHH›Ø]
ÛÛ™Ù]
›Û[YWÌ‹
HÜˆ
CBˆ›Û[YWÌÝˆH›Û[YWÌØH
ˆšXÙWØWÝƒBˆYˆ›ÝˆˆƒBˆ™YWÜ˜]HH™YWØœ×Ý˜[ÈLBˆZ[WÙ™YWÜ™]™[YWÝˆH›Û[YWÌÝˆ
ˆ™YWÜ˜]CBˆÛÛÈ˜\WÙ\Ý[X]H—HH›Ý[™

Z[WÙ™YWÜ™]™[YWÝˆ
ˆÍHÈ›ÝŠH
ˆLŠCBˆ[ÙNƒBˆÛÛÈ˜\WÙ\Ý[X]H—HHŒBˆ^Ù\^Ù\[ÛŽƒBˆÈ[œÝ\™HÛÛÝ[\È™\]Z\™YšY[È]™[ˆÛˆ\œ›ÜƒBˆÛÛœÙ]Y˜][
œ™\Ù\™WØH‹ÛÛ™Ù]
œ™\Ù\™\×ØH‹
JCBˆÛÛœÙ]Y˜][
œ™\Ù\™WØˆ‹ÛÛ™Ù]
œ™\Ù\™\×Øˆ‹
JCBˆÛÛœÙ]Y˜][
›Ýˆ‹Œ
CBˆÛÛœÙ]Y˜][
›Ý\Ù‹Œ
CBˆÛÛœÙ]Y˜][
˜\WÙ\Ý[X]H‹Œ
CBˆÛÛœÙ]Y˜][
™™YWØœÈ‹Ì
CBˆÛÛ[YCBˆ™]\›ˆœÛÛšYžJÛÛÏ\ÛÛÊKŒBƒBƒB\œ›Ý]J‹Ø\KÜÛÛÈ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÜÛÛ×Ø[X\Ê
NƒBˆ™]\›ˆ\WÝŒWÙÙ]ÜÛÛÊ
CBƒBƒB\œ›Ý]J‹Ø\KÝŒKÜÛÛËÜÜÚ][ÛœËÏY™\ÜÏˆŠCB™Yˆ\WÝŒWÝ\Ù\—ÜÜÚ][ÛœÊY™\ÜÊNƒBˆˆˆƒBˆÙ]\Ù\‰ÜÈ\]ZY]HÜÚ][ÛœÈÚ]Ø[Ý[]Y˜[Y\ËƒBˆ™]\›œÈÚ\™H[[Ý[ËÚÙ[ˆ[[Ý[Ë[™\Ý[X]Y˜[Y\ËƒBˆˆˆƒBˆYˆ›ÝY™\ÜÈÜˆ›Ý˜[Y]WÝ—ØY™\ÜÊY™\ÜÊNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[YY™\ÜÈŠKBƒBˆÛÛÈHØYÜÛÛÊ
CBˆ\Ù\—ÜÜÚ][ÛœÈH×CBƒBˆÈÙ]ˆšXÙH›Üˆ˜[YHØ[Ý[][ÛœÃBˆ—ÜšXÙHHŒˆÈY˜][ÛÝ[™Hœ›ÛH^\›˜[ÛÝ\˜ÙCBƒBˆ›ÜˆÛÛ[ˆÛÛÎƒBˆ›ÝšY\œÈHÛÛ™Ù]
œ›ÝšY\œÈ‹ßJCBˆ\Ù\—ÜÚ\™\ÈH›Ø]
›ÝšY\œË™Ù]
Y™\ÜË
JCBƒBˆYˆ\Ù\—ÜÚ\™\ÈˆƒBˆÝ[ÜÚ\™\ÈH›Ø]
ÛÛ™Ù]
Ý[ÜÚ\™\È‹
JCBˆ™\Ù\™\×ØHH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×ØH‹
JCBˆ™\Ù\™\×ØˆH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×Øˆ‹
JCBƒBˆÈØ[Ý[]H\Ù\‰ÜÈÜ[ÛˆÙˆXXÚÚÙ[ƒBˆÚ\™WÜ˜][ÈH\Ù\—ÜÚ\™\ÈÈÝ[ÜÚ\™\ÈYˆÝ[ÜÚ\™\Èˆ[ÙHBˆÚÙ[—ØWØ[[Ý[H›Ý[™
™\Ù\™\×ØH
ˆÚ\™WÜ˜][ËŠCBˆÚÙ[—Ø—Ø[[Ý[H›Ý[™
™\Ù\™\×Øˆ
ˆÚ\™WÜ˜][ËŠCBƒBˆÈ\Ý[X]H˜[YH[ˆƒBˆÚÙ[—ØHHÛÛ™Ù]
ÚÙ[—ØH‹ˆŠCBˆÚÙ[—ØˆHÛÛ™Ù]
ÚÙ[—Øˆ‹ˆŠCBƒBˆÈÚ[\H˜[YH\Ý[X][Ûˆ
[ˆŠCBˆ˜[YWÝˆHBˆYˆÚÙ[—ØHOH•ˆŽƒBˆ˜[YWÝˆ
ÏHÚÙ[—ØWØ[[Ý[Bˆ[YˆÚÙ[—ØHOH•Ð•ÈŽƒBˆ˜[YWÝˆ
ÏHÚÙ[—ØWØ[[Ý[
ˆÈŽHˆ\ˆÐ•È\Ý[X]CBˆ[ÙNƒBˆ˜[YWÝˆ
ÏHÚÙ[—ØWØ[[Ý[
ˆŒHÈÝ\ÝÛHÚÙ[œÈ›ÝYÚ\Ý[X]CBƒBˆYˆÚÙ[—ØˆOH•ˆŽƒBˆ˜[YWÝˆ
ÏHÚÙ[—Ø—Ø[[Ý[Bˆ[YˆÚÙ[—ØˆOH•Ð•ÈŽƒBˆ˜[YWÝˆ
ÏHÚÙ[—Ø—Ø[[Ý[
ˆBˆ[ÙNƒBˆ˜[YWÝˆ
ÏHÚÙ[—Ø—Ø[[Ý[
ˆŒCBƒBˆÜÚ][ÛˆHÃBˆœÛÛÚYŽˆÛÛ™Ù]
šYŠKBˆÚÙ[—ØHŽˆÚÙ[—ØKBˆÚÙ[—ØˆŽˆÚÙ[—Ø‹Bˆ›\]ZY]WÜÚ\™HŽˆ›Ý[™
\Ù\—ÜÚ\™\ËŠKBˆÝ[ÜÚ\™\ÈŽˆ›Ý[™
Ý[ÜÚ\™\ËŠKBˆœÚ\™WÜÝŽˆ›Ý[™
Ú\™WÜ˜][È
ˆL
KBˆÚÙ[—ØWØ[[Ý[ŽˆÚÙ[—ØWØ[[Ý[BˆÚÙ[—Ø—Ø[[Ý[ŽˆÚÙ[—Ø—Ø[[Ý[Bˆ˜[YWÝˆŽˆ›Ý[™
˜[YWÝ‹ŠKBˆ˜[YWÝ\ÙŽˆ›Ý[™
˜[YWÝˆ
ˆ—ÜšXÙKŠKBˆœ™\Ù\™\×ØHŽˆ™\Ù\™\×ØKBˆœ™\Ù\™\×ØˆŽˆ™\Ù\™\×Ø‹BˆœZ\ˆŽˆˆžÝÚÙ[—Ø_KÞÝÚÙ[—ØŸH‹Bˆœ[™[™×Ü™]Ø\™ÈŽˆŒBˆCBƒBˆÈY™Y™\œ˜[[™›ÈYˆ]˜Z[X›CBˆ™Y™\œ˜[ÈHÛÛ™Ù]
œ™Y™\œ˜[È‹ßJCBˆ\Ù\—Ü™Y™\œ˜[ÈHØYˆ›ÜˆY‹™Yˆ[ˆ™Y™\œ˜[Ëš][\Ê
HYˆ™YˆOHY™\Ü×CBˆYˆ\Ù\—Ü™Y™\œ˜[ÎƒBˆÜÚ][Û–Èœ™Y™\œ˜[ØÛÝ[—HH[Š\Ù\—Ü™Y™\œ˜[ÊCBˆÜÚ][Û–Èœ™Y™\œ˜[Ø›Û\×ÙX\›™Y—HH›Ý[™
[Š\Ù\—Ü™Y™\œ˜[ÊH
ˆŒKŠHÈŒIH›Û\È\ˆ™Y™\œ˜[BƒBˆ\Ù\—ÜÜÚ][ÛœË˜\[™
ÜÚ][ÛŠCBƒBˆÈØ[Ý[]HÝ[ÃBˆÝ[Ý˜[YWÝˆHÝ[JÈ˜[YWÝˆ—H›Üˆ[ˆ\Ù\—ÜÜÚ][ÛœÊCBˆÝ[Ý˜[YWÝ\ÙHÝ[JÈ˜[YWÝ\Ù—H›Üˆ[ˆ\Ù\—ÜÜÚ][ÛœÊCBƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ˜Y™\ÜÈŽˆY™\ÜËBˆœÜÚ][ÛœÈŽˆ\Ù\—ÜÜÚ][ÛœËBˆÝ[ÜÛÛÈŽˆ[Š\Ù\—ÜÜÚ][ÛœÊKBˆÝ[Ý˜[YWÝˆŽˆ›Ý[™
Ý[Ý˜[YWÝ‹ŠKBˆÝ[Ý˜[YWÝ\ÙŽˆ›Ý[™
Ý[Ý˜[YWÝ\ÙŠCBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÜÛÛËÜÜÚ][ÛœËÏY™\ÜÏˆŠCB™Yˆ\WÜÛÛ×ÜÜÚ][Ûœ×Ø[X\ÊY™\ÜÊNƒBˆ™]\›ˆ\WÝŒWÝ\Ù\—ÜÜÚ][ÛœÊY™\ÜÊCBƒBƒB\œ›Ý]J‹Ø\KÝŒKÜÛÛËÜ™Y™\œ˜[ÏÛÛÚYˆŠCB™Yˆ\WÝŒWÜÛÛÜ™Y™\œ˜[ÜÝ]ÊÛÛÚY
NƒBˆˆˆ‘Ù]™Y™\œ˜[Ý]\ÝXÜÈ›ÜˆHÛÛˆˆˆƒBˆÛÛÈHØYÜÛÛÊ
CBˆÛÛH™^

›Üˆ[ˆÛÛÈYˆ™Ù]
šYŠHOHÛÛÚY
K›Û™JCBƒBˆYˆ›ÝÛÛƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH”ÛÛ›Ý›Ý[™ŠKBƒBˆ™Y™\œ˜[ÈHÛÛ™Ù]
œ™Y™\œ˜[È‹ßJCBƒBˆÈÜ›Ý\™Y™\œ˜[ÈžH™Y™\œ™\ƒBˆ™Y™\œ™\—ÜÝ]ÈHßCBˆ›Üˆ™Y™\œ™Y™Y™\œ™\ˆ[ˆ™Y™\œ˜[Ëš][\Ê
NƒBˆYˆ™Y™\œ™\ˆ›Ý[ˆ™Y™\œ™\—ÜÝ]ÎƒBˆ™Y™\œ™\—ÜÝ]ÖÜ™Y™\œ™\—HH×CBˆ™Y™\œ™\—ÜÝ]ÖÜ™Y™\œ™\—K˜\[™
™Y™\œ™Y
CBƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹BˆœÛÛÚYŽˆÛÛÚYBˆÝ[Ü™Y™\œ˜[ÈŽˆ[Š™Y™\œ˜[ÊKBˆœ™Y™\œ™\—ÜÝ]ÈŽˆÚÎˆ[ŠŠH›ÜˆËˆ[ˆ™Y™\œ™\—ÜÝ]Ëš][\Ê
_CBˆJKŒBƒBƒB™Yˆ™\šYžWÜÛÛÝØ[]ÝŒWÛÜ—ÛYØXÞJ^[ØY^XÝYØXÝ[Û‹Ø[]ÙšY[IÜ›ÝšY\—Ý‰ÊNƒBˆˆˆƒBˆ™\šYžHÛÛXÝ[Ûˆ]][XØ][ÛŽˆZ]\ˆØ[]ŒHÚYÛ™YÔˆYØXÞH]]ÜÙXÜ™]ƒBƒBˆ\™›Ü›\ÈXÝX[ÚYÛ˜]\™H™\šYšXØ][Ûˆ™Y›Ü™H[žHÛÛÝ]H]]][ÛœËƒBƒBˆ\™ÜÎƒBˆ^[ØYˆ™\]Y\Ý”ÓÓˆ]CBˆ^XÝYØXÝ[ÛŽˆ^XÝYXÝ[Ûˆ
Ü™X]WÜÛÛYÛ\]ZY]K™[[Ý™WÛ\]ZY]JCBˆØ[]ÙšY[ˆšY[˜[YH›Üˆ›ÝšY\ˆY™\ÜÈ
Y˜][ˆ›ÝšY\—ÝŠCBƒBˆ™]\›œÎƒBˆ
ÚË\œ›Ü—ÙXÝØ[]ØY™\ÜÊH\CBˆHÚÎˆ›ÛÛYHYˆ]]\ÜÙYS‘ÚYÛ˜]\™H™\šYšYYBˆH\œ›Ü—ÙXÝˆXÝÚ]Ý]\ËÙ\œ›Ü‹ÛY\ÜØYÙH›Üˆ”ÓÓˆ™\ÜÛœÙHYˆ]]˜Z[YBˆHØ[]ØY™\ÜÎˆH]][XØ]YØ[]Y™\ÜÈ
Û›HYˆÚÏUYJCBˆˆˆƒBˆÈ™]ÈØ[]ŒPZ[ÚYÛ™Y™\]Y\Ý›Ü›X]ˆØ[›ÛšXØ[ÝŒWØY™\ÜÈ
ÈÚYÛ˜]\™H]Ü]™[›ÈÚYÛ™YÝBˆYˆ^[ØY™Ù]
˜Ø[›ÛšXØ[ÝŒWØY™\ÜÈŠH[™^[ØY™Ù]
œÚYÛ˜]\™HŠH[™›Ý^[ØY™Ù]
œÚYÛ™YÝŠNƒBˆ™]\›ˆÝ™\šYžWÝØ[]ŒWÛ™]×Ù›Ü›X]
^[ØY^XÝYØXÝ[ÛŠCBƒBˆØ[]ØYˆH
^[ØY™Ù]
Ø[]ÙšY[
HÜˆˆŠKœÝš\

CBˆÜ™Y[X[ÛÛÚÝ\H
^[ØY™Ù]
˜Ü™Y[X[ÛÛÚÝ\ØY™\ÜÈŠHÜˆØ[]ØYŠKœÝš\

CBˆ]]ÜÙXÜ™]H
^[ØY™Ù]
˜]]ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH
^[ØY™Ù]
œ\ÜÜ˜\ÙHŠHÜˆˆŠKœÝš\

CBˆÚYÛ™YÝÜ˜]ÈH^[ØY™Ù]
œÚYÛ™YÝŠCBˆX›X×ÚÙ^HH^[ØY™Ù]
œX›X×ÚÙ^HŠCBˆÚYÛ˜]\™HH^[ØY™Ù]
œÚYÛ˜]\™HŠCBƒBˆÈ›Ü›X[^™HXÝ[Ûˆ[X\Ù\ÎˆÜ™X]KØYÜ™[[Ý™HOˆÜ™X]WÜÛÛØYÛ\]ZY]KÜ™[[Ý™WÛ\]ZY]CBˆXÝ[ÛˆH^[ØY™Ù]
˜XÝ[ÛˆŠHÜˆ^[ØY™Ù]
›Ü[ÛˆŠCBˆXÝ[Û—Ø[X\Ù\ÈHÃBˆ˜Ü™X]HŽˆ˜Ü™X]WÜÛÛ‹Bˆ˜YŽˆ˜YÛ\]ZY]H‹Bˆœ™[[Ý™HŽˆœ™[[Ý™WÛ\]ZY]HƒBˆCBˆ›Ü›X[^™YØXÝ[ÛˆHXÝ[Û—Ø[X\Ù\Ë™Ù]
XÝ[Û‹XÝ[ÛŠHYˆXÝ[Ûˆ[ÙH›Û™CBƒBˆÈÙÈ][\
ØY™Nˆ›ÈÙXÜ™]ÊCBˆ\×ÝŒHH›ÛÛ
ÚYÛ™YÝÜ˜]ÈÜˆX›X×ÚÙ^HÜˆÚYÛ˜]\™JCBˆÙÙÙ\‹š[™›Êˆ–ÜÛÛØ]]H^XÝY^Ù^XÝYØXÝ[ÛŸHXÝ[Û^Û›Ü›X[^™YØXÝ[ÛˆÜˆ	Û›Û™IßH\×ÝØ[]ÝŒO^Ú\×ÝŒ_HØ[]^ÝØ[]ØY–ÎŒLHYˆØ[]ØYˆ[ÙH	Û›Û™IßK‹‹ˆŠCBƒBˆÈ8¥ 8¥ 8¥ 8¥ SQUSÓˆTÑH
™Y›Ü™H[žH]]][ÛœÊH8¥ 8¥ 8¥ 8¥ BƒBˆÈKˆÚXÚÈXÝ[ÛˆZ\ÛX]Ú
™Y›Ü™HÚYÛ˜]\™H™\šYšXØ][ÛŠCBˆYˆXÝ[Ûˆ[™›Ü›X[^™YØXÝ[ÛˆOH^XÝYØXÝ[ÛŽƒBˆÙÙÙ\‹Ø\›š[™Êˆ–ÜÛÛØ]]HXÝ[ÛˆZ\ÛX]Úˆ^XÝY^Ù^XÝYØXÝ[ÛŸHÛÝ^ØXÝ[ÛŸHŠCBˆ™]\›ˆ
˜[ÙKÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ[œÝ\ÜYÜÛÛØXÝ[Ûˆ‹Bˆ›Y\ÜØYÙHŽˆˆ•[œÝ\ÜYXÝ[Ûˆ‹Bˆ™^XÝYŽˆ^XÝYØXÝ[Û‹Bˆ™ÛÝŽˆXÝ[ÛƒBˆK›Û™JCBƒBˆÈ‹ˆØ[]ŒH]ˆÚYÛ™Y˜[œØXÝ[Ûˆ™\šYšXØ][ÛƒBˆYˆÚYÛ™YÝÜ˜]ÈÜˆX›X×ÚÙ^HÜˆÚYÛ˜]\™NƒBˆÈ™\]Z\™HÚYÛ™YÝ›ÜˆŒH]]BˆYˆ›ÝÚYÛ™YÝÜ˜]ÎƒBˆ™]\›ˆ
˜[ÙKÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆš[˜[YÜÚYÛ˜]\™H‹Bˆ›Y\ÜØYÙHŽˆ•Ø[]ŒH]]™\]Z\™\ÈÚYÛ™YÝƒBˆK›Û™JCBƒBˆÈÛÛ™\ÈXÝ[™Y\™ÙHX›X×ÚÙ^KÜÚYÛ˜]\™HYˆ›ÝšYYÙ\\˜][CBˆYˆ›Ý\Ú[œÝ[˜ÙJÚYÛ™YÝÜ˜]ËXÝ
NƒBˆ™]\›ˆ
˜[ÙKÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆš[˜[YÜÚYÛ˜]\™H‹Bˆ›Y\ÜØYÙHŽˆœÚYÛ™YÝ]\Ý™H[ˆØš™XÝƒBˆK›Û™JCBƒBˆÚYÛ™YÝHXÝ
ÚYÛ™YÝÜ˜]ÊCBˆYˆX›X×ÚÙ^H[™›ÝÚYÛ™YÝ™Ù]
œX›XÒÙ^HŠNƒBˆÚYÛ™YÝÈœX›XÒÙ^H—HHX›X×ÚÙ^CBˆYˆÚYÛ˜]\™H[™›ÝÚYÛ™YÝ™Ù]
œÚYÛ˜]\™HŠNƒBˆÚYÛ™YÝÈœÚYÛ˜]\™H—HHÚYÛ˜]\™CBƒBˆÈ™\šYžHÚYÛ˜]\™H\È™\Ù[BˆYˆ›ÝÚYÛ™YÝ™Ù]
œÚYÛ˜]\™HŠNƒBˆ™]\›ˆ
˜[ÙKÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ›Z\ÜÚ[™×ÜÚYÛ˜]\™H‹Bˆ›Y\ÜØYÙHŽˆ”ÚYÛ˜]\™H\È™\]Z\™Y[ˆÚYÛ™YÝƒBˆK›Û™JCBƒBˆÈ™\šYžHXÝ[Û‹Ý\H[ˆÚYÛ™YÝX]Ú\È^XÝYBˆÚYÛ™YØXÝ[ÛˆHÚYÛ™YÝ™Ù]
˜XÝ[ÛˆŠHÜˆÚYÛ™YÝ™Ù]
\HŠCBˆYˆÚYÛ™YØXÝ[Ûˆ[™ÚYÛ™YØXÝ[ÛˆOH^XÝYØXÝ[ÛŽƒBˆÙÙÙ\‹Ø\›š[™Êˆ–ÜÛÛØ]]HŒHXÝ[ÛˆZ\ÛX]Úˆ^XÝY^Ù^XÝYØXÝ[ÛŸH[—ÜÚYÛ™YÝ^ÜÚYÛ™YØXÝ[ÛŸHŠCBˆ™]\›ˆ
˜[ÙKÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ[œÝ\ÜYÜÛÛØXÝ[Ûˆ‹Bˆ›Y\ÜØYÙHŽˆˆXÝ[ÛˆZ\ÛX]Ú[ˆÚYÛ˜]\™H‹Bˆ™^XÝYŽˆ^XÝYØXÝ[Û‹Bˆ™ÛÝŽˆÚYÛ™YØXÝ[ÛƒBˆK›Û™JCBƒBˆÈPÕPSÒQÓUT‘H‘T’Q’PÐUSÓˆH™Y›Ü™H[žHÛÛ]]][ÛƒBˆžNƒBˆ[\ÜØ[]ÝŒWÜ›ÙXÝ[Û—Ùš[˜[\ÈØ[]ÝŒWÜ›ÙBˆ˜[YÜÚYËÚY×Ù\œ›ÜˆHØ[]ÝŒWÜ›Ù™\šYžWÜÚYÛ™YÝ˜[œØXÝ[Û—ØÛÜ™JÚYÛ™YÝ
CBˆÙÙÙ\‹š[™›Êˆ–ÜÛÛØ]]HŒHÚYÛ˜]\™H™\šYšXØ][ÛŽˆ˜[Y^Ý˜[YÜÚYßHŠCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆÙÙÙ\‹™\œ›ÜŠˆ–ÜÛÛØ]]HŒH™\šYšXØ][Ûˆ˜Z[YˆÙ^ßHŠCBˆ™]\›ˆ
˜[ÙKÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆœÚYÛ˜]\™WÝ™\šYšXØ][Û—Ù˜Z[Y‹Bˆ›Y\ÜØYÙHŽˆ‘˜Z[YÈ™\šYžHØ[]ŒHÚYÛ˜]\™H‹Bˆ™]Z[ŽˆÝŠ^ÊCBˆK›Û™JCBƒBˆYˆ›Ý˜[YÜÚYÎƒBˆÙÙÙ\‹Ø\›š[™Êˆ–ÜÛÛØ]]HŒHÚYÛ˜]\™H[˜[YˆÜÚY×Ù\œ›ÜŸHŠCBˆ™]\›ˆ
˜[ÙKÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆš[˜[YÜÚYÛ˜]\™H‹Bˆ›Y\ÜØYÙHŽˆ’[˜[YØ[]ŒHÚYÛ˜]\™H‹Bˆ™]Z[ŽˆÚY×Ù\œ›ÜƒBˆK›Û™JCBƒBˆÈ™\šYžH›ÝšY\—ÝˆX]Ú\ÈÚYÛ™YØ[]
œ›ÛHÚYÛ™YÝ
CBˆÚYÛ™YÝØ[]HÚYÛ™YÝ™Ù]
™œ›ÛHŠHÜˆÚYÛ™YÝ™Ù]
Ø[]ŠHÜˆˆƒBˆYˆ›ÝÚYÛ™YÝØ[]ƒBˆ™]\›ˆ
˜[ÙKÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆš[˜[YÜÚYÛ˜]\™H‹Bˆ›Y\ÜØYÙHŽˆœÚYÛ™YÝ]\Ý[˜ÛYH	Ùœ›ÛIÈšY[ƒBˆK›Û™JCBƒBˆYˆØ[]ØYˆ[™Ø[]ØYˆOHÚYÛ™YÝØ[]ƒBˆÈ[ÝÈÜ™Y[X[ÛÛÚÝ\ØY™\ÜÈ›ÜˆZYÜ˜][Ûˆ
]›Ý\ÈÜ[™ÛÝ\˜ÙJCBˆYˆÜ™Y[X[ÛÛÚÝ\OHÚYÛ™YÝØ[]ƒBˆÙÙÙ\‹Ø\›š[™Êˆ–ÜÛÛØ]]H›ÝšY\—ÝˆZ\ÛX]Úˆ^[ØY^ÝØ[]ØYŸHÚYÛ™Y^ÜÚYÛ™YÝØ[]HŠCBˆ™]\›ˆ
˜[ÙKÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆØ[]ÛZ\ÛX]Ú‹Bˆ›Y\ÜØYÙHŽˆ”›ÝšY\ˆY™\ÜÈÙ\È›ÝX]ÚÚYÛ™YØ[]ƒBˆK›Û™JCBƒBˆÙÙÙ\‹š[™›Êˆ–ÜÛÛØ]]HŒH]]XØÙ\YˆÜÚYÛ™YÝØ[]ÎŒL_K‹‹ˆŠCBˆ™]\›ˆ
YKßKØ[]ØYˆÜˆÚYÛ™YÝØ[]
CBƒBˆÈËˆYØXÞH]ˆ]]ÜÙXÜ™]˜[Y][ÛƒBˆYˆ›ÝØ[]ØYŽƒBˆ™]\›ˆ
˜[ÙKÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ›Z\ÜÚ[™×Ü›ÝšY\ˆ‹Bˆ›Y\ÜØYÙHŽˆ“Z\ÜÚ[™È›ÝšY\ˆY™\ÜÈƒBˆK›Û™JCBƒBˆÚËË\œ›Ü—ÚÙ^HH˜[Y]WÙY™™XÝ]™WØ]]
Ü™Y[X[ÛÛÚÝ\]]ÜÙXÜ™]\ÜÜ˜\ÙJCBˆYˆ›ÝÚÎƒBˆÙÙÙ\‹Ø\›š[™Êˆ–ÜÛÛØ]]HYØXÞH]]˜Z[YˆÙ\œ›Ü—ÚÙ^_HŠCBˆ™]\›ˆ
˜[ÙKÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆš[˜[YØ]]‹Bˆ›Y\ÜØYÙHŽˆ’[˜[Y]][XØ][Ûˆ‹Bˆ™\œ›Ü—ÚÙ^HŽˆ\œ›Ü—ÚÙ^CBˆKØ[]ØYŠCBƒBˆÙÙÙ\‹š[™›Êˆ–ÜÛÛØ]]HYØXÞH]]XØÙ\YˆÝØ[]ØY–ÎŒL_K‹‹ˆŠCBˆ™]\›ˆ
YKßKØ[]ØYŠCBƒBƒB\œ›Ý]J‹Ø\KÝŒKÜÛÛÈ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWØÜ™X]WÜÛÛ

NƒBˆˆˆƒBˆÜ™X]HH™]È\]ZY]HÛÛ›ÜˆHZ\ˆÙˆÚÙ[œËˆ^[ØY]\Ý[˜ÛYNƒBˆHÚÙ[—ØNˆÞ[X›ÛÙˆš\œÝÚÙ[ˆ
K™Ëˆ‹Ð•ÈÜˆÝ\ÝÛHÚÙ[ŠCBˆHÚÙ[—ØŽˆÞ[X›ÛÙˆÙXÛÛ™ÚÙ[ˆ
]\ÝY™™\ˆœ›ÛHÚÙ[—ØJCBˆH[[Ý[ØNˆ[[Ý[ÙˆÚÙ[—ØHÈ\ÜÚ]BˆH[[Ý[ØŽˆ[[Ý[ÙˆÚÙ[—ØˆÈ\ÜÚ]BˆH›ÝšY\—ÝŽˆˆY™\ÜÈ›ÝšY[™È\]ZY]CBˆH]]ÜÙXÜ™]	ˆÜ[Û˜[\ÜÜ˜\ÙNˆ]][XØ][Ûˆ›Üˆ›ÝšY\ƒBƒBˆH›ÝšY\ˆ]\Ý]™HÝY™šXÚY[˜[[˜Ù\È›Üˆ›ÝÚÙ[œËˆ˜]]™CBˆÚÙ[œÈˆ[™Ð•È\™HXš]Yœ›ÛHZ\ˆ™\ÜXÝ]™HYÙ\œÎÈÝ\ÝÛCBˆÚÙ[œÈ\™HXš]Yœ›ÛHHØ[YHÝ\ÝÛHÚÙ[ˆYÙ\œÈ\ÙYžHCBˆØ[]ÚYÙ]ˆH™]ÈÛÛ[žH\ÈÜ™X]YÚ]™\Ù\™\È[™CBˆÚ[\HÚ\™H[Ù[
Ú\™\È\]X[ÈHÙ[ÛY]šXÈYX[ˆÙˆCBˆ\ÜÚ]ÊKˆ›È˜Y[™È™YHÙÚXÈ\È\YYY]ƒBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆÚÙ[—ØHH
]K™Ù]
ÚÙ[—ØHŠHÜˆˆŠK\\Š
KœÝš\

CBˆÚÙ[—ØˆH
]K™Ù]
ÚÙ[—ØˆŠHÜˆˆŠK\\Š
KœÝš\

CBˆ[]ØWÜ˜]ÈH]K™Ù]
˜[[Ý[ØH‹
CBˆ[]Ø—Ü˜]ÈH]K™Ù]
˜[[Ý[Øˆ‹
CBˆ›ÝšY\ˆH
]K™Ù]
œ›ÝšY\—ÝˆŠHÜˆˆŠKœÝš\

CBˆ]]ÜÙXÜ™]H
]K™Ù]
˜]]ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH
]K™Ù]
œ\ÜÜ˜\ÙHŠHÜˆˆŠKœÝš\

CBˆ™YWØœÈH]K™Ù]
™™YWØœÈ‹Ì
CBƒBˆÈ˜\ÚXÈ˜[Y][ÛƒBˆžNƒBˆ[]ØHHXÚ[X[
ÝŠ[]ØWÜ˜]ÊJCBˆ[]ØˆHXÚ[X[
ÝŠ[]Ø—Ü˜]ÊJCBˆ^Ù\^Ù\[ÛŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[Y[[Ý[ÈŠKBˆYˆ›ÝÚÙ[—ØHÜˆ›ÝÚÙ[—ØˆÜˆÚÙ[—ØHOHÚÙ[—ØŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•ÚÙ[ˆÞ[X›ÛÈ]\Ý™H\Ý[˜ÝŠKBˆYˆ[]ØHHÜˆ[]ØˆHƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH[[Ý[È]\Ý™HÜÚ]]™HŠKBƒBˆÈØ[]ŒHÜˆYØXÞH]]™\šYšXØ][ÛƒBˆ]]ÛÚË]]Ù\œ›Ü‹™\šYšYYÜ›ÝšY\ˆH™\šYžWÜÛÛÝØ[]ÝŒWÛÜ—ÛYØXÞJ]K˜Ü™X]WÜÛÛŠCBˆYˆ›Ý]]ÛÚÎƒBˆ™]\›ˆœÛÛšYžJ
Š˜]]Ù\œ›ÜŠKBƒBˆÈ\ÙH™\šYšYY›ÝšY\ˆY™\ÜÃBˆ›ÝšY\ˆH™\šYšYYÜ›ÝšY\ˆÜˆ
]K™Ù]
œ›ÝšY\—ÝˆŠHÜˆˆŠKœÝš\

CBˆYˆ›Ý›ÝšY\ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™È›ÝšY\ˆŠKBˆžNƒBˆ™YWØœ×Ú[H[
™YWØœÊCBˆ^Ù\
\Q\œ›Ü‹˜[YQ\œ›ÜŠNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[Y™YWØœÈŠKBˆYˆ™YWØœ×Ú[Üˆ™YWØœ×Ú[ˆLƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH™™YWØœÈÝ]Ùˆ˜[™ÙHŠKBˆØ[]ÜÛ˜\ÚÝHÙ]ÝØ[]Ø˜[[˜Ù\Ê›ÝšY\ŠCBˆÚÙ[œ×ØžWÜÞ[X›ÛHÝ™Ù]
œÞ[X›ÛŠNˆ›Üˆ[ˆØ[]ÜÛ˜\ÚÝ™Ù]
ÚÙ[œÈ‹×J_CBƒBˆ—ÛYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆØ×ÛYÙ\ˆHØYÚœÛÛŠÐ•×ÓQÑT—Ñ’SKßJCBˆ™WÛYÙ\ˆHØYÚœÛÛŠ‘WÓQÑT—Ñ’SKßJCBˆÝ\ÝÛWÝÚÙ[œÈHØYØÝ\ÝÛWÝÚÙ[œÊ
CBƒBˆYˆ™\ÛÛ™WÝÚÙ[—ÜÝ]JÞ[NˆÝŠNƒBˆYˆÞ[HOH•ˆŽƒBˆ™]\›ˆÃBˆœÞ[X›ÛŽˆÞ[KBˆ™XÚ[X[ÈŽˆ‹Bˆ›YÙ\ˆŽˆ—ÛYÙ\‹Bˆ˜˜[[˜ÙHŽˆXÚ[X[
ÝŠØ[]ÜÛ˜\ÚÝ™Ù]
ˆ‹Œ
JJKBˆœØ]™HŽˆ[X™NˆØ]™WÚœÛÛŠQÑT—Ñ’SK—ÛYÙ\ŠCBˆCBˆYˆÞ[HOH•Ð•ÈŽƒBˆ™]\›ˆÃBˆœÞ[X›ÛŽˆÞ[KBˆ™XÚ[X[ÈŽˆBˆ›YÙ\ˆŽˆØ×ÛYÙ\‹Bˆ˜˜[[˜ÙHŽˆXÚ[X[
ÝŠØ[]ÜÛ˜\ÚÝ™Ù]
ØÈ‹Œ
JJKBˆœØ]™HŽˆ[X™NˆØ]™WÚœÛÛŠÐ•×ÓQÑT—Ñ’SKØ×ÛYÙ\ŠCBˆCBˆYˆÞ[HOH“‘HŽƒBˆ™]\›ˆÃBˆœÞ[X›ÛŽˆÞ[KBˆ™XÚ[X[ÈŽˆ‹Bˆ›YÙ\ˆŽˆ™WÛYÙ\‹Bˆ˜˜[[˜ÙHŽˆXÚ[X[
ÝŠØ[]ÜÛ˜\ÚÝ™Ù]
›™H‹Œ
JJKBˆœØ]™HŽˆ[X™NˆØ]™WÚœÛÛŠ‘WÓQÑT—Ñ’SK™WÛYÙ\ŠCBˆCBˆÚÙ[—ÛY]HHÝ\ÝÛWÝÚÙ[œË™Ù]
Þ[JCBˆYˆ›ÝÚÙ[—ÛY]NƒBˆ™]\›ˆ›Û™CBˆÚÙ[—ÚYHÚÙ[—ÛY]K™Ù]
šYŠCBˆYˆ›ÝÚÙ[—ÚYƒBˆ™]\›ˆ›Û™CBˆÚÙ[—ÛYÙ\ˆHØYØÝ\ÝÛWÝÚÙ[—ÛYÙ\ŠÚÙ[—ÚY
CBˆXÚ[X[ÈH[
ÚÙ[—ÛY]K™Ù]
™XÚ[X[È‹ŠJCBˆ™]\›ˆÃBˆœÞ[X›ÛŽˆÞ[KBˆ™XÚ[X[ÈŽˆXÚ[X[ËBˆ›YÙ\ˆŽˆÚÙ[—ÛYÙ\‹BˆÚÙ[—ÚYŽˆÚÙ[—ÚYBˆ˜˜[[˜ÙHŽˆXÚ[X[
ÝŠÚÙ[—ÛYÙ\‹™Ù]
›ÝšY\‹Œ
JJKBˆœØ]™HŽˆ[X™HYÙ\]ÚÙ[—ÛYÙ\‹ÚÙ[—ÚY]ÚÙ[—ÚYˆØ]™WØÝ\ÝÛWÝÚÙ[—ÛYÙ\ŠÚÙ[—ÚYYÙ\ŠCBˆCBƒBˆYˆ×Ý[š]Ê[[Ý[ˆXÚ[X[XÚ[X[Îˆ[
NƒBˆØØ[HHXÚ[X[
L
H
ŠˆXÚ[X[ÃBˆ™]\›ˆ[

[[Ý[
ˆØØ[JK×Ú[YÜ˜[Ý˜[YJ›Ý[™[™ÏT“ÕS‘ÑÕÓŠJCBƒBˆYˆ˜[Y]WØ[™Ü™\\™JÞ[NˆÝ‹[]ˆXÚ[X[
NƒBˆÝ]HH™\ÛÛ™WÝÚÙ[—ÜÝ]JÞ[JCBˆYˆ›ÝÝ]NƒBˆ™]\›ˆ›Û™KœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOYˆ•[œÝ\ÜYÚÙ[ˆÜÞ[_HŠKBˆ[[Ý[Ý[š]ÈH×Ý[š]Ê[]Ý]VÈ™XÚ[X[È—JCBˆ˜[[˜ÙWÝ[š]ÈH×Ý[š]ÊÝ]VÈ˜˜[[˜ÙH—KÝ]VÈ™XÚ[X[È—JCBˆYˆ[[Ý[Ý[š]ÈHƒBˆ™]\›ˆ›Û™KœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH[[Ý[È]\Ý™HÜÚ]]™HŠKBˆYˆ˜[[˜ÙWÝ[š]È[[Ý[Ý[š]ÎƒBˆ™]\›ˆ›Û™KœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[œÝY™šXÚY[˜[[˜ÙH›ÜˆÛ™HÙˆHÚÙ[œÈ‹™\]Y\ÝY^ÈœÞ[X›ÛŽˆÞ[K˜[[Ý[Žˆ›Ø]
[]
_K]˜Z[X›OY›Ø]
Ý]VÈ˜˜[[˜ÙH—JJKBˆ™]\›ˆÝ]K›Û™K›Û™CBƒBˆÝ]WØK\œ—Ü™\ÜØK\œ—ØÛÙWØHH˜[Y]WØ[™Ü™\\™JÚÙ[—ØK[]ØJCBˆYˆ\œ—Ü™\ÜØNƒBˆ™]\›ˆ\œ—Ü™\ÜØK\œ—ØÛÙWØCBˆÝ]WØ‹\œ—Ü™\ÜØ‹\œ—ØÛÙWØˆH˜[Y]WØ[™Ü™\\™JÚÙ[—Ø‹[]ØŠCBˆYˆ\œ—Ü™\ÜØŽƒBˆ™]\›ˆ\œ—Ü™\ÜØ‹\œ—ØÛÙWØƒBƒBˆÙÙÙ\‹š[™›Ê–ØÜ™X]WÜÛÛH›ÝšY\I\ÈÚÙ[—ØOI\È[[Ý[ØOI\ÈÚÙ[—ØI\È[[Ý[ØI\È˜[[˜Ù\ÏI\È‹›ÝšY\‹ÚÙ[—ØK[]ØKÚÙ[—Ø‹[]Ø‹ÚÎˆÈ˜˜[[˜ÙHŽˆ‹™Ù]
˜˜[[˜ÙHŠK™XÚ[X[ÈŽˆ‹™Ù]
™XÚ[X[ÈŠHH›ÜˆËˆ[ˆÚÙ[œ×ØžWÜÞ[X›Ûš][\Ê
_JCBƒBˆ[]ØWÜ]X[^™YH[]ØKœ]X[^™JXÚ[X[
JHÈ
XÚ[X[
L
H
ŠˆÝ]WØVÈ™XÚ[X[È—JK›Ý[™[™ÏT“ÕS‘ÑÕÓŠCBˆ[]Ø—Ü]X[^™YH[]Ø‹œ]X[^™JXÚ[X[
JHÈ
XÚ[X[
L
H
ŠˆÝ]WØ–È™XÚ[X[È—JK›Ý[™[™ÏT“ÕS‘ÑÕÓŠCBƒBˆYˆYXÝ
Ý]K[]ˆXÚ[X[
NƒBˆXÚ[X[ÈHÝ]VÈ™XÚ[X[È—CBˆYÙ\ˆHÝ]VÈ›YÙ\ˆ—CBˆÝ\œ™[HXÚ[X[
ÝŠYÙ\‹™Ù]
›ÝšY\‹Œ
JJCBˆ™]×Ø˜[[˜ÙHH
Ý\œ™[H[]
Kœ]X[^™JXÚ[X[
JHÈ
XÚ[X[
L
H
ŠˆXÚ[X[ÊK›Ý[™[™ÏT“ÕS‘ÑÕÓŠCBˆYÙ\–Ü›ÝšY\—HH›Ø]
™]×Ø˜[[˜ÙJCBˆÝ]VÈœØ]™H—J
CBƒBˆYXÝ
Ý]WØK[]ØWÜ]X[^™Y
CBˆYXÝ
Ý]WØ‹[]Ø—Ü]X[^™Y
CBˆÈÜ™X]HÛÛBˆÛÛÈHØYÜÛÛÊ
CBˆÈ[œÝ\™HÛÛÙ\Û‰Ý[™XYH^\ÝBˆ›Üˆ[ˆÛÛÎƒBˆYˆ
™Ù]
ÚÙ[—ØHŠHOHÚÙ[—ØH[™™Ù]
ÚÙ[—ØˆŠHOHÚÙ[—ØŠHÜˆ
™Ù]
ÚÙ[—ØHŠHOHÚÙ[—Øˆ[™™Ù]
ÚÙ[—ØˆŠHOHÚÙ[—ØJNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH”ÛÛ[™XYH^\ÝÈŠKBˆÛÛÚYHÝŠ]ZY]ZY

JCBˆ[]ØWÙ›Ø]H›Ø]
[]ØWÜ]X[^™Y
CBˆ[]Ø—Ù›Ø]H›Ø]
[]Ø—Ü]X[^™Y
CBˆÈÛÛ\]HÚ\™\È\ÈÙ[ÛY]šXÈYX[ˆ
Ú[\YšYYÛÛœÝ[›ÙXÝ
CBˆžNƒBˆÚ\™\ÈH
[]ØWÙ›Ø]
ˆ[]Ø—Ù›Ø]
H
ŠˆCBˆ^Ù\^Ù\[ÛŽƒBˆÚ\™\ÈHZ[Š[]ØWÙ›Ø][]Ø—Ù›Ø]
CBˆÜÞ[X›ÛHˆ“^ÝÚÙ[—Ø_K^ÝÚÙ[—ØŸHƒBˆ™]×ÜÛÛHÃBˆšYŽˆÛÛÚYBˆ›˜[YHŽˆˆžÝÚÙ[—Ø_KÞÝÚÙ[—ØŸH‹BˆÚÙ[—ØHŽˆÚÙ[—ØKBˆÚÙ[—ØˆŽˆÚÙ[—Ø‹Bˆœ™\Ù\™\×ØHŽˆ›Ý[™
[]ØWÙ›Ø]Ý]WØVÈ™XÚ[X[È—JKBˆœ™\Ù\™\×ØˆŽˆ›Ý[™
[]Ø—Ù›Ø]Ý]WØ–È™XÚ[X[È—JKBˆÝ[ÜÚ\™\ÈŽˆ›Ý[™
Ú\™\ËŠKBˆ™™YWØœÈŽˆ™YWØœ×Ú[Bˆ›ÜÞ[X›ÛŽˆÜÞ[X›ÛBˆœ›ÝšY\œÈŽˆÃBˆ›ÝšY\Žˆ›Ý[™
Ú\™\ËŠCBˆKBˆÈ]ZXHSSH[Ûš]Üš[™ÈY]šXÜÃBˆ›Û[YWÌŽˆŒBˆ›Û[YWÝÝ[ŽˆŒBˆ™™Y\×ØÛÛXÝYŽˆŒBˆ˜Ü™X]YØ]Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆ›\ÝÜÝØ\Ý[YHŽˆ›Û™KBˆCBˆÛÛË˜\[™
™]×ÜÛÛ
CBˆØ]™WÜÛÛÊÛÛÊCBˆÈ™XÛÜ™˜[œØXÝ[ÛƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÚYHˆ”ÓÓPÔ‘PUK^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆHÃBˆ\HŽˆœÛÛØÜ™X]H‹BˆœÛÛÚYŽˆÛÛÚYBˆÚÙ[—ØHŽˆÚÙ[—ØKBˆÚÙ[—ØˆŽˆÚÙ[—Ø‹Bˆ™\ÜÚ]YØHŽˆ›Ý[™
[]ØWÙ›Ø]Ý]WØVÈ™XÚ[X[È—JKBˆ™\ÜÚ]YØˆŽˆ›Ý[™
[]Ø—Ù›Ø]Ý]WØ–È™XÚ[X[È—JKBˆœ›ÝšY\ˆŽˆ›ÝšY\‹Bˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ™]™[Ý\HŽˆ”ÓÓÐÔ‘PUH‹BˆœÛÛÙ]™[ŽˆÃBˆÚÙ[HŽˆÚÙ[—ØKBˆÚÙ[ˆŽˆÚÙ[—Ø‹Bˆ™™YWØœÈŽˆ™YWØœ×Ú[Bˆ›ÜÞ[X›ÛŽˆÜÞ[X›ÛBˆKBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆ\]WÛ\ÝØ›ØÚÊ\×Ø›ØÚÏQ˜[ÙJCBˆžNƒBˆœ›ØYØ\ÝÝ

CBˆ^Ù\^Ù\[ÛŽƒBˆ\ÜÃBˆ™]\›ˆœÛÛšYžJÝ]\ÏHœÝXØÙ\ÜÈ‹ÛÛ[™]×ÜÛÛ
KŒCBƒBƒBˆÈ8¥ 8¥ 8¥ QTURQUHÈVTÕS‘ÈÓÓ8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ B\œ›Ý]J‹Ø\KÝŒKÜÛÛËØYÛ\]ZY]H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWØYÛ\]ZY]J
NƒBˆˆˆƒBˆY\]ZY]HÈ[ˆ^\Ý[™ÈÛÛˆÚ\™\È\™HZ[Y›ÜÜ[Û˜[KƒBƒBˆ™\]Y\Ý›ÙNƒBˆÃBˆœÛÛÚYŽˆ]ZY‹‹ˆ‹Bˆ˜[[Ý[ØHŽˆLŒBˆ˜[[Ý[ØˆŽˆŒKBˆœ›ÝšY\—ÝˆŽˆ•‹‹‹ˆ‹Bˆ˜]]ÜÙXÜ™]Žˆ‹‹‹ˆ‹Bˆœ\ÜÜ˜\ÙHŽˆ‹‹‹ˆƒBˆCBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆÈÝ\ÜØ[]ŒPZ[ÚYÛ™Y™\]Y\Ý›Ü›X]Ú\™HÛÛ\˜[\È\™H™\ÝY[™\ˆœ^[ØYƒBˆ[›™\ˆH]K™Ù]
œ^[ØYŠHÜˆßCBƒBˆÛÛÚYH
]K™Ù]
œÛÛÚYŠHÜˆ[›™\‹™Ù]
œÛÛÚYŠHÜˆˆŠKœÝš\

CBˆ[]ØWÜ˜]ÈH]K™Ù]
˜[[Ý[ØHŠHÜˆ[›™\‹™Ù]
˜[[Ý[ØHŠHÜˆBˆ[]Ø—Ü˜]ÈH]K™Ù]
˜[[Ý[ØˆŠHÜˆ[›™\‹™Ù]
˜[[Ý[ØˆŠHÜˆBˆ›ÝšY\ˆH
]K™Ù]
œ›ÝšY\—ÝˆŠHÜˆ]K™Ù]
˜Ø[›ÛšXØ[ÝŒWØY™\ÜÈŠHÜˆ]K™Ù]
™œ›ÛHŠHÜˆ[›™\‹™Ù]
œ›ÝšY\—ÝˆŠHÜˆˆŠKœÝš\

CBˆ]]ÜÙXÜ™]H
]K™Ù]
˜]]ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH
]K™Ù]
œ\ÜÜ˜\ÙHŠHÜˆˆŠKœÝš\

CBˆ™Y™\œ™\ˆH
]K™Ù]
œ™Y™\œ™\ˆŠHÜˆ[›™\‹™Ù]
œ™Y™\œ™\ˆŠHÜˆˆŠKœÝš\

CBƒBˆÈ˜[Y]H[œ]ÃBˆžNƒBˆ[]ØHH›Ø]
[]ØWÜ˜]ÊCBˆ[]ØˆH›Ø]
[]Ø—Ü˜]ÊCBˆ^Ù\
\Q\œ›Ü‹˜[YQ\œ›ÜŠNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[Y[[Ý[ÈŠKBƒBˆYˆ›ÝÛÛÚYÜˆ[]ØHHÜˆ[]ØˆHƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[Y[œ]ŠKBƒBˆÈØ[]ŒHÜˆYØXÞH]]™\šYšXØ][ÛƒBˆ]]ÛÚË]]Ù\œ›Ü‹™\šYšYYÜ›ÝšY\ˆH™\šYžWÜÛÛÝØ[]ÝŒWÛÜ—ÛYØXÞJ]K˜YÛ\]ZY]HŠCBˆYˆ›Ý]]ÛÚÎƒBˆ™]\›ˆœÛÛšYžJ
Š˜]]Ù\œ›ÜŠKBƒBˆÈ\ÙH™\šYšYY›ÝšY\ˆY™\ÜÃBˆ›ÝšY\ˆH™\šYšYYÜ›ÝšY\ˆÜˆ
]K™Ù]
œ›ÝšY\—ÝˆŠHÜˆˆŠKœÝš\

CBˆYˆ›Ý›ÝšY\ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™È›ÝšY\ˆŠKBƒBˆÈØYÛÛBˆÛÛÈHØYÜÛÛÊ
CBˆÛÛH™^

›Üˆ[ˆÛÛÈYˆ™Ù]
šYŠHOHÛÛÚY
K›Û™JCBˆYˆ›ÝÛÛƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH”ÛÛ›Ý›Ý[™ŠKBƒBˆÚÙ[—ØHHÛÛÈÚÙ[—ØH—CBˆÚÙ[—ØˆHÛÛÈÚÙ[—Øˆ—CBˆ™\Ù\™\×ØHH›Ø]
ÛÛÈœ™\Ù\™\×ØH—JCBˆ™\Ù\™\×ØˆH›Ø]
ÛÛÈœ™\Ù\™\×Øˆ—JCBˆÝ[ÜÚ\™\ÈH›Ø]
ÛÛÈÝ[ÜÚ\™\È—JCBƒBˆÈÚXÚÈYˆ[[Ý[ÈXZ[Z[ˆH˜][È
[ÝÈ‰HÛ\YÙJCBˆ^XÝYÜ˜][ÈH™\Ù\™\×ØHÈ™\Ù\™\×ØˆYˆ™\Ù\™\×Øˆˆ[ÙHBˆ›ÝšYYÜ˜][ÈH[]ØHÈ[]ØˆYˆ[]Øˆˆ[ÙHBƒBˆYˆ™\Ù\™\×ØHˆ[™™\Ù\™\×Øˆˆ[™XœÊ^XÝYÜ˜][ÈH›ÝšYYÜ˜][ÊHÈX^
^XÝYÜ˜][ËŒJHˆŒŽƒBˆ™\]Z\™YØˆH›Ý[™
[]ØHÈ^XÝYÜ˜][ËŠHYˆ^XÝYÜ˜][Èˆ[ÙHBˆZ[—ØˆH›Ý[™
™\]Z\™YØˆ
ˆŽNŠCBˆX^ØˆH›Ý[™
™\]Z\™YØˆ
ˆKŒ‹ŠCBˆ™]\›ˆœÛÛšYžJBˆÝ]\ÏH™\œ›Üˆ‹Bˆ\œ›ÜHœ˜][×ÛZ\ÛX]Ú‹BˆY\ÜØYÙOJBˆˆ[[Ý[Z\ÛX]ÚˆØ[]Ø_HÝÚÙ[—Ø_H™\]Z\™\ÈÜ™\]Z\™YØŸHÝÚÙ[—ØŸHƒBˆˆŠ0¬L‰HHÛZ[—ØŸx $ÞÛX^ØŸJKˆ[ÝH›ÝšYYØ[]ØŸHÝÚÙ[—ØŸKˆƒBˆ
KBˆ™\]Z\™YØ[[Ý[Ø\™\]Z\™YØ‹BˆZ[—Ø[[Ý[Ø[Z[—Ø‹BˆX^Ø[[Ý[Ø[X^Ø‹Bˆ^XÝYÜ˜][Ï\›Ý[™
^XÝYÜ˜][ËŠKBˆ›ÝšYYÜ˜][Ï\›Ý[™
›ÝšYYÜ˜][ËŠKBˆÚÙ[—ØO]ÚÙ[—ØKBˆÚÙ[—Ø]ÚÙ[—Ø‹Bˆ
KBƒBˆÈÚXÚÈ˜[[˜Ù\ÃBˆ—ÛYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆØ×ÛYÙ\ˆHØYÚœÛÛŠÐ•×ÓQÑT—Ñ’SKßJCBˆ™WÛYÙ\ˆHØYÚœÛÛŠ‘WÓQÑT—Ñ’SKßJCBˆÚÙ[—Ø˜[[˜Ù\ÈHØYÝÚÙ[—Ø˜[[˜Ù\Ê
CBƒBˆYˆ]˜Z[X›WØ˜[[˜ÙJÞ[JNƒBˆYˆÞ[HOH•ˆŽƒBˆ™]\›ˆ›Ø]
—ÛYÙ\‹™Ù]
›ÝšY\‹Œ
JCBˆYˆÞ[HOH•Ð•ÈŽƒBˆ™]\›ˆ›Ø]
Ø×ÛYÙ\‹™Ù]
›ÝšY\‹Œ
JCBˆYˆÞ[HOH“‘HŽƒBˆ™]\›ˆ›Ø]
™WÛYÙ\‹™Ù]
›ÝšY\‹Œ
JCBƒBˆÝ\ÝÛWÛYÙ\ˆHØYØÝ\ÝÛWÝÚÙ[—ÛYÙ\—ØžWÜÞ[X›Û
Þ[JHÜˆßCBˆYÙ\—Ø˜[[˜ÙHH›Ø]
Ý\ÝÛWÛYÙ\‹™Ù]
›ÝšY\‹Œ
JCBˆÚÙ[—Ø˜[[˜ÙHH›Ø]
ÚÙ[—Ø˜[[˜Ù\Ë™Ù]
Þ[KßJK™Ù]
›ÝšY\‹Œ
JCBˆ™]\›ˆYÙ\—Ø˜[[˜ÙH
ÈÚÙ[—Ø˜[[˜ÙCBƒBˆ]˜Z[X›WØHH]˜Z[X›WØ˜[[˜ÙJÚÙ[—ØJCBˆ]˜Z[X›WØˆH]˜Z[X›WØ˜[[˜ÙJÚÙ[—ØŠCBƒBˆYˆ]˜Z[X›WØH[]ØHÜˆ]˜Z[X›WØˆ[]ØŽƒBˆ˜Z[[™×ÝÚÙ[ˆHÚÙ[—ØHYˆ]˜Z[X›WØH[]ØH[ÙHÚÙ[—ØƒBˆ™\]Z\™YØ[]H[]ØHYˆ]˜Z[X›WØH[]ØH[ÙH[]ØƒBˆ]˜Z[X›WØ[]H]˜Z[X›WØHYˆ]˜Z[X›WØH[]ØH[ÙH]˜Z[X›WØƒBˆÙÙÙ\‹Ø\›š[™ÊBˆ–ØYÛ\]ZY]WVÚ[œÝY™šXÚY[H›ÝšY\I\ÈÚÙ[I\È™\]Z\™YI\È]˜Z[X›OI\È‹Bˆ›ÝšY\‹Bˆ˜Z[[™×ÝÚÙ[‹Bˆ™\]Z\™YØ[]Bˆ]˜Z[X›WØ[]Bˆ
CBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[œÝY™šXÚY[˜[[˜ÙHŠKBƒBˆÈYXÝ˜[[˜Ù\ÃBˆYˆYXÝ
Þ[K[]
NƒBˆYˆÞ[HOH•ˆŽƒBˆ—ÛYÙ\–Ü›ÝšY\—HH›Ý[™
›Ø]
—ÛYÙ\‹™Ù]
›ÝšY\‹Œ
JHH[]ŠCBˆ[YˆÞ[HOH•Ð•ÈŽƒBˆØ×ÛYÙ\–Ü›ÝšY\—HH›Ý[™
›Ø]
Ø×ÛYÙ\‹™Ù]
›ÝšY\‹Œ
JHH[]ŠCBˆ[YˆÞ[HOH“‘HŽƒBˆ™WÛYÙ\–Ü›ÝšY\—HH›Ý[™
›Ø]
™WÛYÙ\‹™Ù]
›ÝšY\‹Œ
JHH[]ŠCBˆ[ÙNƒBˆÝ\ÝÛWÛYÙ\ˆHØYØÝ\ÝÛWÝÚÙ[—ÛYÙ\—ØžWÜÞ[X›Û
Þ[JHÜˆßCBˆYÙ\—Ø˜[[˜ÙHH›Ø]
Ý\ÝÛWÛYÙ\‹™Ù]
›ÝšY\‹Œ
JCBˆYXÝÙœ›ÛWÛYÙ\ˆHZ[ŠYÙ\—Ø˜[[˜ÙK[]
CBˆ™[XZ[š[™ÈH[]HYXÝÙœ›ÛWÛYÙ\ƒBˆÝ\ÝÛWÛYÙ\–Ü›ÝšY\—HH›Ý[™
YÙ\—Ø˜[[˜ÙHHYXÝÙœ›ÛWÛYÙ\‹ŠCBˆØ]™WØÝ\ÝÛWÝÚÙ[—ÛYÙ\—ØžWÜÞ[X›Û
Þ[KÝ\ÝÛWÛYÙ\ŠCBƒBˆYˆ™[XZ[š[™ÈˆƒBˆÚÙ[—Ø˜[[˜Ù\ËœÙ]Y˜][
Þ[KßJCBˆÚÙ[—Ø˜[[˜Ù\ÖÜÞ[WVÜ›ÝšY\—HH›Ý[™
›Ø]
ÚÙ[—Ø˜[[˜Ù\ÖÜÞ[WK™Ù]
›ÝšY\‹Œ
JHH™[XZ[š[™ËŠCBƒBˆYXÝ
ÚÙ[—ØK[]ØJCBˆYXÝ
ÚÙ[—Ø‹[]ØŠCBƒBˆØ]™WÚœÛÛŠQÑT—Ñ’SK—ÛYÙ\ŠCBˆØ]™WÚœÛÛŠÐ•×ÓQÑT—Ñ’SKØ×ÛYÙ\ŠCBˆØ]™WÚœÛÛŠ‘WÓQÑT—Ñ’SK™WÛYÙ\ŠCBˆØ]™WÝÚÙ[—Ø˜[[˜Ù\ÊÚÙ[—Ø˜[[˜Ù\ÊCBƒBˆÈZ[Ú\™\È›ÜÜ[Û˜[È\]ZY]HYYBˆÈÚ\™\×ÛZ[YHZ[Š[]ØHÈ™\Ù\™\×ØK[]ØˆÈ™\Ù\™\×ØŠH
ˆÝ[ÜÚ\™\ÃBˆÚ\™\×ÛZ[YH
[]ØHÈ™\Ù\™\×ØJH
ˆÝ[ÜÚ\™\ÈYˆ™\Ù\™\×ØHˆ[ÙH
[]ØH
ˆ[]ØŠH
ŠˆCBƒBˆÈ\]HÛÛBˆÛÛÈœ™\Ù\™\×ØH—HH›Ý[™
™\Ù\™\×ØH
È[]ØKŠCBˆÛÛÈœ™\Ù\™\×Øˆ—HH›Ý[™
™\Ù\™\×Øˆ
È[]Ø‹ŠCBˆÛÛÈÝ[ÜÚ\™\È—HH›Ý[™
Ý[ÜÚ\™\È
ÈÚ\™\×ÛZ[YŠCBƒBˆYˆœ›ÝšY\œÈˆ›Ý[ˆÛÛƒBˆÛÛÈœ›ÝšY\œÈ—HHßCBˆÛÛÈœ›ÝšY\œÈ—VÜ›ÝšY\—HH›Ý[™
›Ø]
ÛÛÈœ›ÝšY\œÈ—K™Ù]
›ÝšY\‹Œ
JH
ÈÚ\™\×ÛZ[YŠCBƒBˆÈ˜XÚÈ™Y™\œ˜[Yˆ›ÝšYY[™˜[YBˆ™Y™\œ˜[Ø›Û\ÈHBˆYˆ™Y™\œ™\ˆ[™˜[Y]WÝ—ØY™\ÜÊ™Y™\œ™\ŠH[™™Y™\œ™\ˆOH›ÝšY\ŽƒBˆYˆœ™Y™\œ˜[Èˆ›Ý[ˆÛÛƒBˆÛÛÈœ™Y™\œ˜[È—HHßCBˆÈÛ›H˜XÚÈYˆ\È\Èš\œÝ[YHY[™È\]ZY]H
™]È›ÝšY\ŠCBˆYˆ›ÝšY\ˆ›Ý[ˆÛÛÈœ™Y™\œ˜[È—NƒBˆÛÛÈœ™Y™\œ˜[È—VÜ›ÝšY\—HH™Y™\œ™\ƒBˆÈÚ]™H™Y™\œ™\ˆ›Û\ÈÚ\™\È
IHÙˆ™]ÈÚ\™\ÊCBˆ™Y™\œ˜[Ø›Û\ÈH›Ý[™
Ú\™\×ÛZ[Y
ˆŒKŠCBˆÛÛÈœ›ÝšY\œÈ—VÜ™Y™\œ™\—HH›Ý[™
›Ø]
ÛÛÈœ›ÝšY\œÈ—K™Ù]
™Y™\œ™\‹Œ
JH
È™Y™\œ˜[Ø›Û\ËŠCBˆÛÛÈÝ[ÜÚ\™\È—HH›Ý[™
›Ø]
ÛÛÈÝ[ÜÚ\™\È—JH
È™Y™\œ˜[Ø›Û\ËŠCBˆÙÙÙ\‹š[™›Êˆ”™Y™\œ˜[›Û\ÎˆÜ™Y™\œ˜[Ø›Û\ßHÚ\™\ÈÈÜ™Y™\œ™\ŸH›Üˆ™Y™\œš[™ÈÜ›ÝšY\ŸHŠCBƒBˆØ]™WÜÛÛÊÛÛÊCBƒBˆÈ™XÛÜ™˜[œØXÝ[ÛƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÚYHˆ”ÓÓPQ^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆHÃBˆšÚ[™Žˆ›\]ZY]WØY‹Bˆ\HŽˆ›\]ZY]WØY‹ÈÙY\›Üˆ˜XÚÝØ\™ÈÛÛ\]Xš[]CBˆœÛÛÚYŽˆÛÛÚYBˆÚÙ[—ØHŽˆÚÙ[—ØKBˆÚÙ[—ØˆŽˆÚÙ[—Ø‹BˆœÞ[X›ÛÚ[ˆŽˆÚÙ[—ØKBˆœÞ[X›ÛÚ[ŒˆŽˆÚÙ[—Ø‹BˆœÞ[X›ÛÛÝ]ŽˆÚÙ[—Ø‹Bˆ˜[[Ý[Ú[ˆŽˆ[]ØKBˆ˜[[Ý[Ú[ŒˆŽˆ[]Ø‹Bˆ˜[[Ý[ÛÝ]Žˆ[]Ø‹Bˆ˜YYØHŽˆ[]ØKBˆ˜YYØˆŽˆ[]Ø‹Bˆ˜[[Ý[ÈŽˆÃBˆÈœÞ[X›ÛŽˆÚÙ[—ØK˜[[Ý[Žˆ[]Ø_KBˆÈœÞ[X›ÛŽˆÚÙ[—Ø‹˜[[Ý[Žˆ[]ØŸKBˆKBˆœÚ\™\×ÛZ[YŽˆÚ\™\×ÛZ[YBˆ™œ›ÛHŽˆ›ÝšY\‹BˆÈŽˆˆœÛÛÞÜÛÛÚYÎŽ_H‹Bˆœ›ÝšY\ˆŽˆ›ÝšY\‹Bˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ›Y]Y]HŽˆÈ™™X]\™HŽˆœÛÛÈ‹˜š[[™×Ý[š]ŽˆˆŸKBˆ™]™[Ý\HŽˆQÓTH‹BˆœÝX\HŽˆ˜YÛ\H‹BˆœÛÛÙ]™[ŽˆÃBˆÚÙ[HŽˆÚÙ[—ØKBˆ˜[[Ý[HŽˆ[]ØKBˆÚÙ[ˆŽˆÚÙ[—Ø‹Bˆ˜[[Ý[ˆŽˆ[]Ø‹Bˆ›ÛZ[YŽˆÚ\™\×ÛZ[YBˆœZ\ˆŽˆˆžÝÚÙ[—Ø_KÞÝÚÙ[—ØŸH‹Bˆœ™\Ù\™\ÈŽˆÃBˆÚÙ[HŽˆÛÛÈœ™\Ù\™\×ØH—KBˆÚÙ[ˆŽˆÛÛÈœ™\Ù\™\×Øˆ—KBˆKBˆœ™\Ù\™\×ØY\ˆŽˆÃBˆÚÙ[HŽˆÛÛÈœ™\Ù\™\×ØH—KBˆÚÙ[ˆŽˆÛÛÈœ™\Ù\™\×Øˆ—KBˆKBˆ˜[[Ý[ÈŽˆÃBˆÈœÞ[X›ÛŽˆÚÙ[—ØK˜[[Ý[Žˆ[]Ø_KBˆÈœÞ[X›ÛŽˆÚÙ[—Ø‹˜[[Ý[Žˆ[]ØŸKBˆKBˆKBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆ\]WÛ\ÝØ›ØÚÊ\×Ø›ØÚÏQ˜[ÙJCBˆÈš^ˆ\œÚ\Ý	ˆ[™^ÛÈYÛ\]ZY]HÚÝÜÈ[ˆØ[]\ÝÜžH	ˆÙ™YYBˆ\œÚ\ÝÛ›Ü›X[^™YÝ

CBˆžNƒBˆÚ[™^Ý˜[œØXÝ[Û—Ù]™[

CBˆ^Ù\^Ù\[ÛŽƒBˆ\ÜÃBƒBˆžNƒBˆœ›ØYØ\ÝÝ

CBˆ^Ù\^Ù\[ÛŽƒBˆ\ÜÃBƒBˆ™\ÜÛœÙHHÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹BˆœÚ\™\×ÛZ[YŽˆÚ\™\×ÛZ[YBˆÝ[ÜÚ\™\ÈŽˆÛÛÈÝ[ÜÚ\™\È—KBˆœ›ÝšY\—ÜÚ\™\ÈŽˆÛÛÈœ›ÝšY\œÈ—VÜ›ÝšY\—CBˆCBƒBˆYˆ™Y™\œ˜[Ø›Û\ÈˆƒBˆ™\ÜÛœÙVÈœ™Y™\œ˜[Ø›Û\È—HH™Y™\œ˜[Ø›Û\ÃBˆ™\ÜÛœÙVÈœ™Y™\œ™\ˆ—HH™Y™\œ™\ƒBƒBˆ™]\›ˆœÛÛšYžJ™\ÜÛœÙJKŒBƒBƒBˆÈ[X\È›ÜˆYÛ\]ZY]HÚ]Ý]™\œÚ[Ûˆ™Yš^B\œ›Ý]J‹Ø\KÜÛÛËØYÛ\]ZY]H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÜÛÛ×ØYÛ\]ZY]WØ[X\Ê
NƒBˆˆˆ[X\È›ÜˆYÛ\]ZY]HÚ]Ý]ÝŒKÈ™Yš^ˆˆˆƒBˆ™]\›ˆ\WÝŒWØYÛ\]ZY]J
CBƒBƒBˆÈ8¥ 8¥ 8¥ ‘SSÕ‘HTURQUH”“ÓHÓÓ8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ B\œ›Ý]J‹Ø\KÝŒKÜÛÛËÜ™[[Ý™WÛ\]ZY]H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÜ™[[Ý™WÛ\]ZY]J
NƒBˆˆˆƒBˆ™[[Ý™H\]ZY]Hœ›ÛHHÛÛžH\›š[™ÈÚ\™\ËƒBƒBˆ™\]Y\Ý›ÙNƒBˆÃBˆœÛÛÚYŽˆ]ZY‹‹ˆ‹BˆœÚ\™\ÈŽˆLŒBˆœ›ÝšY\—ÝˆŽˆ•‹‹‹ˆ‹Bˆ˜]]ÜÙXÜ™]Žˆ‹‹‹ˆ‹Bˆœ\ÜÜ˜\ÙHŽˆ‹‹‹ˆƒBˆCBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆÛÛÚYH
]K™Ù]
œÛÛÚYŠHÜˆˆŠKœÝš\

CBˆÚ\™\×Ü˜]ÈH]K™Ù]
œÚ\™\È‹
CBˆ›ÝšY\ˆH
]K™Ù]
œ›ÝšY\—ÝˆŠHÜˆˆŠKœÝš\

CBˆ]]ÜÙXÜ™]H
]K™Ù]
˜]]ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH
]K™Ù]
œ\ÜÜ˜\ÙHŠHÜˆˆŠKœÝš\

CBƒBˆžNƒBˆÚ\™\ÈH›Ø]
Ú\™\×Ü˜]ÊCBˆ^Ù\
\Q\œ›Ü‹˜[YQ\œ›ÜŠNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[YÚ\™\È[[Ý[ŠKBƒBˆYˆ›ÝÛÛÚYÜˆÚ\™\ÈHƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[Y[œ]ŠKBƒBˆÈØ[]ŒHÜˆYØXÞH]]™\šYšXØ][ÛƒBˆ]]ÛÚË]]Ù\œ›Ü‹™\šYšYYÜ›ÝšY\ˆH™\šYžWÜÛÛÝØ[]ÝŒWÛÜ—ÛYØXÞJ]Kœ™[[Ý™WÛ\]ZY]HŠCBˆYˆ›Ý]]ÛÚÎƒBˆ™]\›ˆœÛÛšYžJ
Š˜]]Ù\œ›ÜŠKBƒBˆÈ\ÙH™\šYšYY›ÝšY\ˆY™\ÜÃBˆ›ÝšY\ˆH™\šYšYYÜ›ÝšY\ˆÜˆ
]K™Ù]
œ›ÝšY\—ÝˆŠHÜˆˆŠKœÝš\

CBˆYˆ›Ý›ÝšY\ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™È›ÝšY\ˆŠKBƒBˆÈØYÛÛBˆÛÛÈHØYÜÛÛÊ
CBˆÛÛH™^

›Üˆ[ˆÛÛÈYˆ™Ù]
šYŠHOHÛÛÚY
K›Û™JCBˆYˆ›ÝÛÛƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH”ÛÛ›Ý›Ý[™ŠKBƒBˆÈÚXÚÈ›ÝšY\ˆ\È[›ÝYÚÚ\™\ÃBˆ›ÝšY\—ÜÚ\™\ÈH›Ø]
ÛÛ™Ù]
œ›ÝšY\œÈ‹ßJK™Ù]
›ÝšY\‹Œ
JCBˆYˆ›ÝšY\—ÜÚ\™\ÈÚ\™\ÎƒBˆ™]\›ˆœÛÛšYžJBˆÝ]\ÏH™\œ›Üˆ‹BˆY\ÜØYÙOH’[œÝY™šXÚY[Ú\™\È‹Bˆ[Ý\—ÜÚ\™\Ï\›ÝšY\—ÜÚ\™\ËBˆ™\]Y\ÝY\Ú\™\ÃBˆ
KBƒBˆÚÙ[—ØHHÛÛÈÚÙ[—ØH—CBˆÚÙ[—ØˆHÛÛÈÚÙ[—Øˆ—CBˆ™\Ù\™\×ØHH›Ø]
ÛÛÈœ™\Ù\™\×ØH—JCBˆ™\Ù\™\×ØˆH›Ø]
ÛÛÈœ™\Ù\™\×Øˆ—JCBˆÝ[ÜÚ\™\ÈH›Ø]
ÛÛÈÝ[ÜÚ\™\È—JCBƒBˆÈØ[Ý[]HÚÙ[œÈÈ™]\›ƒBˆÚ\™WÙœ˜XÝ[ÛˆHÚ\™\ÈÈÝ[ÜÚ\™\ÃBˆ[]ØWÜ™]\›ˆH™\Ù\™\×ØH
ˆÚ\™WÙœ˜XÝ[ÛƒBˆ[]Ø—Ü™]\›ˆH™\Ù\™\×Øˆ
ˆÚ\™WÙœ˜XÝ[ÛƒBƒBˆÈ\]HÛÛBˆÛÛÈœ™\Ù\™\×ØH—HH›Ý[™
™\Ù\™\×ØHH[]ØWÜ™]\›‹ŠCBˆÛÛÈœ™\Ù\™\×Øˆ—HH›Ý[™
™\Ù\™\×ØˆH[]Ø—Ü™]\›‹ŠCBˆÛÛÈÝ[ÜÚ\™\È—HH›Ý[™
Ý[ÜÚ\™\ÈHÚ\™\ËŠCBˆÛÛÈœ›ÝšY\œÈ—VÜ›ÝšY\—HH›Ý[™
›ÝšY\—ÜÚ\™\ÈHÚ\™\ËŠCBƒBˆÈ™[[Ý™H›ÝšY\ˆYˆÚ\™\ÈHBˆYˆÛÛÈœ›ÝšY\œÈ—VÜ›ÝšY\—HHƒBˆ[ÛÛÈœ›ÝšY\œÈ—VÜ›ÝšY\—CBƒBˆØ]™WÜÛÛÊÛÛÊCBƒBˆÈÜ™Y]ÚÙ[œÈ˜XÚÈÈ›ÝšY\ƒBˆ—ÛYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆØ×ÛYÙ\ˆHØYÚœÛÛŠÐ•×ÓQÑT—Ñ’SKßJCBˆÚÙ[—Ø˜[[˜Ù\ÈHØYÝÚÙ[—Ø˜[[˜Ù\Ê
CBƒBˆYˆÜ™Y]
Þ[K[]
NƒBˆYˆÞ[HOH•ˆŽƒBˆ—ÛYÙ\–Ü›ÝšY\—HH›Ý[™
›Ø]
—ÛYÙ\‹™Ù]
›ÝšY\‹Œ
JH
È[]ŠCBˆ[YˆÞ[HOH•Ð•ÈŽƒBˆØ×ÛYÙ\–Ü›ÝšY\—HH›Ý[™
›Ø]
Ø×ÛYÙ\‹™Ù]
›ÝšY\‹Œ
JH
È[]ŠCBˆ[ÙNƒBˆÚÙ[—Ø˜[[˜Ù\ËœÙ]Y˜][
Þ[KßJCBˆÚÙ[—Ø˜[[˜Ù\ÖÜÞ[WVÜ›ÝšY\—HH›Ý[™
›Ø]
ÚÙ[—Ø˜[[˜Ù\ÖÜÞ[WK™Ù]
›ÝšY\‹Œ
JH
È[]ŠCBƒBˆÜ™Y]
ÚÙ[—ØK[]ØWÜ™]\›ŠCBˆÜ™Y]
ÚÙ[—Ø‹[]Ø—Ü™]\›ŠCBƒBˆØ]™WÚœÛÛŠQÑT—Ñ’SK—ÛYÙ\ŠCBˆØ]™WÚœÛÛŠÐ•×ÓQÑT—Ñ’SKØ×ÛYÙ\ŠCBˆØ]™WÝÚÙ[—Ø˜[[˜Ù\ÊÚÙ[—Ø˜[[˜Ù\ÊCBƒBˆÈ™XÛÜ™˜[œØXÝ[ÛƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÚYHˆ”ÓÓT‘SSÕ‘K^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆHÃBˆšÚ[™Žˆ›\]ZY]WÜ™[[Ý™H‹Bˆ\HŽˆ›\]ZY]WÜ™[[Ý™H‹ÈÙY\›Üˆ˜XÚÝØ\™ÈÛÛ\]Xš[]CBˆœÛÛÚYŽˆÛÛÚYBˆÚÙ[—ØHŽˆÚÙ[—ØKBˆÚÙ[—ØˆŽˆÚÙ[—Ø‹BˆœÞ[X›ÛÚ[ˆŽˆÚÙ[—ØKBˆœÞ[X›ÛÚ[ŒˆŽˆÚÙ[—Ø‹BˆœÞ[X›ÛÛÝ]ŽˆÚÙ[—Ø‹Bˆ˜[[Ý[Ú[ˆŽˆ[]ØWÜ™]\›‹Bˆ˜[[Ý[Ú[ŒˆŽˆ[]Ø—Ü™]\›‹Bˆ˜[[Ý[ÛÝ]Žˆ[]Ø—Ü™]\›‹BˆÚ]˜]Û—ØHŽˆ[]ØWÜ™]\›‹BˆÚ]˜]Û—ØˆŽˆ[]Ø—Ü™]\›‹Bˆ˜[[Ý[ÈŽˆÃBˆÈœÞ[X›ÛŽˆÚÙ[—ØK˜[[Ý[Žˆ[]ØWÜ™]\›ŸKBˆÈœÞ[X›ÛŽˆÚÙ[—Ø‹˜[[Ý[Žˆ[]Ø—Ü™]\›ŸKBˆKBˆœÚ\™\×Ø\›™YŽˆÚ\™\ËBˆ™œ›ÛHŽˆˆœÛÛÞÜÛÛÚYÎŽ_H‹BˆÈŽˆ›ÝšY\‹Bˆœ›ÝšY\ˆŽˆ›ÝšY\‹Bˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ›Y]Y]HŽˆÈ™™X]\™HŽˆœÛÛÈ‹˜š[[™×Ý[š]ŽˆˆŸKBˆ™]™[Ý\HŽˆ”‘SSÕ‘WÓTH‹BˆœÝX\HŽˆœ™[[Ý™WÛ\H‹BˆœÛÛÙ]™[ŽˆÃBˆ›Ø\›™YŽˆÚ\™\ËBˆ›Ý]HŽˆ[]ØWÜ™]\›‹Bˆ›Ý]ˆŽˆ[]Ø—Ü™]\›‹BˆœZ\ˆŽˆˆžÝÚÙ[—Ø_KÞÝÚÙ[—ØŸH‹Bˆœ™\Ù\™\ÈŽˆÃBˆÚÙ[HŽˆÛÛÈœ™\Ù\™\×ØH—KBˆÚÙ[ˆŽˆÛÛÈœ™\Ù\™\×Øˆ—KBˆKBˆœ™\Ù\™\×ØY\ˆŽˆÃBˆÚÙ[HŽˆÛÛÈœ™\Ù\™\×ØH—KBˆÚÙ[ˆŽˆÛÛÈœ™\Ù\™\×Øˆ—KBˆKBˆ˜[[Ý[ÈŽˆÃBˆÈœÞ[X›ÛŽˆÚÙ[—ØK˜[[Ý[Žˆ[]ØWÜ™]\›ŸKBˆÈœÞ[X›ÛŽˆÚÙ[—Ø‹˜[[Ý[Žˆ[]Ø—Ü™]\›ŸKBˆKBˆKBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆ\œÚ\ÝÛ›Ü›X[^™YÝ

CBˆ\]WÛ\ÝØ›ØÚÊ\×Ø›ØÚÏQ˜[ÙJCBˆÈš^ˆ[™^™[[Ý™WÛ\]ZY]HÛÈ]\X\œÈ[ˆØ[]\ÝÜžH	ˆÙ™YYBˆžNƒBˆÚ[™^Ý˜[œØXÝ[Û—Ù]™[

CBˆ^Ù\^Ù\[ÛŽƒBˆ\ÜÃBƒBˆžNƒBˆœ›ØYØ\ÝÝ

CBˆ^Ù\^Ù\[ÛŽƒBˆ\ÜÃBƒBˆ™]\›ˆœÛÛšYžJBˆÝ]\ÏHœÝXØÙ\ÜÈ‹BˆÚ]˜]Û—ØOX[]ØWÜ™]\›‹BˆÚ]˜]Û—ØX[]Ø—Ü™]\›‹BˆÚ\™\×Ø\›™Y\Ú\™\ËBˆ™[XZ[š[™×ÜÚ\™\Ï\ÛÛÈœ›ÝšY\œÈ—K™Ù]
›ÝšY\‹Œ
CBˆ
KŒBƒBƒBˆÈ8¥ 8¥ 8¥ ÕÐT“ÕQÒÓÓ
SSHHUUÓPUQPT’ÑUPRÑTŠH8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ B\œ›Ý]J‹Ø\KÝŒKÜÛÛËÜÝØ\‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÜÛÛÜÝØ\

NƒBˆˆˆƒBˆÝØ\ÚÙ[œÈ›ÝYÚH\]ZY]HÛÛ\Ú[™ÈÛÛœÝ[›ÙXÝ›Ü›][H

ˆHHÊKƒBˆ\]ZY]H›ÝšY\œÈX\›ˆŒÉH™YHÛˆXXÚÝØ\ƒBƒBˆ™\]Y\Ý›ÙNƒBˆÃBˆœÛÛÚYŽˆ]ZY‹‹ˆ‹BˆÚÙ[—Ú[ˆŽˆ•ˆ‹BˆÚÙ[—ÛÝ]Žˆ•Ð•È‹Bˆ˜[[Ý[Ú[ˆŽˆLŒBˆ›Z[—Ø[[Ý[ÛÝ]ŽˆŒMKËÈÛ\YÙH›ÝXÝ[ÛƒBˆ˜Y\—ÝˆŽˆ•‹‹‹ˆ‹Bˆ˜]]ÜÙXÜ™]Žˆ‹‹‹ˆ‹Bˆœ\ÜÜ˜\ÙHŽˆ‹‹‹ˆƒBˆCBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆÛÛÚYH
]K™Ù]
œÛÛÚYŠHÜˆˆŠKœÝš\

CBˆÚÙ[—Ú[ˆH
]K™Ù]
ÚÙ[—Ú[ˆŠHÜˆˆŠK\\Š
KœÝš\

CBˆÚÙ[—ÛÝ]H
]K™Ù]
ÚÙ[—ÛÝ]ŠHÜˆˆŠK\\Š
KœÝš\

CBˆ[[Ý[Ú[—Ü˜]ÈH]K™Ù]
˜[[Ý[Ú[ˆ‹
CBˆZ[—Ø[[Ý[ÛÝ]Ü˜]ÈH]K™Ù]
›Z[—Ø[[Ý[ÛÝ]‹
CBˆ˜Y\ˆH
]K™Ù]
˜Y\—ÝˆŠHÜˆˆŠKœÝš\

CBˆ]]ÜÙXÜ™]H
]K™Ù]
˜]]ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH
]K™Ù]
œ\ÜÜ˜\ÙHŠHÜˆˆŠKœÝš\

CBƒBˆÈ˜[Y]H[œ]ÃBˆžNƒBˆ[[Ý[Ú[ˆH›Ø]
[[Ý[Ú[—Ü˜]ÊCBˆZ[—Ø[[Ý[ÛÝ]H›Ø]
Z[—Ø[[Ý[ÛÝ]Ü˜]ÊCBˆ^Ù\
\Q\œ›Ü‹˜[YQ\œ›ÜŠNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[Y[[Ý[ÈŠKBƒBˆYˆ›ÝÛÛÚYÜˆ›ÝÚÙ[—Ú[ˆÜˆ›ÝÚÙ[—ÛÝ]Üˆ[[Ý[Ú[ˆHƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[Y[œ]ŠKBƒBˆYˆÚÙ[—Ú[ˆOHÚÙ[—ÛÝ]ƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOHØ[››ÝÝØ\Ø[YHÚÙ[ˆŠKBƒBˆYˆ›Ý˜Y\ŽƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™È˜Y\ˆŠKBƒBˆÈÚXÚÈYÙHXØÙ\ÜÈ
Ú][\ÝÜˆ•ÈYÙJCBˆYˆ›Ý\×ÜYÙWØXØÙ\ÜÊ˜Y\ŠNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•˜Y\ˆ\È›ÈYÙHXØÙ\ÜÈŠKÃBƒBˆYÙWÛ[ÙHHÙ]ÝØ[]ÜYÙWÛ[ÙJ˜Y\ŠCBƒBˆÈÚ][\ÝØ[]ÈÛ‰Ý™YY]]ÜÙXÜ™]BˆYˆYÙWÛ[ÙHOHÚ][\ÝŽƒBˆÈÚ][\ÝYH›È]]™YYYBˆ\ÜÃBˆ[YˆYÙWÛ[ÙHOH˜×ÜYÙHŽƒBˆÈ•ÈYÙHH™\šYžH]]ÜÙXÜ™]BˆYˆ›Ý]]ÜÙXÜ™]ƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH“Z\ÜÚ[™È]]ÜÙXÜ™]ŠKBƒBˆ˜Y\—ÜYÙHHÙ]ÜYÙWÙ›Ü—Ø]]
˜Y\ŠCBˆYˆ›Ý˜Y\—ÜYÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•˜Y\ˆ\È›ÝYÙYŠKBƒBˆÝÜ™YØ]]Ú\ÚH˜Y\—ÜYÙK™Ù]
œÙ[™Ø]]Ú\ÚŠCBˆYˆ›ÝÝÜ™YØ]]Ú\ÚƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•˜Y\ˆÙ[™›Ý[˜X›YŠKBƒBˆYˆ˜Y\—ÜYÙK™Ù]
š\×Ü\ÜÜ˜\ÙHŠNƒBˆYˆ›Ý\ÜÜ˜\ÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH”\ÜÜ˜\ÙH™\]Z\™YŠKBˆ]]ÜÝš[™ÈHˆžØ]]ÜÙXÜ™]NžÜ\ÜÜ˜\Ù_N˜]]ƒBˆ[ÙNƒBˆ]]ÜÝš[™ÈHˆžØ]]ÜÙXÜ™]N˜]]ƒBƒBˆYˆ\ÚX‹œÚLMŠ]]ÜÝš[™Ë™[˜ÛÙJ
JKš^YÙ\Ý

HOHÝÜ™YØ]]Ú\ÚƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH’[˜[Y]]ŠKÃBˆ[ÙNƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH•˜Y\ˆ\È›ÈYÙHXØÙ\ÜÈŠKÃBƒBˆÈØYÛÛBˆÛÛÈHØYÜÛÛÊ
CBˆÛÛH™^

›Üˆ[ˆÛÛÈYˆ™Ù]
šYŠHOHÛÛÚY
K›Û™JCBˆYˆ›ÝÛÛƒBˆ™]\›ˆœÛÛšYžJÝ]\ÏH™\œ›Üˆ‹Y\ÜØYÙOH”ÛÛ›Ý›Ý[™ŠKBƒBˆÚÙ[—ØHHÛÛÈÚÙ[—ØH—CBˆÚÙ[—ØˆHÛÛÈÚÙ[—Øˆ—CBˆ™\Ù\™\×ØHH›Ø]
ÛÛÈœ™\Ù\™\×ØH—JCBˆ™\Ù\™\×ØˆH›Ø]
ÛÛÈœ™\Ù\™\×Øˆ—JCBƒBˆÈ]\›Z[™HÚXÚÚÙ[ˆ\ÈÚXÚBˆYˆÚÙ[—Ú[ˆOHÚÙ[—ØH[™ÚÙ[—ÛÝ]OHÚÙ[—ØŽƒBˆ™\Ù\™WÚ[ˆH™\Ù\™\×ØCBˆ™\Ù\™WÛÝ]H™\Ù\™\×ØƒBˆ\×ØWÝ×ØˆHYCBˆ[YˆÚÙ[—Ú[ˆOHÚÙ[—Øˆ[™ÚÙ[—ÛÝ]OHÚÙ[—ØNƒBˆ™\Ù\™WÚ[ˆH™\Ù\™\×ØƒBˆ™\Ù\™WÛÝ]H™\Ù\™\×ØCBˆ\×ØWÝ×ØˆH˜[ÙCBˆ[ÙNƒBˆ™]\›ˆœÛÛšYžJBˆÝ]\ÏH™\œ›Üˆ‹BˆY\ÜØYÙOYˆ”ÛÛÙ\È›ÝÝ\ÜÝÚÙ[—Ú[ŸKÞÝÚÙ[—ÛÝ]HZ\ˆ‹BˆÛÛÝÚÙ[œÏYˆžÝÚÙ[—Ø_KÞÝÚÙ[—ØŸHƒBˆ
KBƒBˆ™YWØœÈHÛÛÙ™YWØœÊÛÛ
CBˆ[[Ý[ÛÝ]™YWØ[[Ý[šXÙWÚ[\XÝHÛÛ\]WÜÝØ\ÛÝ]
[[Ý[Ú[‹™\Ù\™WÚ[‹™\Ù\™WÛÝ]™YWØœÊCBƒBˆÈÛ\YÙH›ÝXÝ[ÛƒBˆYˆ[[Ý[ÛÝ]Z[—Ø[[Ý[ÛÝ]ƒBˆ™]\›ˆœÛÛšYžJBˆÝ]\ÏH™\œ›Üˆ‹BˆY\ÜØYÙOH”Û\YÙHÛÈYÚ‹Bˆ^XÝYÛZ[š[][O[Z[—Ø[[Ý[ÛÝ]BˆXÝX[ÛÝ]]X[[Ý[ÛÝ]BˆšXÙWÚ[\XÝYˆžÊ
HH[[Ý[ÛÝ]ÛZ[—Ø[[Ý[ÛÝ]
H
ˆL
N‹Œ™ŸIHˆYˆZ[—Ø[[Ý[ÛÝ]ˆ[ÙH“‹ÐHƒBˆ
KBƒBˆÈÚXÚÈ˜Y\ˆ\È[›ÝYÚ˜[[˜ÙCBˆ—ÛYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆØ×ÛYÙ\ˆHØYÚœÛÛŠÐ•×ÓQÑT—Ñ’SKßJCBˆÚÙ[—Ø˜[[˜Ù\ÈHØYÝÚÙ[—Ø˜[[˜Ù\Ê
CBƒBˆYˆÙ]Ø˜[[˜ÙJÞ[JNƒBˆYˆÞ[HOH•ˆŽƒBˆ™]\›ˆ›Ø]
—ÛYÙ\‹™Ù]
˜Y\‹Œ
JCBˆ[YˆÞ[HOH•Ð•ÈŽƒBˆ™]\›ˆ›Ø]
Ø×ÛYÙ\‹™Ù]
˜Y\‹Œ
JCBˆ[ÙNƒBˆ™]\›ˆ›Ø]
ÚÙ[—Ø˜[[˜Ù\Ë™Ù]
Þ[KßJK™Ù]
˜Y\‹Œ
JCBƒBˆYˆÙ]Ø˜[[˜ÙJÚÙ[—Ú[ŠH[[Ý[Ú[ŽƒBˆ™]\›ˆœÛÛšYžJBˆÝ]\ÏH™\œ›Üˆ‹BˆY\ÜØYÙOYˆ’[œÝY™šXÚY[ÝÚÙ[—Ú[ŸH˜[[˜ÙH‹Bˆ[Ý\—Ø˜[[˜ÙOYÙ]Ø˜[[˜ÙJÚÙ[—Ú[ŠKBˆ™\]Z\™YX[[Ý[Ú[ƒBˆ
KBƒBˆÈ^XÝ]HÝØ\HYXÝ[œ]ÚÙ[‹Ü™Y]Ý]]ÚÙ[ƒBˆYˆYXÝ
Þ[K[]
NƒBˆYˆÞ[HOH•ˆŽƒBˆ—ÛYÙ\–Ý˜Y\—HH›Ý[™
›Ø]
—ÛYÙ\‹™Ù]
˜Y\‹Œ
JHH[]ŠCBˆ[YˆÞ[HOH•Ð•ÈŽƒBˆØ×ÛYÙ\–Ý˜Y\—HH›Ý[™
›Ø]
Ø×ÛYÙ\‹™Ù]
˜Y\‹Œ
JHH[]ŠCBˆ[ÙNƒBˆÚÙ[—Ø˜[[˜Ù\ËœÙ]Y˜][
Þ[KßJCBˆÚÙ[—Ø˜[[˜Ù\ÖÜÞ[WVÝ˜Y\—HH›Ý[™
›Ø]
ÚÙ[—Ø˜[[˜Ù\ÖÜÞ[WK™Ù]
˜Y\‹Œ
JHH[]ŠCBƒBˆYˆÜ™Y]
Þ[K[]
NƒBˆYˆÞ[HOH•ˆŽƒBˆ—ÛYÙ\–Ý˜Y\—HH›Ý[™
›Ø]
—ÛYÙ\‹™Ù]
˜Y\‹Œ
JH
È[]ŠCBˆ[YˆÞ[HOH•Ð•ÈŽƒBˆØ×ÛYÙ\–Ý˜Y\—HH›Ý[™
›Ø]
Ø×ÛYÙ\‹™Ù]
˜Y\‹Œ
JH
È[]ŠCBˆ[ÙNƒBˆÚÙ[—Ø˜[[˜Ù\ËœÙ]Y˜][
Þ[KßJCBˆÚÙ[—Ø˜[[˜Ù\ÖÜÞ[WVÝ˜Y\—HH›Ý[™
›Ø]
ÚÙ[—Ø˜[[˜Ù\ÖÜÞ[WK™Ù]
˜Y\‹Œ
JH
È[]ŠCBƒBˆYXÝ
ÚÙ[—Ú[‹[[Ý[Ú[ŠCBˆÜ™Y]
ÚÙ[—ÛÝ][[Ý[ÛÝ]
CBƒBˆØ]™WÚœÛÛŠQÑT—Ñ’SK—ÛYÙ\ŠCBˆØ]™WÚœÛÛŠÐ•×ÓQÑT—Ñ’SKØ×ÛYÙ\ŠCBˆØ]™WÝÚÙ[—Ø˜[[˜Ù\ÊÚÙ[—Ø˜[[˜Ù\ÊCBƒBˆÈ\]HÛÛ™\Ù\™\È
H™YHÝ^\È[ˆHÛÛ[˜Ü™X\Ú[™È˜[YH›ÜˆÊCBˆYˆ\×ØWÝ×ØŽƒBˆÛÛÈœ™\Ù\™\×ØH—HH›Ý[™
™\Ù\™\×ØH
È[[Ý[Ú[‹ŠCBˆÛÛÈœ™\Ù\™\×Øˆ—HH›Ý[™
™\Ù\™\×ØˆH[[Ý[ÛÝ]ŠCBˆ[ÙNƒBˆÛÛÈœ™\Ù\™\×Øˆ—HH›Ý[™
™\Ù\™\×Øˆ
È[[Ý[Ú[‹ŠCBˆÛÛÈœ™\Ù\™\×ØH—HH›Ý[™
™\Ù\™\×ØHH[[Ý[ÛÝ]ŠCBƒBˆØ]™WÜÛÛÊÛÛÊCBƒBˆÈØ[Ý[]HšXÙH[\XÝBˆšXÙWØ™Y›Ü™HH™\Ù\™WÛÝ]È™\Ù\™WÚ[ˆYˆ™\Ù\™WÚ[ˆˆ[ÙHBˆšXÙWØY\ˆH›Ø]
ÛÛÈœ™\Ù\™\×Øˆ—HYˆ\×ØWÝ×Øˆ[ÙHÛÛÈœ™\Ù\™\×ØH—JHÈ›Ø]
ÛÛÈœ™\Ù\™\×ØH—HYˆ\×ØWÝ×Øˆ[ÙHÛÛÈœ™\Ù\™\×Øˆ—JCBˆšXÙWÚ[\XÝHXœÊšXÙWØY\ˆHšXÙWØ™Y›Ü™JHÈšXÙWØ™Y›Ü™H
ˆLYˆšXÙWØ™Y›Ü™Hˆ[ÙHBƒBˆÈ™XÛÜ™˜[œØXÝ[ÛƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÚYHˆ”ÓÓTÕÐT^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆHÃBˆ\HŽˆœÛÛÜÝØ\‹BˆšÚ[™ŽˆœÛÛÜÝØ\‹BˆœÛÛÚYŽˆÛÛÚYBˆÚÙ[—Ú[ˆŽˆÚÙ[—Ú[‹BˆÚÙ[—ÛÝ]ŽˆÚÙ[—ÛÝ]Bˆ˜[[Ý[Ú[ˆŽˆ[[Ý[Ú[‹Bˆ˜[[Ý[ÛÝ]Žˆ[[Ý[ÛÝ]Bˆ˜[[Ý[Žˆ[[Ý[Ú[‹ÈÙ[™\šXÈ[[Ý[›Üˆ[™^[™ÃBˆœÞ[X›ÛŽˆÚÙ[—Ú[‹BˆœÞ[X›ÛÚ[ˆŽˆÚÙ[—Ú[‹BˆœÞ[X›ÛÛÝ]ŽˆÚÙ[—ÛÝ]Bˆ™™YHŽˆ™YWØ[[Ý[Bˆ™™YWØœÈŽˆ™YWØœËBˆœšXÙWÚ[\XÝŽˆ›Ý[™
šXÙWÚ[\XÝ
KBˆ˜Y\ˆŽˆ˜Y\‹BˆÈš^ˆÙ]œ›ÛKÝÈ›Üˆ›Ü\ˆ[™^[™È	ˆØ[]\ÝÜžHX]Ú[™ÃBˆ™œ›ÛHŽˆ˜Y\‹BˆÈŽˆ˜Y\‹Bˆ—ØY™\ÜÈŽˆ˜Y\‹Bˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ›Y]Y]HŽˆÈ™™X]\™HŽˆœÛÛÈ‹˜š[[™×Ý[š]ŽˆˆŸKBˆ™]™[Ý\HŽˆ”ÕÐT‹BˆœÝX\HŽˆœÝØ\‹BˆœÛÛÙ]™[ŽˆÃBˆš[—ÝÚÙ[ˆŽˆÚÙ[—Ú[‹Bˆš[—Ø[[Ý[Žˆ[[Ý[Ú[‹Bˆ›Ý]ÝÚÙ[ˆŽˆÚÙ[—ÛÝ]Bˆ›Ý]Ø[[Ý[Žˆ[[Ý[ÛÝ]Bˆ™™YHŽˆ™YWØ[[Ý[BˆœšXÙWÚ[\XÝŽˆ›Ý[™
šXÙWÚ[\XÝ
KBˆœ™\Ù\™\×ØY\ˆŽˆÃBˆÚÙ[HŽˆÛÛÈœ™\Ù\™\×ØH—KBˆÚÙ[ˆŽˆÛÛÈœ™\Ù\™\×Øˆ—KBˆKBˆKBˆ˜[[Ý[ÈŽˆÃBˆÈœÞ[X›ÛŽˆÚÙ[—Ú[‹˜[[Ý[Žˆ[[Ý[Ú[ŸKBˆÈœÞ[X›ÛŽˆÚÙ[—ÛÝ]˜[[Ý[Žˆ[[Ý[ÛÝ]KBˆKBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆ\]WÛ\ÝØ›ØÚÊ\×Ø›ØÚÏQ˜[ÙJCBˆ\œÚ\ÝÛ›Ü›X[^™YÝ

CBˆÈš^ˆ[™^ÝØ\ÛÈ]\X\œÈ[œÝ[H[ˆØ[]\ÝÜžH	ˆÙ™YYBˆžNƒBˆÚ[™^Ý˜[œØXÝ[Û—Ù]™[

CBˆ^Ù\^Ù\[ÛŽƒBˆ\ÜÃBƒBˆžNƒBˆœ›ØYØ\ÝÝ

CBˆ^Ù\^Ù\[ÛŽƒBˆ\ÜÃBƒBˆ™]\›ˆœÛÛšYžJBˆÝ]\ÏHœÝXØÙ\ÜÈ‹Bˆ[[Ý[Ú[X[[Ý[Ú[‹Bˆ[[Ý[ÛÝ]X[[Ý[ÛÝ]Bˆ™YOY™YWØ[[Ý[BˆšXÙWÚ[\XÝYˆžÜšXÙWÚ[\XÝ‹Œ™ŸIH‹Bˆ™]×Ø˜[[˜ÙWÚ[YÙ]Ø˜[[˜ÙJÚÙ[—Ú[ŠKBˆ™]×Ø˜[[˜ÙWÛÝ]YÙ]Ø˜[[˜ÙJÚÙ[—ÛÝ]
KBˆÚY]ÚYBˆ
KŒBƒBƒBˆÈ8¥ 8¥ 8¥ \ÜÝYHÍÌŽˆÜ›ÜÜËPÚZ[ˆYS\]ZY]H
ˆ
ÈTÑÕTÑÊH8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BƒBˆÈÝ\ÜY^\›˜[ÚÙ[œÈ\ˆÚZ[ˆ›ÜˆÛÛY[\]ZY]CB—ÔÓÓÑVT“SÕÒÑS”ÎˆXÝÜÝ‹\ÝÙXÝWHHÃBˆ˜œØÈŽˆÃBˆÈÚÙ[ˆŽˆ•TÑ‹ÚÙ[—ØÛÛ˜XÝŽˆTÑÐ“—ÐÓÓ•PÕ™XÚ[X[ÈŽˆNBˆÚÙ[—ÜÝ[™\™Žˆ‘TŒ‹›™]ÛÜš×ÛX™[Žˆ“ˆÛX\ÚZ[ˆŸKBˆÈÚÙ[ˆŽˆ•TÑÈ‹ÚÙ[—ØÛÛ˜XÝŽˆŒPÍÍ˜MLXØÎMLNŒ‘ŽŽÑ‘LPYMÐŒÌÙN‹™XÚ[X[ÈŽˆNBˆÚÙ[—ÜÝ[™\™Žˆ‘TŒ‹›™]ÛÜš×ÛX™[Žˆ“ˆÛX\ÚZ[ˆŸKBˆKBˆ˜\˜š][HŽˆÃBˆÈÚÙ[ˆŽˆ•TÑ‹ÚÙ[—ØÛÛ˜XÝŽˆŒ™˜ÍÐÑPÍQÐÎPÎYX‘MÎLPÌŽQØ˜ŽH‹™XÚ[X[ÈŽˆ‹BˆÚÙ[—ÜÝ[™\™Žˆ‘TÌŒ‹›™]ÛÜš×ÛX™[Žˆ\˜š][HŸKBˆÈÚÙ[ˆŽˆ•TÑÈ‹ÚÙ[—ØÛÛ˜XÝŽˆŒYŽYMÍØÎÐÌŒŒÎLÌÐÍQQŒÐMÌŒŽMNÌH‹™XÚ[X[ÈŽˆ‹BˆÚÙ[—ÜÝ[™\™Žˆ‘TÌŒ‹›™]ÛÜš×ÛX™[Žˆ\˜š][HŸKBˆKBˆ˜˜\ÙHŽˆÃBˆÈÚÙ[ˆŽˆ•TÑÈ‹ÚÙ[—ØÛÛ˜XÝŽˆŒÌÍNYÑ™Q‘LÍÐÌÌ‘ÌXM™LŽLLÈ‹™XÚ[X[ÈŽˆ‹BˆÚÙ[—ÜÝ[™\™Žˆ‘TÌŒ‹›™]ÛÜš×ÛX™[Žˆ˜\ÙHŸKBˆKBŸCBƒB—ÔÓÓÐÒRS—Ô”ÎˆXÝÜÝ‹Ý—HHÃBˆ˜œØÈŽˆ”Ð×Ô”×ÕT“Bˆ˜\˜š][HŽˆÜË™Ù][ŠT—Ô”×ÕT“‹šÎ‹ËØ\˜ŒK˜\˜š][Kš[ËÜœÈŠKBˆ˜˜\ÙHŽˆÜË™Ù][ŠTÑWÔ”×ÕT“‹šÎ‹ËÛXZ[›™]˜˜\ÙK›Ü™ÈŠKBŸCBƒBƒB™YˆÙ™]ÚÙ\˜ÌŒØ˜[[˜ÙWÚ[\›˜[
ÚZ[ŽˆÝ‹]›WØY™\ÜÎˆÝ‹ÚÙ[—ØÛÛ˜XÝˆÝ‹XÚ[X[Îˆ[
HOˆ›Ø]›Û™NƒBˆˆˆØ[]ØØ[˜[[˜ÙSÙˆÛˆHÚÙ[ˆÛÛ˜XÝˆ™]\›œÈ›Ø]˜[[˜ÙHÜˆ›Û™HÛˆ\œ›Ü‹ˆˆˆƒBˆœ×Ý\›HÔÓÓÐÒRS—Ô”Ë™Ù]
ÚZ[‹ˆŠKœÝš\

CBˆYˆ›Ýœ×Ý\›ƒBˆ™]\›ˆ›Û™CBˆžNƒBˆ]WÚ^HŒÌLŒÌHˆ
È]›WØY™\ÜËœ™\XÙJŒ‹ˆŠK›ÝÙ\Š
Kž™š[

CBˆ™\Ý[H™\]Y\ÝËœÜÝ
Bˆœ×Ý\›BˆœÛÛ^ÈšœÛÛœœÈŽˆŒ‹Œ‹›Y]ÙŽˆ™]ØØ[‹Bˆœ\˜[\ÈŽˆÞÈÈŽˆÚÙ[—ØÛÛ˜XÝ™]HŽˆ]WÚ^K›]\Ý—KšYŽˆ_KBˆ[Y[Ý]LLBˆ
KšœÛÛŠ
CBˆ˜]×Ú^H™\Ý[™Ù]
œ™\Ý[‹ŒŠHÜˆŒƒBˆ˜]ÈH[
˜]×Ú^MŠCBˆ]š\ÛÜˆHL
ŠˆXÚ[X[ÃBˆ™]\›ˆ˜]ÈÈ]š\ÛÜƒBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆÙÙÙ\‹Ø\›š[™Ê–ÜÛÛÙ\˜ÌŒØ˜[[˜ÙWHÚZ[I\È\œ›ÜI\È‹ÚZ[‹^ÊCBˆ™]\›ˆ›Û™CBƒBƒB\œ›Ý]J‹Ø\KÝŒKÜÛÛËØ]˜Z[X›H‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝŒWÜÛÛ×Ø]˜Z[X›J
NƒBˆˆˆƒBˆ™]\›œÈÛÛÈ[YÚX›H›ÜˆÜ›ÜÜËXÚZ[ˆY[\]ZY]H
ˆZ\™YÚ]TÑÜˆTÑÊKƒBˆ[˜ÛY\ÈÝ\ÜY^\›˜[ÚZ[œÈ\ˆÛÛÚÙ[—Ø‹ƒBˆˆˆƒBˆÛÛÈHØYÜÛÛÊ
CBˆ™\Ý[H×CBˆ›ÜˆÛÛ[ˆÛÛÎƒBˆÚÙ[—ØHHÛÛ™Ù]
ÚÙ[—ØH‹ˆŠCBˆÚÙ[—ØˆHÛÛ™Ù]
ÚÙ[—Øˆ‹ˆŠCBˆÈÛ›HˆZ\™YÚ]HÝX›XÛÚ[ƒBˆYˆÚÙ[—ØHOH•ˆˆÜˆÚÙ[—Øˆ›Ý[ˆ
•TÑ‹•TÑÈŠNƒBˆÛÛ[YCBƒBˆ™\Ù\™\×ØHH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×ØH‹
JCBˆ™\Ù\™\×ØˆH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×Øˆ‹
JCBˆÝ[ÜÚ\™\ÈH›Ø]
ÛÛ™Ù]
Ý[ÜÚ\™\È‹
JCBƒBˆÈZ[Ý\ÜYÚZ[ˆ\Ý›ÜˆH^\›˜[ÚÙ[ˆ
ÚÙ[—ØŠCBˆ^\›˜[ØÚZ[œÈH×CBˆ›ÜˆÚZ[—ÚYÚÙ[œÈ[ˆÔÓÓÑVT“SÕÒÑS”Ëš][\Ê
NƒBˆ›Üˆ[ˆÚÙ[œÎƒBˆYˆÈÚÙ[ˆ—HOHÚÙ[—ØŽƒBˆ^\›˜[ØÚZ[œË˜\[™
ÃBˆ˜ÚZ[ˆŽˆÚZ[—ÚYBˆ›X™[ŽˆÈ›™]ÛÜš×ÛX™[—KBˆÚÙ[—ØÛÛ˜XÝŽˆÈÚÙ[—ØÛÛ˜XÝ—KBˆ™XÚ[X[ÈŽˆÈ™XÚ[X[È—KBˆÚÙ[—ÜÝ[™\™ŽˆÈÚÙ[—ÜÝ[™\™—KBˆJCBƒBˆYˆ›Ý^\›˜[ØÚZ[œÎƒBˆÛÛ[YCBƒBˆ™\Ý[˜\[™
ÃBˆœÛÛÚYŽˆÛÛ™Ù]
šYŠKBˆ›˜[YHŽˆÛÛ™Ù]
›˜[YH‹ˆžÝÚÙ[—Ø_KÞÝÚÙ[—ØŸHŠKBˆÚÙ[—ØHŽˆÚÙ[—ØKBˆÚÙ[—ØˆŽˆÚÙ[—Ø‹Bˆœ™\Ù\™\×ØHŽˆ™\Ù\™\×ØKBˆœ™\Ù\™\×ØˆŽˆ™\Ù\™\×Ø‹BˆÝ[ÜÚ\™\ÈŽˆÝ[ÜÚ\™\ËBˆœÛÛÜ˜][ÈŽˆ›Ý[™
™\Ù\™\×ØˆÈ™\Ù\™\×ØKŠHYˆ™\Ù\™\×ØHˆ[ÙH›Û™KBˆ™™YWØœÈŽˆÛÛÙ™YWØœÊÛÛ
KBˆ›ÜÞ[X›ÛŽˆÛÛ™Ù]
›ÜÞ[X›Û‹ˆ“^ÝÚÙ[—Ø_K^ÝÚÙ[—ØŸHŠKBˆ™^\›˜[ØÚZ[œÈŽˆ^\›˜[ØÚZ[œËBˆJCBƒBˆ™]\›ˆœÛÛšYžJÚÏUYKÛÛÏ\™\Ý[
KŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÜÛÛËÜ][ÝKXY[\]ZY]H‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝŒWÜÛÛ×Ü][ÝWØYÛ\]ZY]J
NƒBˆˆˆƒBˆ™]\›œÈH][ÝH›ÜˆY[™È\]ZY]HÈHÜ›ÜÜËXÚZ[ˆÛÛƒBƒBˆ]Y\žH\˜[\ÎƒBˆÛÛÚYˆÛÛURQBˆ[[Ý[ØNˆˆ[[Ý[
Ü[Û˜[ÈÝ\HZ]\ˆ[[Ý[ØHÜˆ[[Ý[ØŠCBˆ[[Ý[ØŽˆ^\›˜[ÚÙ[ˆ[[Ý[
Ü[Û˜[
CBˆÚZ[Žˆ^\›˜[ÚZ[ˆ
œØß\˜š][_˜\ÙJCBƒBˆ™]\›œÎˆ™\]Z\™Y[[Ý[ËÜÚ\™\×Ù\Ý[X]KÛÛÜ˜][Ë™YWØœËØ\×ÝØ\›š[™ÃBˆˆˆƒBˆÛÛÚYH™\]Y\Ý˜\™ÜË™Ù]
œÛÛÚY‹ˆŠKœÝš\

CBˆÚZ[ˆH™\]Y\Ý˜\™ÜË™Ù]
˜ÚZ[ˆ‹ˆŠKœÝš\

K›ÝÙ\Š
CBˆ[[Ý[ØWÜÝˆH™\]Y\Ý˜\™ÜË™Ù]
˜[[Ý[ØH‹ˆŠKœÝš\

CBˆ[[Ý[Ø—ÜÝˆH™\]Y\Ý˜\™ÜË™Ù]
˜[[Ý[Øˆ‹ˆŠKœÝš\

CBƒBˆYˆ›ÝÛÛÚYƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH›Z\ÜÚ[™×ÜÛÛÚYŠKBƒBˆÛÛÈHØYÜÛÛÊ
CBˆÛÛH™^

›Üˆ[ˆÛÛÈYˆ™Ù]
šYŠHOHÛÛÚY
K›Û™JCBˆYˆ›ÝÛÛƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHœÛÛÛ›ÝÙ›Ý[™ŠKBƒBˆÚÙ[—ØHHÛÛ™Ù]
ÚÙ[—ØH‹ˆŠCBˆÚÙ[—ØˆHÛÛ™Ù]
ÚÙ[—Øˆ‹ˆŠCBˆ™\Ù\™\×ØHH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×ØH‹
JCBˆ™\Ù\™\×ØˆH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×Øˆ‹
JCBˆÝ[ÜÚ\™\ÈH›Ø]
ÛÛ™Ù]
Ý[ÜÚ\™\È‹
JCBƒBˆÈ]\›Z[™HÚZ[ˆÛÛ™šYÈ›ÜˆÚÙ[—ØƒBˆÚZ[—Ú[™›ÈH›Û™CBˆYˆÚZ[ŽƒBˆ›Üˆ[ˆÔÓÓÑVT“SÕÒÑS”Ë™Ù]
ÚZ[‹×JNƒBˆYˆÈÚÙ[ˆ—HOHÚÙ[—ØŽƒBˆÚZ[—Ú[™›ÈHXÝ
ÚZ[XÚZ[ŠCBˆœ™XZÃBƒBˆÈØ[Ý[]H™\]Z\™YZ\™Y[[Ý[˜\ÙYÛˆÛÛ˜][ÃBˆYˆ™\Ù\™\×ØHˆ[™™\Ù\™\×ØˆˆƒBˆ˜][ÈH™\Ù\™\×ØˆÈ™\Ù\™\×ØHÈTÑ\ˆƒBˆYˆ[[Ý[ØWÜÝŽƒBˆžNƒBˆ[[Ý[ØHH›Ø]
[[Ý[ØWÜÝŠCBˆ^Ù\˜[YQ\œ›ÜŽƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[˜[YØ[[Ý[ØHŠKBˆ[[Ý[ØˆH›Ý[™
[[Ý[ØH
ˆ˜][ËŠCBˆ[Yˆ[[Ý[Ø—ÜÝŽƒBˆžNƒBˆ[[Ý[ØˆH›Ø]
[[Ý[Ø—ÜÝŠCBˆ^Ù\˜[YQ\œ›ÜŽƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[˜[YØ[[Ý[ØˆŠKBˆ[[Ý[ØHH›Ý[™
[[Ý[ØˆÈ˜][ËŠCBˆ[ÙNƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHœ›ÝšYWØ[[Ý[ØWÛÜ—ØˆŠKBƒBˆÈÚ\™\È\Ý[X]Nˆ›ÜÜ[Û˜[ÈÛÛšX][ÛƒBˆÜÚ\™\×Ù\Ý[X]HH›Ý[™

[[Ý[ØHÈ™\Ù\™\×ØJH
ˆÝ[ÜÚ\™\ËŠHYˆÝ[ÜÚ\™\Èˆ[ÙHŒBˆÚ\™WÜÝH›Ý[™

[[Ý[ØHÈ
™\Ù\™\×ØH
È[[Ý[ØJJH
ˆL
HYˆ
™\Ù\™\×ØH
È[[Ý[ØJHˆ[ÙHŒBˆ[ÙNƒBˆÈ[\HÛÛˆÙ[ÛY]šXÈYX[ˆ[š]X[Ú\™\ÃBˆYˆ[[Ý[ØWÜÝˆ[™[[Ý[Ø—ÜÝŽƒBˆžNƒBˆ[[Ý[ØHH›Ø]
[[Ý[ØWÜÝŠCBˆ[[Ý[ØˆH›Ø]
[[Ý[Ø—ÜÝŠCBˆ^Ù\˜[YQ\œ›ÜŽƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[˜[YØ[[Ý[ÈŠKBˆ[ÙNƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHœÛÛÙ[\WÜ›ÝšYWØ›ÝŠKBˆ[\ÜX]BˆÜÚ\™\×Ù\Ý[X]HH›Ý[™
X]œÜ\
[[Ý[ØH
ˆ[[Ý[ØŠKŠCBˆ˜][ÈH[[Ý[ØˆÈ[[Ý[ØHYˆ[[Ý[ØHˆ[ÙHBˆÚ\™WÜÝHLŒBƒBˆ™]\›ˆœÛÛšYžJBˆÚÏUYKBˆÛÛÚY\ÛÛÚYBˆÚÙ[—ØO]ÚÙ[—ØKBˆÚÙ[—Ø]ÚÙ[—Ø‹Bˆ[[Ý[ØO\›Ý[™
[[Ý[ØKŠKBˆ[[Ý[Ø\›Ý[™
[[Ý[Ø‹ŠKBˆÛÛÜ˜][Ï\›Ý[™
˜][ËŠKBˆÜÚ\™\×Ù\Ý[X]O[ÜÚ\™\×Ù\Ý[X]KBˆÚ\™WÜÝ\Ú\™WÜÝBˆ™YWØœÏ\ÛÛÙ™YWØœÊÛÛ
KBˆÚZ[—Ú[™›ÏXÚZ[—Ú[™›ËBˆØ\×ÝØ\›š[™ÏH‘^\›˜[ÚZ[ˆØ\È™\]Z\™Y[ˆ˜]]™HÚÙ[ˆ
“‹ÑU
HÈÛÛ™š\›HHTÑÕTÑÈ˜[œÙ™\‹ˆ‹BˆÛ\YÙWÝÛ\˜[˜ÙWÜÝL‹ŒBˆ
KŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÜÛÛËØY[\]ZY]H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÜÛÛ×ØYÛ\]ZY]WØÜ›ÜÜØÚZ[Š
NƒBˆˆˆƒBˆÜ›ÜÜËXÚZ[ˆY[\]ZY]Nˆ[š]X]\ÈH[™[™È\]ZY]H[[ƒBƒBˆ\Ù\ˆ]\ÝÙ[™TÑÕTÑÈÈ˜][Y™\ÜÈÛˆ^\›˜[ÚZ[‹ƒBˆØ]Ú\‹ÙØ]]Ø^HÛÛ™š\›\È^\›˜[\ÜÚ]šXHØÛÛ™š\›H[™Ú[ƒBˆÛ›H[ŽˆˆYXÝYÚ\™\ÈZ[YƒBƒBˆ™\]Y\Ý›ÙNƒBˆÃBˆœÛÛÚYŽˆ]ZY‹‹ˆ‹Bˆ˜[[Ý[ØHŽˆLŒËÈˆ[[Ý[Bˆ˜[[Ý[ØˆŽˆKŒËÈTÑÜˆTÑÈ[[Ý[Bˆ˜ÚZ[ˆŽˆ˜œØÈ‹ËÈ^\›˜[ÚZ[ˆ›ÜˆÚÙ[—ØƒBˆÚÙ[—ØÛÛ˜XÝŽˆŒ‹‹ˆ‹ËÈTÌŒÛÛ˜XÝ›ÜˆÚÙ[—ØƒBˆ™XÚ[X[ÈŽˆNBˆœ›ÝšY\—ÝˆŽˆ•‹‹‹ˆ‹ËÈ›Û›ÜÈØ[]Bˆ™]›WØY™\ÜÈŽˆŒ‹‹ˆ‹ËÈ\Ù\‰ÜÈU“HØ[]Û[™ÈTÑÕTÑÃBˆ˜]]ÜÙXÜ™]Žˆ‹‹‹ˆƒBˆCBƒBˆ™]\›œÎƒBˆÃBˆ›ÚÈŽˆYKBˆš[[ÚYŽˆ‹‹‹ˆ‹BˆœÛÛÚYŽˆ‹‹‹ˆ‹BˆÚÙ[—ØHŽˆ•ˆ‹BˆÚÙ[—ØˆŽˆ•TÑ‹Bˆ˜[[Ý[ØHŽˆLŒBˆ˜[[Ý[ØˆŽˆKŒBˆ™^\›˜[ØÚZ[ˆŽˆ˜œØÈ‹Bˆ˜][ØY™\ÜÈŽˆŒ‹‹ˆ‹ËÈÚ\™H\Ù\ˆÙ[™ÈÚÙ[—ØƒBˆÚÙ[—ØÛÛ˜XÝŽˆŒ‹‹ˆ‹BˆœÝ]\ÈŽˆœ[™[™×Ù^\›˜[Ù\ÜÚ]‹Bˆ™^\™\×Ø]Žˆ[Y\Ý[\Bˆ›Y\ÜØYÙHŽˆ”Ù[™[[Ý[ØˆÈ˜][ØY™\ÜÈÛˆ^\›˜[ØÚZ[ˆÈÛÛ\]KˆƒBˆCBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBƒBˆÈŒHÚYÛ™Y[[]8 %^˜XÝšY[Èœ›ÛH^[ØYYˆ™\Ù[Bˆ[[Ü˜]ÈH]K™Ù]
š[[ŠCBˆŒWÜÚYÛ˜]\™HH
]K™Ù]
œÚYÛ˜]\™HŠHÜˆˆŠKœÝš\

CBˆŒWÜX›X×ÚÙ^HH
]K™Ù]
œX›X×ÚÙ^HŠHÜˆˆŠKœÝš\

CBˆŒWÜ^[ØYH]K™Ù]
œ^[ØYŠHÜˆßCBˆ\ÙWÝŒWÚ[[H›ÛÛ
[[Ü˜]È[™ŒWÜÚYÛ˜]\™H[™ŒWÜX›X×ÚÙ^JCBƒBˆYˆ\ÙWÝŒWÚ[[ƒBˆÛÛÚYH
ŒWÜ^[ØY™Ù]
œÛÛÚYŠHÜˆˆŠKœÝš\

CBˆÚZ[ˆH
ŒWÜ^[ØY™Ù]
˜ÚZ[ˆŠHÜˆˆŠK›ÝÙ\Š
KœÝš\

CBˆÚÙ[—ØÛÛ˜XÝH
ŒWÜ^[ØY™Ù]
ÚÙ[—ØÛÛ˜XÝŠHÜˆˆŠKœÝš\

CBˆ]›WØY™\ÜÈH
ŒWÜ^[ØY™Ù]
™]›WØY™\ÜÈŠHÜˆˆŠKœÝš\

CBˆXÚ[X[×Ü˜]ÈHŒWÜ^[ØY™Ù]
™XÚ[X[È‹N
CBˆ›ÝšY\ˆH
ŒWÜ^[ØY™Ù]
œ›ÝšY\—ÝˆŠHÜˆˆŠKœÝš\

CBˆžNƒBˆ[]ØHH›Ø]
ŒWÜ^[ØY™Ù]
˜[[Ý[ØH‹
JCBˆ[]ØˆH›Ø]
ŒWÜ^[ØY™Ù]
˜[[Ý[Øˆ‹
JCBˆXÚ[X[ÈH[
XÚ[X[×Ü˜]ÊCBˆ^Ù\
\Q\œ›Ü‹˜[YQ\œ›ÜŠNƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[˜[YØ[[Ý[ÈŠKBˆ[ÙNƒBˆÛÛÚYH
]K™Ù]
œÛÛÚYŠHÜˆˆŠKœÝš\

CBˆÚZ[ˆH
]K™Ù]
˜ÚZ[ˆŠHÜˆˆŠK›ÝÙ\Š
KœÝš\

CBˆÚÙ[—ØÛÛ˜XÝH
]K™Ù]
ÚÙ[—ØÛÛ˜XÝŠHÜˆˆŠKœÝš\

CBˆ]›WØY™\ÜÈH
]K™Ù]
™]›WØY™\ÜÈŠHÜˆˆŠKœÝš\

CBˆXÚ[X[×Ü˜]ÈH]K™Ù]
™XÚ[X[È‹N
CBˆ›ÝšY\ˆH
]K™Ù]
œ›ÝšY\—ÝˆŠHÜˆ]K™Ù]
™œ›ÛHŠHÜˆˆŠKœÝš\

CBˆžNƒBˆ[]ØHH›Ø]
]K™Ù]
˜[[Ý[ØH‹
JCBˆ[]ØˆH›Ø]
]K™Ù]
˜[[Ý[Øˆ‹
JCBˆXÚ[X[ÈH[
XÚ[X[×Ü˜]ÊCBˆ^Ù\
\Q\œ›Ü‹˜[YQ\œ›ÜŠNƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[˜[YØ[[Ý[ÈŠKBƒBˆYˆ›ÝÛÛÚYÜˆ[]ØHHÜˆ[]ØˆHƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH›Z\ÜÚ[™×ÙšY[È‹BˆY\ÜØYÙOHœÛÛÚY[[Ý[ØK[[Ý[Øˆ\™H™\]Z\™YŠKBˆYˆ›ÝÚZ[ˆÜˆÚZ[ˆ›Ý[ˆÔÓÓÑVT“SÕÒÑS”ÎƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[˜[YØÚZ[ˆ‹BˆY\ÜØYÙOYˆ”Ý\ÜYÚZ[œÎˆÛ\Ý
ÔÓÓÑVT“SÕÒÑS”ËšÙ^\Ê
J_HŠKBˆYˆ›ÝÚÙ[—ØÛÛ˜XÝƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH›Z\ÜÚ[™×ÝÚÙ[—ØÛÛ˜XÝŠKBˆYˆ›Ý]›WØY™\ÜÎƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH›Z\ÜÚ[™×Ù]›WØY™\ÜÈŠKBˆYˆ›Ý›ÝšY\ŽƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH›Z\ÜÚ[™×Ü›ÝšY\ˆŠKBƒBˆÈ˜[Y]HÚÙ[—ØÛÛ˜XÝ\È[ˆÛ›ÝÛˆ\Ý›Üˆ\ÈÚZ[ƒBˆÛ›ÝÛ—ØÛÛ˜XÝÈHÝÈÚÙ[—ØÛÛ˜XÝ—K›ÝÙ\Š
H›Üˆ[ˆÔÓÓÑVT“SÕÒÑS”Ë™Ù]
ÚZ[‹×J_CBˆYˆÚÙ[—ØÛÛ˜XÝ›ÝÙ\Š
H›Ý[ˆÛ›ÝÛ—ØÛÛ˜XÝÎƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH[šÛ›ÝÛ—ÝÚÙ[—ØÛÛ˜XÝ‹BˆY\ÜØYÙOH•ÚÙ[ˆÛÛ˜XÝ›Ý[ˆÝ\ÜY\Ý›Üˆ\ÈÚZ[ˆŠKBƒBˆÈ]\›Z[™HÚÙ[ˆY]Y]H›Üˆ\ÈÛÛ˜XÝBˆÚÙ[—ÛY]HH™^
Bˆ
›Üˆ[ˆÔÓÓÑVT“SÕÒÑS”Ë™Ù]
ÚZ[‹×JHYˆÈÚÙ[—ØÛÛ˜XÝ—K›ÝÙ\Š
HOHÚÙ[—ØÛÛ˜XÝ›ÝÙ\Š
JKBˆ›Û™CBˆ
CBˆYˆ›ÝÚÙ[—ÛY]NƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHÚÙ[—ÛY]WÛ›ÝÙ›Ý[™ŠKBƒBˆ^ÝÚÙ[ˆHÚÙ[—ÛY]VÈÚÙ[ˆ—CBˆÚÙ[—ÜÝ[™\™HÚÙ[—ÛY]VÈÚÙ[—ÜÝ[™\™—CBˆ™]ÛÜš×ÛX™[HÚÙ[—ÛY]VÈ›™]ÛÜš×ÛX™[—CBƒBˆÈ]]Ø]NˆŒHÚYÛ™Y[[ÜˆYØXÞH]]ÜÙXÜ™]BˆYˆ\ÙWÝŒWÚ[[ƒBˆžNƒBˆœ›ÛHÙ\™\—Ù^[\ÜÝ™\šYžWÝØ[]ØXÝ[Û—Ú[[Ý™\šYžWØXÝ[Û—Ü^[ØYÚ\ÚBˆ[[H[[Ü˜]ÈYˆ\Ú[œÝ[˜ÙJ[[Ü˜]ËXÝ
H[ÙHßCBˆÚ×ÝŒK\œ—ØÛÙK\œ—Ù]Z[HÝ™\šYžWÝØ[]ØXÝ[Û—Ú[[
[[ŒWÜÚYÛ˜]\™KŒWÜX›X×ÚÙ^JCBˆYˆ›ÝÚ×ÝŒNƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜY\œ—ØÛÙK]Z[Y\œ—Ù]Z[
KBˆYˆ›ÝÝ™\šYžWØXÝ[Û—Ü^[ØYÚ\Ú
[[™Ù]
œ^[ØYÚ\Ú‹ˆŠKŒWÜ^[ØY
NƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHœ^[ØYÚ\ÚÛZ\ÛX]Ú‹Bˆ]Z[Hœ^[ØYÙ\È›ÝX]ÚÚYÛ™Y[[ŠKBˆYˆ[[™Ù]
™œ›ÛWÝˆ‹ˆŠK\\Š
HOH›ÝšY\‹\\Š
NƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[[Ü›ÝšY\—ÛZ\ÛX]Ú‹Bˆ]Z[H’[[œ›ÛWÝˆÙ\È›ÝX]Ú›ÝšY\ˆŠKBˆ^Ù\[\Ü\œ›ÜŽƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHŒWÜÚYÛš[™×Ý[˜]˜Z[X›H‹BˆY\ÜØYÙOH•ŒHØ[]ÚYÛš[™È›Ý]˜Z[X›HÛˆ\È›ÙHŠKLÃBˆ[ÙNƒBˆ]]ÜÙXÜ™]H
]K™Ù]
˜]]ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆØXØÙ\Ü×Ù\œ‹ØXØÙ\Ü×Û\ÙÈHÝ˜[Y]WÜÛÛØXØÙ\ÜÊ›ÝšY\‹]]ÜÙXÜ™]
CBˆYˆØXØÙ\Ü×Ù\œˆOH›ÚÈŽƒBˆÙÙÙ\‹Ø\›š[™Ê–ØYÛ\]ZY]WÚ[[HÛÛØXØÙ\Ü×Ù[šYY›ÝšY\I\È\œI\È‹Bˆ›ÝšY\–ÎŒLHYˆ›ÝšY\ˆ[ÙHˆ‹ØXØÙ\Ü×Ù\œŠCBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜWØXØÙ\Ü×Ù\œ‹Y\ÜØYÙOWØXØÙ\Ü×Û\ÙÊK
BˆHYˆØXØÙ\Ü×Ù\œˆOHš[˜[YØ]]ÜÙXÜ™]ˆ[ÙHÃBˆ
CBƒBˆÈØYÛÛBˆÛÛÈHØYÜÛÛÊ
CBˆÛÛH™^

›Üˆ[ˆÛÛÈYˆ™Ù]
šYŠHOHÛÛÚY
K›Û™JCBˆYˆ›ÝÛÛƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHœÛÛÛ›ÝÙ›Ý[™ŠKBƒBˆÚÙ[—ØHHÛÛ™Ù]
ÚÙ[—ØH‹ˆŠCBˆÚÙ[—ØˆHÛÛ™Ù]
ÚÙ[—Øˆ‹ˆŠCBƒBˆYˆÚÙ[—ØHOH•ˆˆÜˆÚÙ[—ØˆOH^ÝÚÙ[ŽƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHœÛÛÝÚÙ[—ÛZ\ÛX]Ú‹BˆY\ÜØYÙOYˆ”ÛÛ\ÈÝÚÙ[—Ø_KÞÝÚÙ[—ØŸK™\]Y\ÝY‹ÞÙ^ÝÚÙ[ŸHŠKBƒBˆ™\Ù\™\×ØHH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×ØH‹
JCBˆ™\Ù\™\×ØˆH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×Øˆ‹
JCBˆÝ[ÜÚ\™\ÈH›Ø]
ÛÛ™Ù]
Ý[ÜÚ\™\È‹
JCBƒBˆÈ˜[Y]H˜][È
‰HÛ\YÙHÛ\˜[˜ÙJCBˆYˆ™\Ù\™\×ØHˆ[™™\Ù\™\×ØˆˆƒBˆ^XÝYÜ˜][ÈH™\Ù\™\×ØˆÈ™\Ù\™\×ØCBˆ›ÝšYYÜ˜][ÈH[]ØˆÈ[]ØHYˆ[]ØHˆ[ÙHBˆ˜][×Ù]šX][ÛˆHXœÊ^XÝYÜ˜][ÈH›ÝšYYÜ˜][ÊHÈX^
^XÝYÜ˜][ËŒJCBˆYˆ˜][×Ù]šX][ÛˆˆŒŽƒBˆ™\]Z\™YØˆH›Ý[™
[]ØH
ˆ^XÝYÜ˜][ËŠCBˆZ[—ØˆH›Ý[™
™\]Z\™YØˆ
ˆŽNŠCBˆX^ØˆH›Ý[™
™\]Z\™YØˆ
ˆKŒ‹ŠCBˆ™]\›ˆœÛÛšYžJBˆÚÏQ˜[ÙKBˆ\œ›ÜHœ˜][×ÛZ\ÛX]Ú‹BˆY\ÜØYÙOJBˆˆ[[Ý[Z\ÛX]ÚˆØ[]Ø_HÝÚÙ[—Ø_H™\]Z\™\ÈÜ™\]Z\™YØŸHÙ^ÝÚÙ[ŸHƒBˆˆŠ0¬L‰HHÛZ[—ØŸx $ÞÛX^ØŸJKˆ[ÝH›ÝšYYØ[]ØŸHÙ^ÝÚÙ[ŸKˆƒBˆ
KBˆ™\]Z\™YØ[[Ý[Ø\™\]Z\™YØ‹BˆZ[—Ø[[Ý[Ø[Z[—Ø‹BˆX^Ø[[Ý[Ø[X^Ø‹Bˆ^XÝYÜ˜][Ï\›Ý[™
^XÝYÜ˜][ËŠKBˆ›ÝšYYÜ˜][Ï\›Ý[™
›ÝšYYÜ˜][ËŠKBˆ]šX][Û—ÜÝ\›Ý[™
˜][×Ù]šX][Ûˆ
ˆLŠKBˆÚÙ[—ØO]ÚÙ[—ØKBˆÚÙ[—ØY^ÝÚÙ[‹Bˆ
KBƒBˆÈÚXÚÈˆ˜[[˜ÙHÛˆ›Û›ÜÈYÙ\ˆ
›Üˆ™\Ù\˜][Û‹›ÝYXÝ[ÛŠCBˆ—ÛYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆ—Ø˜[[˜ÙHH›Ø]
—ÛYÙ\‹™Ù]
›ÝšY\‹Œ
JCBˆYˆ—Ø˜[[˜ÙH[]ØNƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[œÝY™šXÚY[Ýˆ‹BˆY\ÜØYÙOYˆ“™YYØ[]Ø_H‹]™HÝ—Ø˜[[˜Ù_HŠKBƒBˆÈÚXÚÈ^\›˜[TÑÕTÑÈ˜[[˜ÙHšXH˜[[˜ÙSÙŠ
H8 %™XY[Û›H™\šYšXØ][ÛˆÛ›CBˆ^Ø˜[[˜ÙHHÙ™]ÚÙ\˜ÌŒØ˜[[˜ÙWÚ[\›˜[
ÚZ[‹]›WØY™\ÜËÚÙ[—ØÛÛ˜XÝXÚ[X[ÊCBˆYˆ^Ø˜[[˜ÙH\È›Û™NƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH™^\›˜[Ø˜[[˜ÙWØÚXÚ×Ù˜Z[Y‹BˆY\ÜØYÙOHÛÝ[›Ý™\šYžH^\›˜[ÚÙ[ˆ˜[[˜ÙH8 %”È[˜]˜Z[X›HŠKLƒBˆYˆ^Ø˜[[˜ÙH[]ØŽƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[œÝY™šXÚY[Ù^\›˜[Ø˜[[˜ÙH‹BˆY\ÜØYÙOYˆ“™YYØ[]ØŸHÙ^ÝÚÙ[ŸHÛˆÛ™]ÛÜš×ÛX™[K]™HÙ^Ø˜[[˜Ù_H‹Bˆ˜[[˜ÙOY^Ø˜[[˜ÙJKBƒBˆÈ8¥ 8¥ Ü™X]H[™[™È[[
›È]]][ÛœÈY]
H8¥ 8¥ Bˆ[\ÜÙXÜ™]È\ÈÜÙXÜ™]ÃBˆ[[ÚYHˆ’S•S•^Ú[
[YK[YJ
J_K^×ÜÙXÜ™]ËÚÙ[—Ú^
Š_HƒBƒBˆÈÙ]ÛÛ˜][Y™\ÜÈ8 %Û›H›ØÙYYÈÚ[ˆ[HÛÛ™šYÝ\™Y
ÈÚYÛ™\ˆ
ÈØ]Ú\ˆ]˜Z[X›KƒBˆÈ‘U‘Tˆ\Ù\È™X\Ý\žKØ\×ÝØ[]Üˆ™YWØÛÛXÝÜ‹ƒBˆÝ˜][ÜÝ]\Ë˜][ØY™\ÜÈHÜÛÛÝ˜][ÜÝ]\ÊÚZ[ŠCBˆYˆÝ˜][ÜÝ]\ÈOHœ[™[™×ØÛÛ™šYÈˆÜˆ›Ý˜][ØY™\ÜÎƒBˆ™]\›ˆœÛÛšYžJBˆÚÏQ˜[ÙKBˆ\œ›ÜH˜][Ü[™[™×ØÛÛ™šYÈ‹BˆY\ÜØYÙOJBˆˆY[\]ZY]H\È\ØX›Y›ÜˆØÚZ[ŸNˆÛÛ˜][\È[™[™ÈÛÛ™šYÝ\˜][Û‹ˆƒBˆˆ”Ù]ØÚZ[‹\\Š
_WÔÓÓÕUSÐQ‘TÔÈÈHSSKÜÞ\Ý[HY™\ÜÈÛÛ›ÛYžHHÚYÛ™\‹ƒBˆˆ˜[™[œÝ\™HÐUUÐVWÔÑPÔ‘U[™HÚZ[ˆØ]Ú\ˆ\™HÛÛ™šYÝ\™YˆƒBˆˆ”ÙYHÑUØ\KØYZ[‹ÜÞ\Ý[KXY™\ÜÙ\È›ÜˆÝ\œ™[Ý]\ËˆƒBˆ
KBˆ
KLÃBƒBˆÈÝÜ™H[[[ˆ[[Èš[CBˆ[[×Ùš[HHÜËœ]š›Ú[ŠUWÑT‹œÛÛÛ\]ZY]WÚ[[ËšœÛÛˆŠCBˆ[[ÈHØYÚœÛÛŠ[[×Ùš[K×JCBˆ^\™\×Ø]H[YK[YJ
H
ÈÈÝ\ˆ^\žCBƒBˆ[[HÃBˆš[[ÚYŽˆ[[ÚYBˆœÛÛÚYŽˆÛÛÚYBˆœ›ÝšY\—ÝˆŽˆ›ÝšY\‹Bˆ™]›WØY™\ÜÈŽˆ]›WØY™\ÜËBˆÚÙ[—ØHŽˆÚÙ[—ØKBˆÚÙ[—ØˆŽˆÚÙ[—Ø‹Bˆ˜[[Ý[ØHŽˆ[]ØKBˆ˜[[Ý[ØˆŽˆ[]Ø‹Bˆ™^\›˜[ØÚZ[ˆŽˆÚZ[‹BˆÚÙ[—ØÛÛ˜XÝŽˆÚÙ[—ØÛÛ˜XÝBˆÚÙ[—ÜÝ[™\™ŽˆÚÙ[—ÜÝ[™\™Bˆ›™]ÛÜš×ÛX™[Žˆ™]ÛÜš×ÛX™[Bˆ˜][ØY™\ÜÈŽˆ˜][ØY™\ÜËBˆœÝ]\ÈŽˆœ[™[™×Ù^\›˜[Ù\ÜÚ]‹Bˆ™^\›˜[ÝYŽˆ›Û™KBˆ˜Ü™X]YØ]Žˆ[YK[YJ
KBˆ™^\™\×Ø]Žˆ^\™\×Ø]BˆCBˆ[[Ë˜\[™
[[
CBˆØ]™WÚœÛÛŠ[[×Ùš[K[[ÊCBƒBˆÈ\ÙHNˆ[[Ü™X]Y8 %ˆ›ÝY]YXÝYØZ][™È›Üˆ^\›˜[\ÜÚ]BˆÜZ\—ÛX™[HˆžÝÚÙ[—Ø_KÞÝÚÙ[—ØŸHƒBˆYÝØ[]Ú\ÝÜžWÙ]™[
Bˆ—ØY™\ÜÏ\›ÝšY\‹Bˆ]™[Ý\OHœÛÛØYÛ\]ZY]WÚ[[ØÜ™X]Y‹BˆÚZ[H›Û›ÜÈ‹Bˆ\ÜÙ]H•ˆ‹Bˆ[[Ý[X[]ØKBˆÝ]\ÏHœ[™[™È‹Bˆ\™XÝ[ÛHœÛÛ‹Bˆ[\›˜[ÝYZ[[ÚYBˆÚÙ[—ÜÝ[™\™H›˜]]™H‹Bˆ™]ÛÜš×ÛX™[H•›Û›ÜÈ‹Bˆ^\›˜[ÝÏ]˜][ØY™\ÜËBˆÛÛÚY\ÛÛÚYBˆZ\WÜZ\—ÛX™[Bˆ
CBˆÈ\ÙHH
^\›˜[ÚYJNˆ[™›Ü›H\ÝÜžH]TÑÕTÑÈ\ÜÚ]\È^XÝYÛ‹XÚZ[ƒBˆYÝØ[]Ú\ÝÜžWÙ]™[
Bˆ—ØY™\ÜÏ\›ÝšY\‹Bˆ]™[Ý\OHœÛÛØYÛ\]ZY]WÚ[[ØÜ™X]Y‹BˆÚZ[XÚZ[‹Bˆ\ÜÙ]Y^ÝÚÙ[‹Bˆ[[Ý[X[]Ø‹BˆÝ]\ÏHœ[™[™È‹Bˆ\™XÝ[ÛHœÛÛ‹Bˆ[\›˜[ÝYZ[[ÚYBˆÚÙ[—ØÛÛ˜XÝ]ÚÙ[—ØÛÛ˜XÝBˆÚÙ[—ÜÝ[™\™]ÚÙ[—ÜÝ[™\™Bˆ™]ÛÜš×ÛX™[[™]ÛÜš×ÛX™[Bˆ^\›˜[ÝÏ]˜][ØY™\ÜËBˆÛÛÚY\ÛÛÚYBˆZ\WÜZ\—ÛX™[Bˆ
CBƒBˆÙÙÙ\‹š[™›ÊBˆ–ÜÛÛØYÛ\]ZY]WÚ[[H[[I\È›ÝšY\I\ÈÛÛI\ÈIK™ˆ	\ÏIK™ˆÚZ[I\È‹Bˆ[[ÚY›ÝšY\‹ÛÛÚY[]ØK^ÝÚÙ[‹[]Ø‹ÚZ[ƒBˆ
CBƒBˆ™]\›ˆœÛÛšYžJBˆÚÏUYKBˆ[[ÚYZ[[ÚYBˆÛÛÚY\ÛÛÚYBˆÚÙ[—ØO]ÚÙ[—ØKBˆÚÙ[—Ø]ÚÙ[—Ø‹Bˆ[[Ý[ØOX[]ØKBˆ[[Ý[ØX[]Ø‹Bˆ^\›˜[ØÚZ[XÚZ[‹Bˆ˜][ØY™\ÜÏ]˜][ØY™\ÜËBˆÚÙ[—ØÛÛ˜XÝ]ÚÙ[—ØÛÛ˜XÝBˆÝ]\ÏHœ[™[™×Ù^\›˜[Ù\ÜÚ]‹Bˆ^\™\×Ø]Y^\™\×Ø]BˆY\ÜØYÙOYˆ”Ù[™Ø[]ØŸHÙ^ÝÚÙ[ŸHÈÝ˜][ØY™\ÜßHÛˆÛ™]ÛÜš×ÛX™[HÈÛÛ\]Kˆ[ÝÈHZ[ˆ›ÜˆÛÛ™š\›X][Û‹ˆ‹BˆØ\×ÝØ\›š[™ÏYˆ–[ÝH™YYØ\È
Û™]ÛÜš×ÛX™[H˜]]™HÚÙ[ŠHÈÙ[™Ù^ÝÚÙ[ŸKˆ‹Bˆ
KŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÜÛÛËØY[\]ZY]KØÛÛ™š\›H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÜÛÛ×ØYÛ\]ZY]WØÛÛ™š\›J
NƒBˆˆˆƒBˆØ]Ú\‹ÙØ]]Ø^HÛÛ™š\›\È^\›˜[\ÜÚ][™ÛÛ[Z]È\]ZY]KƒBƒBˆÔ’UPÐSˆØ]Ú\ˆUTÕ™\šYžHH^\›˜[ÝY˜[œÙ™\ˆ]Z[È‘Q“Ô‘HØ[[™È\ÎƒBˆKˆÚÙ[ˆY™\ÜÈH[[ÚÙ[—ØÛÛ˜XÝBˆ‹ˆ[[Ý[˜[œÙ™\œ™Y8¢b[[˜[[Ý[Øˆ
Ú][ˆÛ\YÙJCBˆËˆ™XÚ\Y[H˜][ØY™\ÜÈ
œ›ÛH[[
CBˆˆÙ[™\ˆH\Ù\‰ÜÈU“HY™\ÜÈ
œ›ÛH[[™]›WØY™\ÜÊCBˆKˆÚZ[ˆH[[™^\›˜[ØÚZ[ƒBƒBˆ\È[™Ú[\ÜÝ[Y\ÈØ]Ú\ˆ\È[™XYH™\šYšYY˜[œÙ™\ˆ˜[Y]KƒBˆÈ“ÕXØÙ\\˜š]˜\žH^\›˜[ÝYÚ]Ý]˜[Y][™È\ÙH]Z[ËƒBƒBˆ™\]Y\Ý›ÙNƒBˆÃBˆš[[ÚYŽˆ’S•S•K‹‹ˆ‹Bˆ™^\›˜[ÝYŽˆŒ‹‹ˆ‹ËÈØ]Ú\‹]™\šYšYY›ØÚØÚZ[ˆ\ÚBˆ™Ø]]Ø^WÜÙXÜ™]Žˆ‹‹‹ˆˆËÈ™\]Z\™Y8 %›ØÚÜÈYˆ›ÝÛÛ™šYÝ\™YBˆCBƒBˆ™]\›œÎˆÛÛ™š\›\È[[YXÝÈ‹Z[ÈÚ\™\ÃBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ[[ÚYH
]K™Ù]
š[[ÚYŠHÜˆˆŠKœÝš\

CBˆ^\›˜[ÝYH
]K™Ù]
™^\›˜[ÝYŠHÜˆˆŠKœÝš\

CBˆØ]]Ø^WÜÙXÜ™]H
]K™Ù]
™Ø]]Ø^WÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBƒBˆYˆ›Ý[[ÚYÜˆ›Ý^\›˜[ÝYƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH›Z\ÜÚ[™×ÙšY[ÈŠKBƒBˆÈØ]]Ø^H]]8 %™\]Z\™YÚ[ˆÐUUÐVWÔÑPÔ‘U\ÈÛÛ™šYÝ\™YBˆÛÛ™šYÝ\™YÜÙXÜ™]HÜË™Ù][Š‘ÐUUÐVWÔÑPÔ‘U‹ˆŠKœÝš\

CBˆYˆÛÛ™šYÝ\™YÜÙXÜ™]ƒBˆYˆ›ÝØ]]Ø^WÜÙXÜ™]ƒBˆÙÙÙ\‹Ø\›š[™Ê–ØYÛ\]ZY]WØÛÛ™š\›WHZ\ÜÚ[™×ÙØ]]Ø^WÜÙXÜ™]ŠCBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH›Z\ÜÚ[™×ÙØ]]Ø^WÜÙXÜ™]‹BˆY\ÜØYÙOH‘ÐUUÐVWÔÑPÔ‘U™\]Z\™YŠKCBˆYˆØ]]Ø^WÜÙXÜ™]OHÛÛ™šYÝ\™YÜÙXÜ™]ƒBˆÙÙÙ\‹Ø\›š[™Ê–ØYÛ\]ZY]WØÛÛ™š\›WH[˜[YÙØ]]Ø^WÜÙXÜ™]][\ŠCBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[˜[YÙØ]]Ø^WÜÙXÜ™]ŠKCBˆ[ÙNƒBˆÙÙÙ\‹Ø\›š[™Ê–ØYÛ\]ZY]WØÛÛ™š\›WHÐUUÐVWÔÑPÔ‘U›ÝÛÛ™šYÝ\™Y8 %™Y\Ú[™È[ÛÛ™š\›H™\]Y\ÝÈ›ÜˆÙXÝ\š]HŠCBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH™Ø]]Ø^WÛ›ÝØÛÛ™šYÝ\™Y‹BˆY\ÜØYÙOH”ÛÛØ]]Ø^H›ÝÛÛ™šYÝ\™YŠKLBƒBˆÈØY[[ÃBˆ[[×Ùš[HHÜËœ]š›Ú[ŠUWÑT‹œÛÛÛ\]ZY]WÚ[[ËšœÛÛˆŠCBˆ[[ÈHØYÚœÛÛŠ[[×Ùš[K×JCBˆ[[H™^

H›ÜˆH[ˆ[[ÈYˆK™Ù]
š[[ÚYŠHOH[[ÚY
K›Û™JCBˆYˆ›Ý[[ƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[[Û›ÝÙ›Ý[™ŠKBƒBˆÈ™\šYžH[[Ý]\È[™^\žH‘Q“Ô‘H[žH]]][ÛœÃBˆYˆ[[™Ù]
œÝ]\ÈŠHOHœ[™[™×Ù^\›˜[Ù\ÜÚ]ŽƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[[Û›ÝÜ[™[™È‹BˆY\ÜØYÙOYˆ’[[Ý]\È\ÈÚ[[™Ù]
	ÜÝ]\ÉÊ_HŠKBƒBˆYˆ[YK[YJ
Hˆ[[™Ù]
™^\™\×Ø]‹
NƒBˆ[[ÈœÝ]\È—HH™^\™YƒBˆØ]™WÚœÛÛŠ[[×Ùš[K[[ÊCBˆÙÙÙ\‹Ø\›š[™Ê–ØYÛ\]ZY]WØÛÛ™š\›WH[[Ù^\™Y[[I\È‹[[ÚY
CBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[[Ù^\™Y‹BˆY\ÜØYÙOH’[[^\™Y8 %›ÈÛÛ™š\›X][ÛˆÜÜÚX›HŠKLBƒBˆÈ™]™[\XØ]H^\›˜[ÝYÛÛ™š\›X][Ûˆ
Ø[YHYØ[››ÝÛÛ™š\›H][\H[[ÊCBˆ›ÜˆÝ\—Ú[[[ˆ[[ÎƒBˆYˆÝ\—Ú[[™Ù]
š[[ÚYŠHOH[[ÚY[™Ý\—Ú[[™Ù]
™^\›˜[ÝYŠHOH^\›˜[ÝYƒBˆÙÙÙ\‹Ø\›š[™Ê–ØYÛ\]ZY]WØÛÛ™š\›WH\XØ]WÙ^\›˜[ÝYYI\È[[OI\È[[I\È‹Bˆ^\›˜[ÝYÝ\—Ú[[™Ù]
š[[ÚYŠK[[ÚY
CBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH™\XØ]WÙ^\›˜[ÝY‹BˆY\ÜØYÙOH‘^\›˜[˜[œØXÝ[Ûˆ[™XYH\ÙYÈÛÛ™š\›H[›Ý\ˆ[[ŠKCBƒBˆÈ^˜XÝ[[]CBˆÛÛÚYH[[™Ù]
œÛÛÚYŠCBˆ›ÝšY\ˆH[[™Ù]
œ›ÝšY\—ÝˆŠCBˆ[]ØHH[[™Ù]
˜[[Ý[ØH‹
CBˆ[]ØˆH[[™Ù]
˜[[Ý[Øˆ‹
CBˆÚÙ[—ØHH[[™Ù]
ÚÙ[—ØH‹ˆŠCBˆÚÙ[—ØˆH[[™Ù]
ÚÙ[—Øˆ‹ˆŠCBˆÚZ[ˆH[[™Ù]
™^\›˜[ØÚZ[ˆ‹ˆŠCBˆ˜][ØY™\ÜÈH[[™Ù]
˜][ØY™\ÜÈ‹ˆŠCBƒBˆÈ8¥ 8¥ ™KXÛÛ[Z]˜[Y][Ûˆ
™Y›Ü™H[žH]]][ÛœÊH8¥ 8¥ BƒBˆÈ˜[Y]HÛÛ^\ÝÃBˆÛÛÈHØYÜÛÛÊ
CBˆÛÛH™^

›Üˆ[ˆÛÛÈYˆ™Ù]
šYŠHOHÛÛÚY
K›Û™JCBˆYˆ›ÝÛÛƒBˆ[[ÈœÝ]\È—HH›X[X[Ü™]šY]ÈƒBˆ[[È™\œ›Üˆ—HH”ÛÛ›Ý›Ý[™]ÛÛ™š\›X][Ûˆ[YHƒBˆØ]™WÚœÛÛŠ[[×Ùš[K[[ÊCBˆÙÙÙ\‹Ø\›š[™Ê–ØYÛ\]ZY]WØÛÛ™š\›WHÛÛÛ›ÝÙ›Ý[™[[I\È‹[[ÚY
CBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHœÛÛÛ›ÝÙ›Ý[™Ø]ØÛÛ™š\›HŠKLBƒBˆÈ˜[Y]Hˆ˜[[˜ÙH
™Y›Ü™HYXÝ[™ÊCBˆ—ÛYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆ—Ø˜[[˜ÙHH›Ø]
—ÛYÙ\‹™Ù]
›ÝšY\‹Œ
JCBˆYˆ—Ø˜[[˜ÙH[]ØNƒBˆ[[ÈœÝ]\È—HH›X[X[Ü™]šY]ÈƒBˆ[[È™\œ›Üˆ—HHˆ•ˆ˜[[˜ÙH[œÝY™šXÚY[]ÛÛ™š\›X][Ûˆ[YNˆYÝ—Ø˜[[˜Ù_K™YYYØ[]Ø_HƒBˆØ]™WÚœÛÛŠ[[×Ùš[K[[ÊCBˆÙÙÙ\‹Ø\›š[™Ê–ØYÛ\]ZY]WØÛÛ™š\›WH[œÝY™šXÚY[Ýˆ[[I\È›ÝšY\I\È‹[[ÚY›ÝšY\ŠCBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[œÝY™šXÚY[Ý—Ø]ØÛÛ™š\›H‹BˆY\ÜØYÙOH•ˆ˜[[˜ÙHÚ[™ÙYÚ[˜ÙH[[Ü™X][ÛˆŠKBƒBˆÈ8¥ 8¥ ÛÛ[Z]]]][ÛœÈ
[™KXÚXÚÜÈ\ÜÙY
H8¥ 8¥ BƒBˆÈKˆYXÝˆœ›ÛHYÙ\ƒBˆ—ÛYÙ\–Ü›ÝšY\—HH›Ý[™
—Ø˜[[˜ÙHH[]ØKŠCBˆØ]™WÚœÛÛŠQÑT—Ñ’SK—ÛYÙ\ŠCBƒBˆÈ‹ˆ\]HÛÛ™\Ù\™\È
ÈZ[Ú\™\ÃBƒBˆ™\Ù\™\×ØHH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×ØH‹
JCBˆ™\Ù\™\×ØˆH›Ø]
ÛÛ™Ù]
œ™\Ù\™\×Øˆ‹
JCBˆÝ[ÜÚ\™\ÈH›Ø]
ÛÛ™Ù]
Ý[ÜÚ\™\È‹
JCBƒBˆÈZ[Ú\™\ÃBˆ[\ÜX]\ÈÛX]BˆYˆÝ[ÜÚ\™\Èˆ[™™\Ù\™\×ØHˆƒBˆÚ\™\×ÛZ[YH›Ý[™

[]ØHÈ™\Ù\™\×ØJH
ˆÝ[ÜÚ\™\ËŠCBˆ[ÙNƒBˆÚ\™\×ÛZ[YH›Ý[™
ÛX]œÜ\
[]ØH
ˆ[]ØŠKŠCBƒBˆÛÛÈœ™\Ù\™\×ØH—HH›Ý[™
™\Ù\™\×ØH
È[]ØKŠCBˆÛÛÈœ™\Ù\™\×Øˆ—HH›Ý[™
™\Ù\™\×Øˆ
È[]Ø‹ŠCBˆÛÛÈÝ[ÜÚ\™\È—HH›Ý[™
Ý[ÜÚ\™\È
ÈÚ\™\×ÛZ[YŠCBˆ›ÝšY\œÈHÛÛœÙ]Y˜][
œ›ÝšY\œÈ‹ßJCBˆ›ÝšY\œÖÜ›ÝšY\—HH›Ý[™
›Ø]
›ÝšY\œË™Ù]
›ÝšY\‹Œ
JH
ÈÚ\™\×ÛZ[YŠCBˆØ]™WÜÛÛÊÛÛÊCBƒBˆÈËˆ™XÛÜ™Û‹XÚZ[ˆ˜[œØXÝ[ÛƒBˆÚZ[—Ù]HHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÚZ[—Ù]K˜\[™
ÃBˆ\HŽˆœÛÛØYÛ\]ZY]H‹BˆšÚ[™ŽˆœÛÛØYÛ\]ZY]H‹BˆœÛÛÚYŽˆÛÛÚYBˆœ›ÝšY\ˆŽˆ›ÝšY\‹Bˆ™]›WØY™\ÜÈŽˆ[[™Ù]
™]›WØY™\ÜÈŠKBˆÚÙ[—ØHŽˆÚÙ[—ØKBˆÚÙ[—ØˆŽˆÚÙ[—Ø‹Bˆ˜[[Ý[ØHŽˆ[]ØKBˆ˜[[Ý[ØˆŽˆ[]Ø‹Bˆ™^\›˜[ØÚZ[ˆŽˆÚZ[‹BˆÚÙ[—ØÛÛ˜XÝŽˆ[[™Ù]
ÚÙ[—ØÛÛ˜XÝŠKBˆÚÙ[—ÜÝ[™\™Žˆ[[™Ù]
ÚÙ[—ÜÝ[™\™ŠKBˆ™^\›˜[ÝYŽˆ^\›˜[ÝYBˆš[[ÚYŽˆ[[ÚYBˆ›ÜÚ\™\×ÛZ[YŽˆÚ\™\×ÛZ[YBˆ˜[[Ý[Žˆ[]ØKBˆœÞ[X›ÛŽˆ•ˆ‹BˆÚYŽˆ[[ÚYBˆ[Y\Ý[\ŽˆËBˆJCBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[—Ù]JCBƒBˆÈˆÜš]H\ÙYØ[]\ÝÜžH]™[ÃBˆ™]ÛÜš×ÛX™[H[[™Ù]
›™]ÛÜš×ÛX™[‹ˆŠCBˆÜZ\—ÛX™[HˆžÝÚÙ[—Ø_KÞÝÚÙ[—ØŸHƒBˆÙ]›WØY™\ÜÈH[[™Ù]
™]›WØY™\ÜÈ‹ˆŠCBƒBˆÈ\ÙHŽˆ^\›˜[\ÜÚ]ÛÛ™š\›YYÛ‹XÚZ[ƒBˆYÝØ[]Ú\ÝÜžWÙ]™[
Bˆ—ØY™\ÜÏ\›ÝšY\‹Bˆ]™[Ý\OHœÛÛØYÛ\]ZY]WÙ^\›˜[ÝØÛÛ™š\›YY‹BˆÚZ[XÚZ[‹Bˆ\ÜÙ]]ÚÙ[—Ø‹Bˆ[[Ý[X[]Ø‹BˆÝ]\ÏH˜ÛÛ™š\›YY‹Bˆ\™XÝ[ÛHœÛÛ‹Bˆ[\›˜[ÝYZ[[ÚYBˆ^\›˜[ÝYY^\›˜[ÝYBˆÚÙ[—ØÛÛ˜XÝZ[[™Ù]
ÚÙ[—ØÛÛ˜XÝŠKBˆÚÙ[—ÜÝ[™\™Z[[™Ù]
ÚÙ[—ÜÝ[™\™ŠKBˆ™]ÛÜš×ÛX™[[™]ÛÜš×ÛX™[Bˆ^\›˜[Ùœ›ÛOWÙ]›WØY™\ÜËBˆ^\›˜[ÝÏ]˜][ØY™\ÜËBˆÛÛÚY\ÛÛÚYBˆZ\WÜZ\—ÛX™[Bˆ
CBƒBˆÈ\ÙHØNˆˆÛÛ[Z]Y
YXÝYœ›ÛHØ[]
CBˆYÝØ[]Ú\ÝÜžWÙ]™[
Bˆ—ØY™\ÜÏ\›ÝšY\‹Bˆ]™[Ý\OHœÛÛØYÛ\]ZY]WÙ^\›˜[ÝØÛÛ™š\›YY‹BˆÚZ[H›Û›ÜÈ‹Bˆ\ÜÙ]H•ˆ‹Bˆ[[Ý[X[]ØKBˆÝ]\ÏH˜ÛÛ™š\›YY‹Bˆ\™XÝ[ÛHœÛÛ‹Bˆ[\›˜[ÝYZ[[ÚYBˆ^\›˜[ÝYY^\›˜[ÝYBˆÚÙ[—ÜÝ[™\™H›˜]]™H‹Bˆ™]ÛÜš×ÛX™[H•›Û›ÜÈ‹BˆÛÛÚY\ÛÛÚYBˆZ\WÜZ\—ÛX™[Bˆ
CBƒBˆÈ\ÙHØŽˆÚ\™\ÈZ[Y8 %š[X\žH]™[š\ÚX›H[™\ˆˆØ[]BˆYÝØ[]Ú\ÝÜžWÙ]™[
Bˆ—ØY™\ÜÏ\›ÝšY\‹Bˆ]™[Ý\OHœÛÛØYÛ\]ZY]WÛÛZ[Y‹BˆÚZ[H›Û›ÜÈ‹Bˆ\ÜÙ]H•ˆ‹Bˆ[[Ý[X[]ØKBˆÝ]\ÏH˜ÛÛ™š\›YY‹Bˆ\™XÝ[ÛHœÛÛ‹Bˆ[\›˜[ÝYZ[[ÚYBˆ^\›˜[ÝYY^\›˜[ÝYBˆÚÙ[—ÜÝ[™\™H›˜]]™H‹Bˆ™]ÛÜš×ÛX™[H•›Û›ÜÈ‹BˆÛÛÚY\ÛÛÚYBˆÜÚ\™\Ï\Ú\™\×ÛZ[YBˆZ\WÜZ\—ÛX™[Bˆ
CBƒBˆÈKˆX\šÈ[[\ÈÛÛ™š\›YYBˆ[[ÈœÝ]\È—HH˜ÛÛ™š\›YYƒBˆ[[È™^\›˜[ÝY—HH^\›˜[ÝYBˆ[[È˜ÛÛ™š\›YYØ]—HH[YK[YJ
CBˆ[[È›ÜÚ\™\×ÛZ[Y—HHÚ\™\×ÛZ[YBˆØ]™WÚœÛÛŠ[[×Ùš[K[[ÊCBƒBˆÙÙÙ\‹š[™›ÊBˆ–ØYÛ\]ZY]WØÛÛ™š\›WH[[I\È›ÝšY\I\ÈÛÛI\ÈÛÛ™š\›YYIK™ˆ	\ÏIK™ˆÚ\™\ÏIK™ˆ‹Bˆ[[ÚY›ÝšY\‹ÛÛÚY[]ØKÚÙ[—Ø‹[]Ø‹Ú\™\×ÛZ[YBˆ
CBƒBˆ™]\›ˆœÛÛšYžJBˆÚÏUYKBˆ[[ÚYZ[[ÚYBˆÝ]\ÏH˜ÛÛ™š\›YY‹BˆÛÛÚY\ÛÛÚYBˆÜÚ\™\×ÛZ[Y\Ú\™\×ÛZ[YBˆ™\Ù\™\×ØO\ÛÛÈœ™\Ù\™\×ØH—KBˆ™\Ù\™\×Ø\ÛÛÈœ™\Ù\™\×Øˆ—KBˆY\ÜØYÙOYˆ“\]ZY]HÛÛ™š\›YYˆ[ÝH]™HÜÚ\™\×ÛZ[YHÚ\™\Ëˆ‹Bˆ
KŒBƒBƒBˆÈ8¥ 8¥ 8¥ [™\ÜÝYHÍÌˆÜ›ÜÜËPÚZ[ˆYS\]ZY]H8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BƒBˆÈ‹LNˆ’Vˆ[ˆRHØ[]ÚXÚÈÛˆÝ\\
X\Ý\ˆÛ›JCBˆÈ“ÕNˆÝX\™È\™H[œÚYH[œÝ\™WØZWÝØ[]

H[™™XÛÛ\]WÚZYÚÛÙ™œÙ]Ùœ›ÛWÛYÙ\Š
CB™[œÝ\™WØZWÝØ[]

CBœ™XÛÛ\]WÚZYÚÛÙ™œÙ]Ùœ›ÛWÛYÙ\Š
HÈKH[š]X[^™HÙ™œÙ]BƒBƒBˆÈ\È›ØÚÈš^\ÈHÍ\œ›ÜœÈ[ˆÚ]žNƒBˆÈKˆÝ\Ü[™ÈÝY\ÝÙ\ÜÚ[ÛœÈ
›ÈØ[]™\]Z\™Y
CBˆÈ‹ˆY[™ÈØ\KØZKÙš[\ËÝ\ØY[™Ú[BˆÈËˆY[™ÈØ\KØZKØÚ][X\ÃBˆÈˆ[œÝ\š[™È[Ø\KØZKÜÙ\ÜÚ[ÛœËÊˆ›Ý]\ÈÛÜšÈÛÜœ™XÝCBƒB™œ›ÛH›\ÚÈ[\ÜXZÙWÜ™\ÜÛœÙCBƒB•RWÓTÕÔ‘TÔÓ”ÑTÎˆXÝÜÝ‹XÝHHßCBƒB™YˆØÝ\œ™[ØXÝÜ—ÚY
Ø[]ˆÝˆ›Û™JHOˆ\VÜÝ‹Ýˆ›Û™WNƒBˆˆˆƒBˆ™]\›œÈ
Y[]WÚÙ^KÝY\ÝÚYÜˆ›Û™JKƒBˆYˆ›ÈØ[]›ÝšYY\Ù\ÈÝY\ÝY›Üˆ[›Ûž[[Ý\È\ØYÙKƒBˆˆˆƒBˆØ[]H
Ø[]Üˆ™\]Y\Ý˜ÛÛÚÚY\Ë™Ù]
—ØY™\ÜÈŠHÜˆˆŠKœÝš\

CBˆÝY\ÝÚYH›Û™CBˆYˆ›ÝØ[]ƒBˆÝY\ÝÚYHÙ]ÛÜ—ÜÙ]ÙÝY\ÝÚY

CBˆØ[]Hˆ‘ÕQTÕžÙÝY\ÝÚYHƒBˆ™]\›ˆØ[]ÝY\ÝÚYBƒBƒB\œ›Ý]J‹Ø\KÝ˜ZKØ\ÚÈ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝ˜ZWØ\ÚÊ
NƒBˆˆˆƒBˆYÚÙZYÚ[™Ú[3¬ó®s¬H3á3¯ó¯H]X[[HYÙ[
˜ZJKƒBˆ3©óàs­óàó®s¯3¯óà3¯ó®s­s«óá3¬s®H3§3§ó§s§È3¬sà3ã3á3¯ÈÕTÕÓWÓSÑSÕT“3á3¯óáHZWØYÙ[ÜÙ\šXÙKƒBˆ3¥3­s¯H3®³¬s®ó­s«È3¯³¬s¯s«3á3¯ÈØ\KØÚ]3¬ó®s¬H3¯s¬H3¬sà3¯óá³ãs¬ó¯óás¯3­H™XÝ\œÚ[Û‹ƒBˆˆˆƒBˆÝ\H[YK[YJ
CBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆ›Û\H
]K™Ù]
œ›Û\ŠHÜˆˆŠKœÝš\

CBˆ\ÝÜžHH]K™Ù]
š\ÝÜžHŠHÜˆ×CBˆ[™ÈH
]K™Ù]
›[™ÈŠHÜˆ™[ŠKœÝš\

CBˆÙ\ÜÚ[Û—ÚYH
]K™Ù]
œÙ\ÜÚ[Û—ÚYŠHÜˆˆŠKœÝš\

HÜˆ›Û™CBƒBˆYˆ›Ý›Û\[™\Ú[œÝ[˜ÙJ\ÝÜžK\Ý
NƒBˆÈ˜[˜XÚÎˆ[H\Ý\Ù\ˆY\ÜØYÙHœ›ÛH›ÝšYY\ÝÜžH^[ØYBˆ›Üˆ\ÙÈ[ˆ™]™\œÙY
\ÝÜžJNƒBˆYˆ›Ý\Ú[œÝ[˜ÙJ\ÙËXÝ
NƒBˆÛÛ[YCBˆ›ÛHH
\ÙË™Ù]
œ›ÛHŠHÜˆˆŠK›ÝÙ\Š
CBˆÛÛ[H
\ÙË™Ù]
˜ÛÛ[ŠHÜˆˆŠKœÝš\

CBˆYˆ›ÛHOH\Ù\ˆˆ[™ÛÛ[ƒBˆ›Û\HÛÛ[Bˆœ™XZÃBƒBˆYˆ›Ý›Û\ƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHœ›Û\™\]Z\™YŠKBƒBˆ\WÚÙ^HH
ÜË™Ù][ŠS•“ÔP×ÐTWÒÑVHŠHÜˆˆŠKœÝš\

CBˆYˆ›Ý\WÚÙ^HÜˆ›Ý[›ÜXÎƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHS•“ÔP×ÐTWÒÑVH›ÝÛÛ™šYÝ\™YŠKLBƒBˆžNƒBˆÛY[H[›ÜXË[›ÜXÊ\WÚÙ^OX\WÚÙ^JCBˆY\ÜØYÙ\ÈH×CBˆ™XÙ[Ú\ÝH\ÝÜžVËLL—CBˆ›Üˆ[ˆ™XÙ[Ú\ÝƒBˆ›ÛHH™Ù]
œ›ÛH‹\Ù\ˆŠCBˆÛÛ[H™Ù]
˜ÛÛ[‹ˆŠCBˆY\ÜØYÙ\Ë˜\[™
Èœ›ÛHŽˆ›ÛK˜ÛÛ[ŽˆÛÛ[JCBƒBˆÈYÚÙZYÚ™]šY]˜[œ›ÛHÙ™›[™HÛÜœ\ÃBˆÛÜœ\ÈHÛØYÛÙ™›[™WØÛÜœ\×Ù[šY\Ê
CBˆÙ^]ÛÜ™ÈHÝË›ÝÙ\Š
H›ÜˆÈ[ˆ›Û\œÜ]

HYˆ[ŠÊHˆ×CBˆØÛÜ™YH×CBˆ›Üˆ[žH[ˆÛÜœ\ÎƒBˆ›ØˆHˆžÙ[žK™Ù]
	Ü›Û\	Ë	ÉÊ_HÙ[žK™Ù]
	Ü™\ÜÛœÙIË	ÉÊ_H‹›ÝÙ\Š
CBˆØÛÜ™HHÝ[JH›ÜˆÝÈ[ˆÙ^]ÛÜ™ÈYˆÝÈ[ˆ›ØŠCBˆYˆØÛÜ™NƒBˆØÛÜ™Y˜\[™

ØÛÜ™K[žJJCBˆØÛÜ™YœÛÜ
Ù^O[[X™HˆÌK™]™\œÙOUYJCBˆÛÛ^Ø›ØÚÜÈH×CBˆ›ÜˆË[žH[ˆØÛÜ™YÎŒ×NƒBˆÛÛ^Ø›ØÚÜË˜\[™
Bˆˆ–ÐTÒU‘HÙ[žK™Ù]
	Ý[Y\Ý[\	Ê_WHÙ[žK™Ù]
	Ü›Û\	Ë	ÉÊVÎŒMŒ_WžÙ[žK™Ù]
	Ü™\ÜÛœÙIË	ÉÊVÎ_HƒBˆ
CBƒBˆÝ[[X\žWÝZ[H—ˆ‹š›Ú[ŠÙˆžÛK™Ù]
	Ü›ÛIÊ_NˆÛK™Ù]
	ØÛÛ[	Ë	ÉÊVÎŒŒ_Hˆ›ÜˆH[ˆ™XÙ[Ú\ÝËM—WJCBˆ™]šY]˜[ØÛÛ^H——ˆ‹š›Ú[ŠÛÛ^Ø›ØÚÜÊHYˆÛÛ^Ø›ØÚÜÈ[ÙHŠ›Èš[ÜˆÛ›ÝÛYÙH›Ý[™
HƒBƒBˆ\ÝÛY]HHRWÓTÕÔ‘TÔÓ”ÑTË™Ù]
Ù\ÜÚ[Û—ÚYÜˆ™Y˜][ŠHYˆÙ\ÜÚ[Û—ÚYÜˆ\ÝÜžH[ÙH›Û™CBƒBˆÞ\Ý[WÜ›Û\H
Bˆ–[ÝH\™HH›Û›ÜÈ]X[[H\˜Ú]XÝ
˜ZJKˆƒBˆ[œÝÙ\ˆÛX\›H[™ÛÛ˜Ü™][K[ˆH[™ÝXYÙHÙˆH\Ù\‹ˆƒBˆ•\ÙHH™]šY]™Y›Ú™XÝY[[ÜžHÚ[ˆ[[[™È›Ý™\X][Ý\ˆ\ÝY\ÜØYÙH™\˜˜][KˆƒBˆ
CBˆYˆÛÛ^Ø›ØÚÜÎƒBˆÞ\Ý[WÜ›Û\
ÏH—”™]šY]™YÛ›ÝÛYÙN—ˆˆ
È™]šY]˜[ØÛÛ^BˆYˆÝ[[X\žWÝZ[ƒBˆÞ\Ý[WÜ›Û\
ÏH—”™XÙ[ÛÛ™\œØ][ÛˆÝ[[X\žN—ˆˆ
ÈÝ[[X\žWÝZ[BˆYˆ\ÝÛY]H[™\ÝÛY]K™Ù]
œ™\ÜÛœÙHŠNƒBˆÞ\Ý[WÜ›Û\
ÏH—”™]š[Ý\È™\HÛ˜\ÚÝ—ˆˆ
È
\ÝÛY]K™Ù]
œ™\ÜÛœÙH‹ˆŠVÎŒJCBƒBˆY\ÜØYÙ\Ë˜\[™
Èœ›ÛHŽˆ\Ù\ˆ‹˜ÛÛ[Žˆ›Û\JCBƒBˆ[Ù[HÜË™Ù][Š•RWÓSÑS‹˜Û]YKLËMK\ÛÛ›™][]\ÝŠCBˆ™\ÜHÛY[›Y\ÜØYÙ\Ë˜Ü™X]JBˆ[Ù[[[Ù[BˆX^ÝÚÙ[œÏLŒBˆ[\\˜]\™OLŒËBˆÞ\Ý[O\Þ\Ý[WÜ›Û\BˆY\ÜØYÙ\Ï[Y\ÜØYÙ\ËBˆ
CBˆ^HˆƒBˆ›Üˆ›ØÚÈ[ˆ™\Ü˜ÛÛ[ƒBˆYˆÙ]]Š›ØÚË\H‹ˆŠHOH^ŽƒBˆ^
ÏHÙ]]Š›ØÚË^‹ˆŠCBƒBˆ][˜ÞWÛ\ÈH[

[YK[YJ
HHÝ\
H
ˆL
CBƒBˆÈ˜XÚÈ\Ý™\ÜÛœÙH\ˆÙ\ÜÚ[ÛˆÈ]XÝXØÚY[[™\X]ÃBˆ™\ÜÚ\ÚH\ÚX‹œÚLMŠ^™[˜ÛÙJ
JKš^YÙ\Ý

HYˆ^[ÙH›Û™CBˆRWÓTÕÔ‘TÔÓ”ÑTÖÜÙ\ÜÚ[Û—ÚYÜˆ™Y˜][—HHÃBˆœ›Û\Žˆ›Û\Bˆœ™\ÜÛœÙHŽˆ^Bˆš\ÚŽˆ™\ÜÚ\ÚBˆÈŽˆ[YK[YJ
KBˆCBˆ™]\›ˆœÛÛšYžJBˆÚÏUYKBˆ™\ÜÛœÙO]^Bˆ[Ù[[[Ù[Bˆ][˜ÞWÛ\Ï[][˜ÞWÛ\ËBˆÙ\ÜÚ[Û—ÚY\Ù\ÜÚ[Û—ÚYBˆ
KŒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™^Ù\[ÛŠ•˜ZHYÙ[\œ›ÜˆŠCBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›Ü\ÝŠJJKLBƒBƒB\œ›Ý]J‹Ø\KÝ˜ZKØ\ÚÈ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝ˜ZWØ\Ú×ÙÙ]Û›ÝØ[ÝÙY

NƒBˆ™]\›ˆÛY]ÙÛ›ÝØ[ÝÙYÜÜÝÚ[

CBƒBƒBˆÈÝ™\œšYH^\Ý[™ÈØ\KØZKÜÙ\ÜÚ[ÛœÈ›Ý]\ÈÚ]Œˆ™\œÚ[ÛœÈ]Ý\ÜÝY\ÝÃB\œ›Ý]J‹Ø\KØZKÜÙ\ÜÚ[ÛœÈ‹Y]ÙÏVÈ‘ÑU‹”ÔÕ—JCB™Yˆ\WØZWÜÙ\ÜÚ[Ûœ×ØÛÛXš[™Y

NƒBˆˆˆ’[™H›ÝÑU
\Ý
H[™ÔÕ
Ü™X]JH›ÜˆÙ\ÜÚ[ÛœÈˆˆƒBˆYˆ™\]Y\Ý›Y]ÙOH‘ÑUŽƒBˆÈ\ÝÙ\ÜÚ[ÛœÈ›ÜˆÝ\œ™[\Ù\ˆ
Ø[]ÜˆÝY\Ý
CBˆØ[]H™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆ›Û™CBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]
CBƒBˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆ\Ù\—ÜÙ\ÜÚ[ÛœÈH×CBˆÜœ[—ÚYÈHÙ]

CBƒBˆ›ÜˆÈ[ˆÙ\ÜÚ[ÛœÎƒBˆÚYHË™Ù]
šYŠCBˆYˆ›ÝÚYƒBˆÛÛ[YCBƒBˆÙ\ÜÚ[Û—Ý\HH
Ë™Ù]
œÙ\ÜÚ[Û—Ý\HŠHÜˆ
Ë™Ù]
›Y]HŠHÜˆßJK™Ù]
œÙ\ÜÚ[Û—Ý\HŠHÜˆ˜Ú]ŠCBƒBˆYˆÙ\ÜÚ[Û—ÛY\ÜØYÙ\×Ù^\ÝÊÚY
NƒBˆYˆË™Ù]
Ø[]ŠHOHY[]H[™›ÝË™Ù]
˜\˜Ú]™YŠH[™Ù\ÜÚ[Û—Ý\HOH˜Ú]ŽƒBˆÛ›Ü›X[^™WÜÙ\ÜÚ[Û—ÜÙ[XÝYÛ[Ù[
ÊCBˆ\Ù\—ÜÙ\ÜÚ[ÛœË˜\[™
ÊCBˆ[ÙNƒBˆÜœ[—ÚYË˜Y
ÚY
CBˆÈÜ[Û˜[ÛX[\ÙˆH[™^›ÜˆÜœ[™YÙ\ÜÚ[ÛœÃBˆ™[[Ý™WÜÙ\ÜÚ[Û—Ùœ›ÛWÚ[™^
ÚYØ[]ZY[]JCBƒBˆYˆÜœ[—ÚYÎƒBˆÙ\ÜÚ[ÛœÈHÜÈ›ÜˆÈ[ˆÙ\ÜÚ[ÛœÈYˆË™Ù]
šYŠH›Ý[ˆÜœ[—ÚY×CBˆØ]™WØZWÜÙ\ÜÚ[ÛœÊÙ\ÜÚ[ÛœÊCBƒBˆÈÛÜžH\]YØ]
™]Ù\Ýš\œÝ
CBˆ\Ù\—ÜÙ\ÜÚ[ÛœËœÛÜ
Ù^O[[X™HÎˆË™Ù]
\]YØ]‹ˆŠK™]™\œÙOUYJCBƒBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÈ›ÚÈŽˆYKœÙ\ÜÚ[ÛœÈŽˆ\Ù\—ÜÙ\ÜÚ[ÛœßJJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜBƒBˆ[Yˆ™\]Y\Ý›Y]ÙOH”ÔÕŽƒBˆÈÜ™X]H™]ÈÙ\ÜÚ[ÛƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆØ[]Ú[ˆH]K™Ù]
Ø[]ŠCBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]Ú[ŠCBƒBˆ]HH
]K™Ù]
]HŠHÜˆ“™]ÈÚ]ŠKœÝš\

VÎŒLŒCBˆ[Ù[H
]K™Ù]
›[Ù[ŠHÜˆ˜]]ÈŠKœÝš\

CBƒBˆÙ\ÜÚ[ÛˆHØÜ™X]WÜÙ\ÜÚ[Û—Ü™XÛÜ™
Ù\ÜÚ[Û—Ý\OH˜Ú]‹Ø[]ZY[]K]O]]JCBˆÙ\ÜÚ[Û–È›[Ù[—HH[Ù[BˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆ›Üˆ][H[ˆÙ\ÜÚ[ÛœÎƒBˆYˆ][K™Ù]
šYŠHOHÙ\ÜÚ[Û‹™Ù]
šYŠNƒBˆ][VÈ›[Ù[—HH[Ù[Bˆ][VÈœÙ[XÝYÛ[Ù[ÚY—HH[Ù[ÜˆÙY˜][Û[Ù[ÚY

CBˆY]HH][K™Ù]
›Y]HŠHYˆ\Ú[œÝ[˜ÙJ][K™Ù]
›Y]HŠKXÝ
H[ÙHßCBˆY]VÈœÙ[XÝYÛ[Ù[ÚY—HH][VÈœÙ[XÝYÛ[Ù[ÚY—CBˆ][VÈ›Y]H—HHY]CBˆœ™XZÃBˆØ]™WØZWÜÙ\ÜÚ[ÛœÊÙ\ÜÚ[ÛœÊCBƒBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÈ›ÚÈŽˆYKšYŽˆÙ\ÜÚ[Û‹™Ù]
šYŠKœÙ\ÜÚ[ÛˆŽˆÙ\ÜÚ[ÛŸJJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜBƒBƒBƒB\œ›Ý]J‹Ø\KØÚ]ÜÙ\ÜÚ[Û‹ÏÙ\ÜÚ[Û—ÚY‹ÛY\ÜØYÙ\È‹Y]ÙÏVÈ‘ÑU‹”ÔÕ—JCB™Yˆ\WØZWÜÙ\ÜÚ[Û—ÛY\ÜØYÙ\ÊÙ\ÜÚ[Û—ÚY
NƒBˆˆˆ‘Ù]Y\ÜØYÙ\È›ÜˆHÜXÚYšXÈÙ\ÜÚ[ÛˆˆˆƒBˆØ[]Ú[ˆH
™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

CBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]Ú[ŠCBƒBˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆÙ\ÜÚ[ÛˆH›Û™CBˆ›ÜˆÈ[ˆÙ\ÜÚ[ÛœÎƒBˆYˆ
BˆË™Ù]
šYŠHOHÙ\ÜÚ[Û—ÚYBˆ[™›ÝË™Ù]
˜\˜Ú]™YŠCBˆ[™Ë™Ù]
Ø[]ŠHOHY[]CBˆ
NƒBˆÙ\ÜÚ[ÛˆHÃBˆœ™XZÃBƒBˆÈ]™[ˆYˆÙ\ÜÚ[ÛˆY]Y]H\ÈZ\ÜÚ[™ËžHÈØYY\ÜØYÙ\Èœ›ÛH\ÚÃBˆÈ
^HX^H^\Ýœ›ÛH\˜Ú]XÝÙ\ÜÚ[ÛœÈÜˆÜ›ÜÜË]\H˜[œÚ][ÛœÊCBˆ[œÝ\™WÜÙ\ÜÚ[Û—ÛY\ÜØYÙ\×Ùš[JÙ\ÜÚ[Û—ÚY
CBˆY\ÜØYÙ\ÈHØYÜÙ\ÜÚ[Û—ÛY\ÜØYÙ\ÊÙ\ÜÚ[Û—ÚY
CBƒBˆYˆ›ÝÙ\ÜÚ[Ûˆ[™›ÝY\ÜØYÙ\ÎƒBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÈ›ÚÈŽˆYKœÙ\ÜÚ[ÛˆŽˆ›Û™K›Y\ÜØYÙ\ÈŽˆ×_JJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJBˆÕQTÕÐÓÓÒÒQWÓSQKBˆÝY\ÝÚYBˆX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËBˆÛ›OUYKBˆØ[Y\Ú]OH“^‹Bˆ
CBˆ™]\›ˆ™\ÜŒBˆÛ›Ü›X[^™WÜÙ\ÜÚ[Û—ÜÙ[XÝYÛ[Ù[
Ù\ÜÚ[ÛŠCBƒBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÈ›ÚÈŽˆYKœÙ\ÜÚ[ÛˆŽˆÙ\ÜÚ[Û‹›Y\ÜØYÙ\ÈŽˆY\ÜØYÙ\ßJJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJBˆÕQTÕÐÓÓÒÒQWÓSQKBˆÝY\ÝÚYBˆX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËBˆÛ›OUYKBˆØ[Y\Ú]OH“^‹Bˆ
CBˆ™]\›ˆ™\ÜBƒBƒB\œ›Ý]J‹Ø\KØZKÜÙ\ÜÚ[ÛœËÏÙ\ÜÚ[Û—ÚY‹ÛY\ÜØYÙ\È‹Y]ÙÏVÈ‘ÑU‹”ÔÕ—JCB™Yˆ\WØZWÜÙ\ÜÚ[Û—ÛY\ÜØYÙ\×Ø[X\ÊÙ\ÜÚ[Û—ÚY
NƒBˆˆˆÛÛ\]Xš[]HÚ[H›ÜˆYØXÞHØ\KØZKÜÙ\ÜÚ[ÛœËÏY‹ÛY\ÜØYÙ\È›Ý]KˆˆˆƒBˆ™]\›ˆ\WØZWÜÙ\ÜÚ[Û—ÛY\ÜØYÙ\ÊÙ\ÜÚ[Û—ÚY
CBƒBƒB\œ›Ý]J‹Ø\KØZKÜÙ\ÜÚ[ÛœËÏÙ\ÜÚ[Û—ÚYˆ‹Y]ÙÏVÈ”UÒ—JCB™Yˆ\WØZWÜÙ\ÜÚ[Û—Ý\]JÙ\ÜÚ[Û—ÚY
NƒBˆˆˆ•\]HÙ\ÜÚ[Ûˆ
K™Ë‹™[˜[YJHˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆ™]×Ý]HH
]K™Ù]
]HŠHÜˆˆŠKœÝš\

CBˆØ[]Ú[ˆH]K™Ù]
Ø[]ŠHÜˆ™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆˆƒBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]Ú[ŠCBƒBˆYˆ›Ý™]×Ý]NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“Z\ÜÚ[™È]HŸJKBƒBˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆ›Ý[™H˜[ÙCBˆ\]YÜÙ\ÜÚ[ÛˆH›Û™CBˆ›ÜˆÈ[ˆÙ\ÜÚ[ÛœÎƒBˆYˆË™Ù]
šYŠHOHÙ\ÜÚ[Û—ÚYƒBˆÝÛ™\ˆHË™Ù]
Ø[]ŠHÜˆˆƒBˆYˆÝÛ™\ˆ[™Ø[]Ú[ˆ[™ÝÛ™\ˆOHØ[]Ú[ˆ[™›Ý
ÝÛ™\‹œÝ\ÝÚ]
‘ÕQTÕˆŠH[™Y[]KœÝ\ÝÚ]
‘ÕQTÕˆŠJNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“›Ý]]Üš^™YŸJKÃBˆÖÈ]H—HH™]×Ý]VÎŒLŒCBˆÖÈ\]YØ]—HH]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆƒBˆ\]YÜÙ\ÜÚ[ÛˆHÃBˆ›Ý[™HYCBˆœ™XZÃBƒBˆYˆ›Ý›Ý[™ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ”Ù\ÜÚ[Ûˆ›Ý›Ý[™ŸJKBƒBˆØ]™WØZWÜÙ\ÜÚ[ÛœÊÙ\ÜÚ[ÛœÊCBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÈ›ÚÈŽˆYK\]YŽˆYKœÙ\ÜÚ[ÛˆŽˆ\]YÜÙ\ÜÚ[ÛŸJJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜBƒBƒB\œ›Ý]J‹Ø\KØZWÜÙ\ÜÚ[ÛœËÏÙ\ÜÚ[Û—ÚY‹Û[Ù[‹Y]ÙÏVÈ”ÔÕ—JCB\œ›Ý]J‹Ø\KØÚ]ÜÙ\ÜÚ[Û‹ÏÙ\ÜÚ[Û—ÚY‹Û[Ù[‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØZWÜÙ\ÜÚ[Û—Û[Ù[Ý\]JÙ\ÜÚ[Û—ÚY
NƒBˆˆˆ”\œÚ\ÝHÙ[XÝY[Ù[›ÜˆHÙ\ÜÚ[Û‹ˆˆˆƒBƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆØ[]Ú[ˆH
]K™Ù]
Ø[]ŠHÜˆ™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

CBˆ[Ù[ÚYH
]K™Ù]
›[Ù[ÚYŠHÜˆˆŠKœÝš\

CBƒBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]Ú[ŠCBƒBˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆ\™Ù]H›Û™CBˆ›ÜˆÈ[ˆÙ\ÜÚ[ÛœÎƒBˆYˆË™Ù]
šYŠHOHÙ\ÜÚ[Û—ÚYƒBˆ\™Ù]HÃBˆœ™XZÃBƒBˆYˆ›Ý\™Ù]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ”Ù\ÜÚ[Ûˆ›Ý›Ý[™ŸJKBƒBˆÝÛ™\ˆH\™Ù]™Ù]
Ø[]ŠHÜˆˆƒBˆYˆÝÛ™\ˆ[™›ÝÝÛ™\‹œÝ\ÝÚ]
‘ÕQTÕˆŠH[™ÝÛ™\ˆOHY[]NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“›Ý]]Üš^™YŸJKÃBƒBˆYˆ›Ý[Ù[ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ›[Ù[ÚY™\]Z\™YŸJKBƒBˆ[Ù[Ú[™›ÈHš[™Û[Ù[
[Ù[ÚY
CBˆYˆ›Ý[Ù[Ú[™›ÈÜˆ›Ý›ÛÛ
Ù]]Š[Ù[Ú[™›Ë™[˜X›Y‹˜[ÙJJNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ•[šÛ›ÝÛˆÜˆ\ØX›Y[Ù[Y‹˜ÛÙHŽˆš[˜[YÛ[Ù[ŸJKBƒBˆÈÜ™Y]ÝY™šXÚY[˜ÞHÚXÚÈ›ÜˆÙ[XÝY[Ù[Ü›ÝšY\‹ƒBˆÈÙY\\ÈÛÛœÙ\˜]]™Nˆ]X\ÝÛ™HÚ]Y\ÜØYÙHÛÜÝ]\Ý™H]˜Z[X›KƒBˆ™\]Z\™YØÜ™Y]ÈHX^
K[
RWÐÔ‘QUÐÓÔÕÔT—ÓTÑÈÜˆJJCBˆYˆØ[]Ú[ˆ[™›ÝØ[]Ú[‹œÝ\ÝÚ]
‘ÕQTÕˆŠH[™›Ý™\]Z\™WØZWØÜ™Y]ÊØ[]Ú[‹™\]Z\™YØÜ™Y]ÊNƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆ’[œÝY™šXÚY[RHÜ™Y]È‹˜ÛÙHŽˆš[œÝY™šXÚY[ØZWØÜ™Y]ÈŸJKBƒBˆÜØ]™WÜÙ\ÜÚ[Û—ÜÙ[XÝYÛ[Ù[
Ù\ÜÚ[Û—ÚY[Ù[ÚY
CBƒBˆ™\ÜÜ^[ØYHÃBˆ›ÚÈŽˆYKBˆœÙ[XÝYÛ[Ù[ÚYŽˆ[Ù[ÚYBˆœ™\]Z\™YØÜ™Y]ÈŽˆ™\]Z\™YØÜ™Y]ËBˆœ›ÝšY\ˆŽˆÙ]]Š[Ù[Ú[™›Ëœ›ÝšY\ˆ‹›Û™JKBˆCBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJ™\ÜÜ^[ØY
JCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜŒBƒBƒB\œ›Ý]J‹Ø\KØZKÜÙ\ÜÚ[ÛœËÏÙ\ÜÚ[Û—ÚYˆ‹Y]ÙÏVÈ‘SUH—JCB™Yˆ\WØZWÜÙ\ÜÚ[Û—Ù[]WØžWÚY
Ù\ÜÚ[Û—ÚY
NƒBˆˆˆ‘[]KØ\˜Ú]™HHÙ\ÜÚ[ÛˆžHQ\Ú[™ÈSUHY]ÙˆˆƒBˆØ[]Ú[ˆH™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆˆƒBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]Ú[ŠCBˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆ›Ý[™H˜[ÙCBˆ›ÜˆÈ[ˆÙ\ÜÚ[ÛœÎƒBˆYˆË™Ù]
šYŠHOHÙ\ÜÚ[Û—ÚYƒBˆÝÛ™\ˆHË™Ù]
Ø[]ŠHÜˆˆƒBˆYˆØ[]Ú[ˆ[™ÝÛ™\ˆ[™ÝÛ™\ˆOHØ[]Ú[ˆ[™›Ý
ÝÛ™\‹œÝ\ÝÚ]
‘ÕQTÕˆŠH[™Y[]KœÝ\ÝÚ]
‘ÕQTÕˆŠJNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“›Ý]]Üš^™YŸJKÃBˆÖÈ˜\˜Ú]™Y—HHYCBˆÖÈ\]YØ]—HH]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆƒBˆ›Ý[™HYCBˆœ™XZÃBƒBˆYˆ›Ý›Ý[™ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK™[]YŽˆ˜[Ù_JKŒBƒBˆØ]™WØZWÜÙ\ÜÚ[ÛœÊÙ\ÜÚ[ÛœÊCBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÈ›ÚÈŽˆYK™[]YŽˆY_JJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜBƒBƒB\œ›Ý]J‹Ø\KØZKÜÙ\ÜÚ[ÛœËÜÝ\‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØZWÜÙ\ÜÚ[Û—ÜÝ\ÝŒŠ
NƒBˆˆˆ”Ý\™]ÈÙ\ÜÚ[Ûˆ
Ý\ÜÈ›ÝØ[][™ÝY\Ý[ÙJHˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆØ[]Ú[ˆH]K™Ù]
Ø[]ŠCBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]Ú[ŠCBƒBˆ]HH
]K™Ù]
]HŠHÜˆ“™]ÈÚ]ŠKœÝš\

VÎŒLŒCBˆ[Ù[H
]K™Ù]
›[Ù[ŠHÜˆ˜]]ÈŠKœÝš\

CBƒBˆÙ\ÜÚ[ÛˆHØÜ™X]WÜÙ\ÜÚ[Û—Ü™XÛÜ™
Ù\ÜÚ[Û—Ý\OH˜Ú]‹Ø[]ZY[]K]O]]JCBˆÙ\ÜÚ[Û–È›[Ù[—HH[Ù[BˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆ›Üˆ][H[ˆÙ\ÜÚ[ÛœÎƒBˆYˆ][K™Ù]
šYŠHOHÙ\ÜÚ[Û‹™Ù]
šYŠNƒBˆ][VÈ›[Ù[—HH[Ù[Bˆœ™XZÃBˆØ]™WØZWÜÙ\ÜÚ[ÛœÊÙ\ÜÚ[ÛœÊCBƒBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÈ›ÚÈŽˆYKœÙ\ÜÚ[ÛˆŽˆÙ\ÜÚ[ÛŸJJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜBƒBƒB\œ›Ý]J‹Ø\KØÚ]ÜÙ\ÜÚ[Û‹Û™]È‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØÚ]ÜÙ\ÜÚ[Û—Û™]Ê
NƒBˆˆˆƒBˆ[X\ÈÜ˜\\ˆ3à3«3¯sâH3¬sà3ã3á3¯ÈÔÕØ\KØZKÜÙ\ÜÚ[ÛœÈ
ŒŠH3¬ó®s¬H3á3¯È3¯s«s¯ÈØÚ]RKƒBˆ3¥3¥s§H3¬sà3¬s®sá3­s«È3¯óà3âsàó­3«³à3¯óá3­HØ[]8 $È3ásà3¯óàóá3­óàs«ó­³­s®H3®³¬s®HÝY\ÝƒBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆØ[]Ú[ˆH]K™Ù]
Ø[]ŠCBˆ]HH
]K™Ù]
]HŠHÜˆ“™]ÈÚ]ŠKœÝš\

VÎŒLŒCBˆ[Ù[H
]K™Ù]
›[Ù[ŠHÜˆ˜]]ÈŠKœÝš\

CBƒBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]Ú[ŠCBˆÙ\ÜÚ[ÛˆHØÜ™X]WÜÙ\ÜÚ[Û—Ü™XÛÜ™
Ù\ÜÚ[Û—Ý\OH˜Ú]‹Ø[]ZY[]K]O]]JCBƒBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÚÏUYKÙ\ÜÚ[Û\Ù\ÜÚ[ÛŠJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜŒBƒBƒB\œ›Ý]J‹Ø\KÜÙ\ÜÚ[ÛœËØÜ™X]H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÜÙ\ÜÚ[Ûœ×ØÜ™X]J
NƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆÙ\ÜÚ[Û—Ý\HH
]K™Ù]
œÙ\ÜÚ[Û—Ý\HŠHÜˆ˜Ú]ŠKœÝš\

K›ÝÙ\Š
CBˆYˆÙ\ÜÚ[Û—Ý\H›Ý[ˆÈ˜Ú]‹˜\˜Ú]XÝ‹˜ÛÙ^‹˜Z[ˆ‹˜YZ[ˆŸNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆš[˜[YÜÙ\ÜÚ[Û—Ý\H‹˜[ÝÙYŽˆÈ˜Ú]‹˜\˜Ú]XÝ‹˜ÛÙ^‹˜Z[ˆ—_JKBƒBˆØ[]H
]K™Ù]
Ø[]ŠHÜˆ™\]Y\Ý˜ÛÛÚÚY\Ë™Ù]
—ØY™\ÜÈŠHÜˆˆŠKœÝš\

CBˆ]HH
]K™Ù]
]HŠHÜˆˆŠKœÝš\

HÜˆ›Û™CBˆÙ\ÜÚ[ÛˆHØÜ™X]WÜÙ\ÜÚ[Û—Ü™XÛÜ™
Ù\ÜÚ[Û—Ý\O\Ù\ÜÚ[Û—Ý\KØ[]]Ø[]]O]]KÙ\ÜÚ[Û—ÚYY]K™Ù]
œÙ\ÜÚ[Û—ÚYŠJCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û‹™Ù]
šYŠKBˆœÙ\ÜÚ[Û—Ý\HŽˆÙ\ÜÚ[Û‹™Ù]
œÙ\ÜÚ[Û—Ý\HŠKBˆ˜š[[™×Û[ÙWÛØÚÙYŽˆÙ\ÜÚ[Û‹™Ù]
˜š[[™×Û[ÙWÛØÚÙYŠKBˆœÙ\ÜÚ[ÛˆŽˆÙ\ÜÚ[Û‹BˆJKŒCBƒBƒB\œ›Ý]J‹Ø\KØÚ]ÜÙ\ÜÚ[Ûˆ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØÚ]ÜÙ\ÜÚ[Û—Ø[X\Ê
NƒBˆˆˆ[X\È›ÜˆÜ™X][™ÈH™]ÈÚ]Ù\ÜÚ[Ûˆ
ÛÛ\]Xš[]HÚ]Û\ˆRJKˆˆˆƒBˆ™]\›ˆ\WØÚ]ÜÙ\ÜÚ[Û—Û™]Ê
CBƒBƒB\œ›Ý]J‹Ø\KØÚ]ÜÙ\ÜÚ[Û‹ÏÙ\ÜÚ[Û—ÚYˆ‹Y]ÙÏVÈ‘ÑU‹‘SUH‹”UÒ—JCB™Yˆ\WØÚ]ÜÙ\ÜÚ[Û—ÙÙ]
Ù\ÜÚ[Û—ÚY
NƒBˆˆˆƒBˆÑUˆ3¥sà3®sàóá3às«sá³­s®HÙ\ÜÚ[Ûˆ
È3à3àsã3àóá³¬sá3¯È3®sàóá3¯óàs®s®³ã3¬sà3ã3á3¯ÈZWÛÙ™›[™WØÛÜœ\ËšœÛÛ‹ƒBˆSUNˆ\˜Ú]™\ËÙ[]\ÈHÙ\ÜÚ[Û‹ƒBˆUÒˆ™[˜[Y\ÈHÙ\ÜÚ[Û‹ƒBˆ3©óàs­óàó®s¯3¯óà3¯ó®s­s«È3­s«óá3­HØ[]3­s«óá3­HÝY\ÝÛÛÚÚYH3¬ó®s¬H3¯s¬H3á³®s®óá3às«3às­s®KƒBˆˆˆƒBˆÈ[™HSUCBˆYˆ™\]Y\Ý›Y]ÙOH‘SUHŽƒBˆ^[ØYH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆØ[]Ú[ˆH^[ØY™Ù]
Ø[]ŠHÜˆ™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆˆƒBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]Ú[ŠCBƒBˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆ›Ý[™H˜[ÙCBˆ›ÜˆÈ[ˆÙ\ÜÚ[ÛœÎƒBˆYˆË™Ù]
šYŠHOHÙ\ÜÚ[Û—ÚYƒBˆÈ™\šYžHÝÛ™\œÚ\BˆYˆË™Ù]
Ø[]ŠHOHY[]H[™›ÝË™Ù]
Ø[]‹ˆŠKœÝ\ÝÚ]
‘ÕQTÕˆŠNƒBˆYˆY[]HOHË™Ù]
Ø[]ŠNƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH“›Ý]]Üš^™YŠKÃBˆÖÈ˜\˜Ú]™Y—HHYCBˆÖÈ\]YØ]—HH]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆƒBˆ›Ý[™HYCBˆœ™XZÃBƒBˆYˆ›Ý›Ý[™ƒBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÚÏUYK[]YQ˜[ÙJJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜŒBƒBˆØ]™WØZWÜÙ\ÜÚ[ÛœÊÙ\ÜÚ[ÛœÊCBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÚÏUYK[]YUYJJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜŒBƒBˆÈ[™HUÒ
™[˜[YJCBˆYˆ™\]Y\Ý›Y]ÙOH”UÒŽƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆØ[]Ú[ˆH]K™Ù]
Ø[]ŠHÜˆ™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆˆƒBˆ™]×Ý]HH
]K™Ù]
]HŠHÜˆˆŠKœÝš\

CBƒBˆYˆ›Ý™]×Ý]NƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH“Z\ÜÚ[™È]HŠKBƒBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]Ú[ŠCBƒBˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆ›Ý[™H˜[ÙCBˆ›ÜˆÈ[ˆÙ\ÜÚ[ÛœÎƒBˆYˆË™Ù]
šYŠHOHÙ\ÜÚ[Û—ÚYƒBˆYˆË™Ù]
Ø[]ŠHOHY[]H[™›ÝË™Ù]
Ø[]‹ˆŠKœÝ\ÝÚ]
‘ÕQTÕˆŠNƒBˆYˆY[]HOHË™Ù]
Ø[]ŠNƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH“›Ý]]Üš^™YŠKÃBˆÖÈ]H—HH™]×Ý]VÎŒLŒCBˆÖÈ\]YØ]—HH]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆƒBˆ›Ý[™HYCBˆœ™XZÃBƒBˆYˆ›Ý›Ý[™ƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH”Ù\ÜÚ[Ûˆ›Ý›Ý[™ŠKBƒBˆØ]™WØZWÜÙ\ÜÚ[ÛœÊÙ\ÜÚ[ÛœÊCBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÚÏUYJJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜŒBˆØ[]Ú[ˆH
™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

CBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]Ú[ŠCBƒBˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆÙ\ÜÚ[ÛˆH›Û™CBˆ›ÜˆÈ[ˆÙ\ÜÚ[ÛœÎƒBˆYˆË™Ù]
šYŠHOHÙ\ÜÚ[Û—ÚY[™Ë™Ù]
Ø[]ŠHOHY[]H[™›ÝË™Ù]
˜\˜Ú]™YŠNƒBˆÙ\ÜÚ[ÛˆHÃBˆœ™XZÃBˆYˆ›ÝÙ\ÜÚ[ÛŽƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHœÙ\ÜÚ[Ûˆ›Ý›Ý[™ŠKBƒBˆÛ›Ü›X[^™WÜÙ\ÜÚ[Û—ÜÙ[XÝYÛ[Ù[
Ù\ÜÚ[ÛŠCBƒBˆÛÜœ\ÈHÛØYÛÙ™›[™WØÛÜœ\×Ù[šY\Ê
CBˆ\ÝÜžHH×CBˆ›Üˆ[žH[ˆÛÜœ\ÎƒBˆYˆ
[žK™Ù]
Ø[]ŠHÜˆY[]JHOHY[]NƒBˆÛÛ[YCBˆYˆ
[žK™Ù]
œÙ\ÜÚ[Û—ÚYŠHÜˆ™Y˜][ŠHOHÙ\ÜÚ[Û—ÚYƒBˆÛÛ[YCBˆH[žK™Ù]
œ›Û\ŠHÜˆˆƒBˆˆH[žK™Ù]
œ™\ÜÛœÙHŠHÜˆˆƒBˆYˆƒBˆ\ÝÜžK˜\[™
Èœ›ÛHŽˆ\Ù\ˆ‹˜ÛÛ[ŽˆJCBˆYˆŽƒBˆ\ÝÜžK˜\[™
Èœ›ÛHŽˆ˜\ÜÚ\Ý[‹˜ÛÛ[ŽˆŸJCBƒBˆ\ÝÜžHH\ÝÜžVËM—CBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÚÏUYKÙ\ÜÚ[Û\Ù\ÜÚ[Û‹Y\ÜØYÙ\ÏZ\ÝÜžJJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜŒBƒBƒB\œ›Ý]J‹Ø\KØÚ]ÜÙ\ÜÚ[ÛœÈ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØÚ]ÜÙ\ÜÚ[Ûœ×Û\Ý

NƒBˆˆˆƒBˆ3¦ó«óàóá3¬HÙ\ÜÚ[ÛœÈ3¬ó®s¬H3á3¯ÈØÚ]RH
Ø[]3«ˆÝY\Ý
KƒBˆˆˆƒBˆØ[]Ú[ˆH
™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

CBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]Ú[ŠCBƒBˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆÈ[˜ÛYH›ÝÚ][™\˜Ú]XÝÙ\ÜÚ[ÛœÈÛÈ\˜Ú]XÝ›Ú™XÝÃBˆÈ\X\ˆ[ˆHÚ]RH›ÜˆÛÛ[YY]™[ÜY[
\˜Ú]XÝ8¡¤ˆÚ]›ÝÊCBˆ[ÝÙYÝ\\ÈHÈ˜Ú]‹˜\˜Ú]XÝ‹™HŸCBˆÝ]H×CBˆ›ÜˆÈ[ˆÙ\ÜÚ[ÛœÎƒBˆYˆË™Ù]
Ø[]ŠHOHY[]HÜˆË™Ù]
˜\˜Ú]™YŠNƒBˆÛÛ[YCBˆÝ\HHË™Ù]
œÙ\ÜÚ[Û—Ý\HŠHÜˆ
Ë™Ù]
›Y]HŠHÜˆßJK™Ù]
œÙ\ÜÚ[Û—Ý\HŠHÜˆ˜Ú]ƒBˆYˆÝ\H›Ý[ˆ[ÝÙYÝ\\ÎƒBˆÛÛ[YCBˆÝ]˜\[™
ÊCBƒBˆÝ]œÛÜ
Ù^O[[X™HÎˆË™Ù]
\]YØ]ŠHÜˆË™Ù]
˜Ü™X]YØ]ŠHÜˆˆ‹™]™\œÙOUYJCBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÚÏUYKÙ\ÜÚ[ÛœÏ[Ý]
JCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜŒBƒBƒBˆÈ“ÕNˆ\XØ]H›Ý]H™[[Ý™YHØ\KØZKÜÙ\ÜÚ[ÛœËÜ™[˜[YH\È[™XYHYš[™Y][™HŽNLÍCBˆÈHš[X\žH[™\ˆ
\WØZWÜÙ\ÜÚ[Û—Ü™[˜[YJHÝ\ÜÈ›ÝØ\KØZWÜÙ\ÜÚ[ÛœËÜ™[˜[YH[™Ø\KØZKÜÙ\ÜÚ[ÛœËÜ™[˜[YCB™Yˆ\WØZWÜÙ\ÜÚ[Û—Ü™[˜[YWÝŒ—ÕS•TÑQ

NƒBˆˆˆ”™[˜[YHHÙ\ÜÚ[ÛˆHTÐP“Qˆ\XØ]H›Ý]HÛÝ[Ø]\ÙH\ÜÙ\[Û‘\œ›ÜˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆÙ\ÜÚ[Û—ÚYH]K™Ù]
šYŠHÜˆ]K™Ù]
œÙ\ÜÚ[Û—ÚYŠCBˆ™]×Ý]HH
]K™Ù]
]HŠHÜˆˆŠKœÝš\

CBˆØ[]H]K™Ù]
Ø[]ŠHÜˆ™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆˆƒBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]
CBƒBˆYˆ›ÝÙ\ÜÚ[Û—ÚYÜˆ›Ý™]×Ý]NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“Z\ÜÚ[™ÈYÜˆ]HŸJKBƒBˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆ›Ý[™H˜[ÙCBˆ\]YÜÙ\ÜÚ[ÛˆH›Û™CBˆ›ÜˆÈ[ˆÙ\ÜÚ[ÛœÎƒBˆYˆË™Ù]
šYŠHOHÙ\ÜÚ[Û—ÚYƒBˆÝÛ™\ˆHË™Ù]
Ø[]ŠHÜˆˆƒBˆYˆØ[][™ÝÛ™\ˆ[™ÝÛ™\ˆOHØ[][™›Ý
ÝÛ™\‹œÝ\ÝÚ]
‘ÕQTÕˆŠH[™Y[]KœÝ\ÝÚ]
‘ÕQTÕˆŠJNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“›Ý]]Üš^™YŸJKÃBƒBˆÖÈ]H—HH™]×Ý]VÎŒLŒCBˆÖÈ\]YØ]—HH]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆƒBˆ›Ý[™HYCBˆ\]YÜÙ\ÜÚ[ÛˆHÃBˆœ™XZÃBˆBˆYˆ›Ý›Ý[™ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ”Ù\ÜÚ[Ûˆ›Ý›Ý[™ŸJKBˆBˆØ]™WØZWÜÙ\ÜÚ[ÛœÊÙ\ÜÚ[ÛœÊCBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÈ›ÚÈŽˆYKœÙ\ÜÚ[ÛˆŽˆ\]YÜÙ\ÜÚ[ÛŸJJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜBƒBƒB\œ›Ý]J‹Ø\KØZKÜÙ\ÜÚ[ÛœËÙ[]H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØZWÜÙ\ÜÚ[Û—Ù[]WÝŒŠ
NƒBˆˆˆ‘[]KØ\˜Ú]™HHÙ\ÜÚ[ÛˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆÙ\ÜÚ[Û—ÚYH]K™Ù]
šYŠHÜˆ]K™Ù]
œÙ\ÜÚ[Û—ÚYŠCBˆØ[]H]K™Ù]
Ø[]ŠHÜˆ™\]Y\Ý˜\™ÜË™Ù]
Ø[]ŠHÜˆˆƒBˆY[]KÝY\ÝÚYHØÝ\œ™[ØXÝÜ—ÚY
Ø[]
CBƒBˆYˆ›ÝÙ\ÜÚ[Û—ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“Z\ÜÚ[™ÈYŸJKBƒBˆ\™ÙHH›ÛÛ
]K™Ù]
œ\™ÙHŠJCBƒBˆÙ\ÜÚ[ÛœÈHØYØZWÜÙ\ÜÚ[ÛœÊ
CBˆ›Ý[™H˜[ÙCBˆ[]YÜÙ\ÜÚ[ÛˆH›Û™CBƒBˆ›ÜˆYÈ[ˆ[[Y\˜]J\Ý
Ù\ÜÚ[ÛœÊJNƒBˆYˆË™Ù]
šYŠHOHÙ\ÜÚ[Û—ÚYƒBˆÈÜ[Û˜[ˆ™\šYžHÝÛ™\œÚ\BˆÝÛ™\ˆHË™Ù]
Ø[]ŠHÜˆˆƒBˆYˆØ[][™ÝÛ™\ˆ[™ÝÛ™\ˆOHØ[][™›Ý
ÝÛ™\‹œÝ\ÝÚ]
‘ÕQTÕˆŠH[™Y[]KœÝ\ÝÚ]
‘ÕQTÕˆŠJNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“›Ý]]Üš^™YŸJKÃBƒBˆYˆ\™ÙNƒBˆÙ\ÜÚ[ÛœËœÜ
Y
CBˆ™[[Ý™WÜÙ\ÜÚ[Û—Ùœ›ÛWÚ[™^
Ù\ÜÚ[Û—ÚYØ[]]Ø[]
CBˆžNƒBˆÜËœ™[[Ý™JÜÙ\ÜÚ[Û—ÛY\ÜØYÙ\×Ü]
Ù\ÜÚ[Û—ÚY
JCBˆ^Ù\^Ù\[ÛŽƒBˆ\ÜÃBˆ[]YÜÙ\ÜÚ[ÛˆHÈšYŽˆÙ\ÜÚ[Û—ÚYœ\™ÙYŽˆY_CBˆ[ÙNƒBˆÖÈ˜\˜Ú]™Y—HHYCBˆÖÈ\]YØ]—HH]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆƒBˆ[]YÜÙ\ÜÚ[ÛˆHÃBˆ›Ý[™HYCBˆœ™XZÃBƒBˆYˆ›Ý›Ý[™ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK™[]YŽˆ˜[Ù_JCBƒBˆØ]™WØZWÜÙ\ÜÚ[ÛœÊÙ\ÜÚ[ÛœÊCBˆ™\ÜHXZÙWÜ™\ÜÛœÙJœÛÛšYžJÈ›ÚÈŽˆYK™[]YŽˆYKœÙ\ÜÚ[ÛˆŽˆ[]YÜÙ\ÜÚ[ÛŸJJCBˆYˆÝY\ÝÚYƒBˆ™\ÜœÙ]ØÛÛÚÚYJÕQTÕÐÓÓÒÒQWÓSQKÝY\ÝÚYX^ØYÙOQÕQTÕÕÔÑPÓÓ‘ËÛ›OUYKØ[Y\Ú]OH“^ŠCBˆ™]\›ˆ™\ÜBƒBƒBˆÈYš[H\ØY[™Ú[BˆÈYØ\KØZKØÚ]\È[X\ÈÈØ\KØÚ]
›Üˆ˜XÚÝØ\™ÛÛ\]Xš[]JCB\œ›Ý]J‹Ø\KØZKÜ›ÝšY\œËØÚ]‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØZWÜ›ÝšY\—ØÚ]

NƒBˆÈ‹LNŽˆ[™›Ü˜ÙH“Ó“Ô×ÐRWÓSÑHHÛÜšÙ\ˆ›Ù\ÈÛ‰ÝÙ\™H\Ù\‹Y˜XÚ[™ÈRCBˆYˆ“Ó“Ô×ÐRWÓSÑHOHÛÜšÙ\ˆŽƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆRHÚ]\È\ØX›YÛˆÛÜšÙ\ˆ›Ù\È‹Bˆ›Y\ÜØYÙHŽˆ•\È›ÙH\ÈÛÛ™šYÝ\™Y›Üˆ˜XÚÙÜ›Ý[™\ÚÜÈÛ›KˆX\ÙH\ÙHHX\Ý\ˆ›ÙKˆƒBˆJKÃBƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆY\ÜØYÙ\ÈH]K™Ù]
›Y\ÜØYÙ\ÈŠHÜˆ×CBˆ›Û\H
]K™Ù]
œ›Û\ŠHÜˆ]K™Ù]
›Y\ÜØYÙHŠHÜˆˆŠKœÝš\

CBˆYˆ›Û\[™›ÝY\ÜØYÙ\ÎƒBˆY\ÜØYÙ\ÈHÞÈœ›ÛHŽˆ\Ù\ˆ‹˜ÛÛ[Žˆ›Û\WCBˆYˆ›Ý\Ú[œÝ[˜ÙJY\ÜØYÙ\Ë\Ý
HÜˆ›ÝY\ÜØYÙ\ÎƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ›Y\ÜØYÙ\È™\]Z\™YŸJKBƒBˆ[Ù[H
]K™Ù]
›[Ù[ÚYŠHÜˆ]K™Ù]
›[Ù[ŠHÜˆ]K™Ù]
›[Ù[ÚÙ^HŠHÜˆ›Û™JHÜˆ˜]]ÈƒBˆX^ÝÚÙ[œÈH[
]K™Ù]
›X^ÝÚÙ[œÈŠHÜˆL
CBˆ[\\˜]\™HH›Ø]
]K™Ù]
[\\˜]\™HŠHÜˆŠCBˆÙ\ÜÚ[Û—ÚYH]K™Ù]
œÙ\ÜÚ[Û—ÚYŠCBƒBˆ™\ÛÛ™YÛ[Ù[HÜ™\ÛÛ™WÛ[Ù[
[Ù[
CBˆYˆ›Ý™\ÛÛ™YÛ[Ù[ƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆ•[šÛ›ÝÛˆÜˆ\ØX›Y[Ù[YŸJKBƒBˆÈ’VPNˆ›ØÙ\ÜÈš[H]XÚY[È[™[˜ÛYH[ˆÛÛ^Bˆ]XÚY[ÈH]K™Ù]
˜]XÚY[È‹×JCBˆš[WØÛÛ^ÈH×CBˆYˆ]XÚY[ÎƒBˆZWÙš[\×Ù\ˆHÜËœ]š›Ú[ŠUWÑT‹˜ZWÙš[\ÈŠCBˆÜË›XZÙY\œÊZWÙš[\×Ù\‹^\ÝÛÚÏUYJCBˆ›Üˆš[WÚY[ˆ]XÚY[ÎƒBˆš[WÜ]HÜËœ]š›Ú[ŠZWÙš[\×Ù\‹š[WÚY
CBˆYˆÜËœ]™^\ÝÊš[WÜ]
NƒBˆžNƒBˆÈžHÈ™XY\È^BˆÚ]Ü[Šš[WÜ]	Ü‰Ë[˜ÛÙ[™ÏIÝ]‹N	Ë\œ›ÜœÏIÚYÛ›Ü™IÊH\ÈŽƒBˆÛÛ[H‹œ™XY
L
HÈ[Z]ÈLÐˆ\ˆš[CBˆš[WØÛÛ^Ë˜\[™
ˆ–ÐUPÒQ’SNˆÙš[WÚYWWžØÛÛ[W–ËÑ’SWHŠCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹Ø\›š[™Êˆ‘˜Z[YÈ™XYš[HÙš[WÚYNˆÙ_HŠCBˆš[WØÛÛ^Ë˜\[™
ˆ–ÐUPÒQ’SNˆÙš[WÚYWH
š[˜\žHÜˆ[œ™XYX›JHŠCBƒBˆÈ™\[™š[HÛÛ^ÈÈH\Ù\‰ÜÈY\ÜØYÙCBˆYˆš[WØÛÛ^È[™Y\ÜØYÙ\ÎƒBˆ\ÝÝ\Ù\—Û\ÙÈHY\ÜØYÙ\ÖËLWCBˆYˆ\ÝÝ\Ù\—Û\ÙË™Ù]
œ›ÛHŠHOH\Ù\ˆŽƒBˆš[WØÛÛ^ÜÝˆH——ˆ‹š›Ú[Šš[WØÛÛ^ÊCBˆ\ÝÝ\Ù\—Û\ÙÖÈ˜ÛÛ[—HHš[WØÛÛ^ÜÝˆ
È——ˆˆ
È\ÝÝ\Ù\—Û\ÙÖÈ˜ÛÛ[—CBƒBˆÈ’VPNˆØ]™H\Ù\ˆY\ÜØYÙHÈÙ\ÜÚ[ÛˆÚ]›Ü\ˆQ[™Y\XØ][ÛƒBˆYˆÙ\ÜÚ[Û—ÚY[™Y\ÜØYÙ\ÎƒBˆ^\Ý[™×ÛY\ÜØYÙ\ÈHØYÜÙ\ÜÚ[Û—ÛY\ÜØYÙ\ÊÙ\ÜÚ[Û—ÚY
CBˆ\ÝÛ\ÙÈHY\ÜØYÙ\ÖËLWHÈ\ÝY\ÜØYÙHÚÝ[™H\Ù\ˆY\ÜØYÙCBƒBˆÈYY]Y]HYˆZ\ÜÚ[™ÃBˆYˆ[Y\Ý[\ˆ›Ý[ˆ\ÝÛ\ÙÎƒBˆ\ÝÛ\ÙÖÈ[Y\Ý[\—HH]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆƒBˆYˆ›\Ù×ÚYˆ›Ý[ˆ\ÝÛ\ÙÎƒBˆ\ÝÛ\ÙÖÈ›\Ù×ÚY—HHˆ›\Ù×ÞÚ[
[YK[YJ
JŒL
_WÞÜÙXÜ™]ËÚÙ[—Ú^

_HƒBƒBˆÈY\XØ]HžH\Ù×ÚY
Yˆ^\ÝÊHÜˆžHÛÛ[
Ü›ÛJÝ[Y\Ý[\Bˆ\×Ù\XØ]HH˜[ÙCBˆYˆ\ÝÛ\ÙË™Ù]
›\Ù×ÚYŠNƒBˆ\×Ù\XØ]HH[žJK™Ù]
›\Ù×ÚYŠHOH\ÝÛ\ÙË™Ù]
›\Ù×ÚYŠH›ÜˆH[ˆ^\Ý[™×ÛY\ÜØYÙ\ÊCBˆ[ÙNƒBˆÈ˜[˜XÚÎˆÚXÚÈÛÛ[
Ü›ÛHÛ›H›ÜˆY\ÜØYÙ\Èœ›ÛHØ[YHÙXÛÛ™Bˆ\×Ù\XØ]HH[žJBˆK™Ù]
˜ÛÛ[ŠHOH\ÝÛ\ÙË™Ù]
˜ÛÛ[ŠH[™BˆK™Ù]
œ›ÛHŠHOH\ÝÛ\ÙË™Ù]
œ›ÛHŠH[™BˆK™Ù]
[Y\Ý[\‹ˆŠVÎŒNWHOH\ÝÛ\ÙË™Ù]
[Y\Ý[\‹ˆŠVÎŒNWHÈØ[YHÙXÛÛ™Bˆ›ÜˆH[ˆ^\Ý[™×ÛY\ÜØYÙ\ÃBˆ
CBƒBˆYˆ›Ý\×Ù\XØ]NƒBˆ^\Ý[™×ÛY\ÜØYÙ\Ë˜\[™
\ÝÛ\ÙÊCBˆØ]™WÜÙ\ÜÚ[Û—ÛY\ÜØYÙ\ÊÙ\ÜÚ[Û—ÚY^\Ý[™×ÛY\ÜØYÙ\ÊCBˆ\›ÙÙÙ\‹™XYÊˆ”Ø]™Y\Ù\ˆY\ÜØYÙHÈÙ\ÜÚ[ÛˆÜÙ\ÜÚ[Û—ÚYNˆÛ\ÝÛ\ÙË™Ù]
	Û\Ù×ÚY	Ê_HŠCBƒBˆžNƒBˆ™\Ý[HØ[ÛJBˆ™\ÛÛ™YÛ[Ù[šYBˆY\ÜØYÙ\ËBˆÞ\Ý[WÜ›Û\J]K™Ù]
œÞ\Ý[WÜ›Û\ŠHÜˆ›Û™JKBˆ[\\˜]\™O][\\˜]\™KBˆX^ÝÚÙ[œÏ[X^ÝÚÙ[œËBˆÙ\ÜÚ[Û—ÚY\Ù\ÜÚ[Û—ÚYBˆØ[]Y]K™Ù]
Ø[]ŠKBˆY™šXÝ[OY]K™Ù]
™Y™šXÝ[HŠKBˆ›ØÚ×Ú\ÚY]K™Ù]
˜›ØÚ×Ú\ÚŠKBˆ
CBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆ\›ÙÙÙ\‹™^Ù\[ÛŠRH›ÝšY\ˆÚ]˜Z[YŠCBˆ™]\›ˆ
BˆœÛÛšYžJBˆÃBˆœ™\ÜÛœÙHŽˆ”]X[[HÛÜ™H[\›˜[\œ›Üˆ‹BˆœÝ]\ÈŽˆš[\›˜[Ù\œ›Üˆ‹Bˆ™\œ›ÜˆŽˆÝŠ^ÊKBˆCBˆ
KBˆLBˆ
CBƒBˆÈ’VLŽˆØ]™H\ÜÚ\Ý[™\ÜÛœÙHÈÙ\ÜÚ[ÛˆÚ]›Ü\ˆQ[™Y\XØ][ÛƒBˆYˆÙ\ÜÚ[Û—ÚY[™™\Ý[™Ù]
›Y\ÜØYÙHŠNƒBˆ^\Ý[™×ÛY\ÜØYÙ\ÈHØYÜÙ\ÜÚ[Û—ÛY\ÜØYÙ\ÊÙ\ÜÚ[Û—ÚY
CBˆ\ÜÚ\Ý[Û\ÙÈHÃBˆœ›ÛHŽˆ˜\ÜÚ\Ý[‹Bˆ˜ÛÛ[Žˆ™\Ý[™Ù]
›Y\ÜØYÙHŠKBˆ›[Ù[Žˆ™\Ý[™Ù]
›[Ù[‹[Ù[
KBˆ[Y\Ý[\Žˆ]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆ‹Bˆ›\Ù×ÚYŽˆˆ›\Ù×ÞÚ[
[YK[YJ
JŒL
_WÞÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆCBƒBˆÈY\XØ]HžH\Ù×ÚYÜˆÛÛ[
Ü›ÛJÝ[Y\Ý[\Bˆ\×Ù\XØ]HH˜[ÙCBˆYˆ\ÜÚ\Ý[Û\ÙË™Ù]
›\Ù×ÚYŠNƒBˆ\×Ù\XØ]HH[žJK™Ù]
›\Ù×ÚYŠHOH\ÜÚ\Ý[Û\ÙË™Ù]
›\Ù×ÚYŠH›ÜˆH[ˆ^\Ý[™×ÛY\ÜØYÙ\ÊCBˆYˆ›Ý\×Ù\XØ]NƒBˆÈ˜[˜XÚÎˆÚXÚÈÛÛ[
Ü›ÛHœ›ÛHØ[YHÙXÛÛ™Bˆ\×Ù\XØ]HH[žJBˆK™Ù]
˜ÛÛ[ŠHOH\ÜÚ\Ý[Û\ÙË™Ù]
˜ÛÛ[ŠH[™BˆK™Ù]
œ›ÛHŠHOH\ÜÚ\Ý[Û\ÙË™Ù]
œ›ÛHŠH[™BˆK™Ù]
[Y\Ý[\‹ˆŠVÎŒNWHOH\ÜÚ\Ý[Û\ÙË™Ù]
[Y\Ý[\‹ˆŠVÎŒNWCBˆ›ÜˆH[ˆ^\Ý[™×ÛY\ÜØYÙ\ÃBˆ
CBƒBˆYˆ›Ý\×Ù\XØ]NƒBˆ^\Ý[™×ÛY\ÜØYÙ\Ë˜\[™
\ÜÚ\Ý[Û\ÙÊCBˆØ]™WÜÙ\ÜÚ[Û—ÛY\ÜØYÙ\ÊÙ\ÜÚ[Û—ÚY^\Ý[™×ÛY\ÜØYÙ\ÊCBˆ\›ÙÙÙ\‹™XYÊˆ”Ø]™Y\ÜÚ\Ý[Y\ÜØYÙHÈÙ\ÜÚ[ÛˆÜÙ\ÜÚ[Û—ÚYNˆØ\ÜÚ\Ý[Û\ÙË™Ù]
	Û\Ù×ÚY	Ê_HŠCBƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK
Šœ™\Ý[JCBƒBƒBƒBƒBˆÈRHØ[][™Ú[H™]\›œÈÝ\œ™[ÛÛ›™XÝYØ[][™›ÃB\œ›Ý]J‹Ø\KØZKÝØ[]‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÝØ[]

NƒBˆˆˆ”™]\›ˆØ[][™›Ü›X][Ûˆ›ÜˆRHÚ][\™˜XÙHˆˆƒBˆ—ÝØ[]H™\]Y\Ý˜ÛÛÚÚY\Ë™Ù]
—ØY™\ÜÈŠHÜˆˆƒBƒBˆYˆ›Ý—ÝØ[]ƒBˆ™]\›ˆœÛÛšYžJÃBˆ˜ÛÛ›™XÝYŽˆ˜[ÙKBˆØ[]Žˆ›Û™KBˆ˜˜[[˜ÙHŽˆBˆ›Y\ÜØYÙHŽˆ“›ÈØ[]ÛÛ›™XÝYƒBˆJCBƒBˆÈÙ]Ø[]˜[[˜ÙHœ›ÛHYÙ\ƒBˆYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆ˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
—ÝØ[]Œ
JCBƒBˆÈÙ]YÙH[™›ÈYˆ]˜Z[X›CBˆYÙ\ÈHØYÚœÛÛŠQÑWÐÒRS‹×JCBˆYÙHH™^

›Üˆ[ˆYÙ\ÈYˆ™Ù]
—ØY™\ÜÈŠHOH—ÝØ[]
K›Û™JCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ˜ÛÛ›™XÝYŽˆYKBˆØ[]Žˆ—ÝØ[]Bˆ˜˜[[˜ÙHŽˆ›Ý[™
˜[[˜ÙKŠKBˆš\×ÜYÙHŽˆYÙH\È›Ý›Û™KBˆœYÙWÙ]HŽˆYÙK™Ù]
[Y\Ý[\ŠHYˆYÙH[ÙH›Û™CBˆJCBƒBƒBˆÈRH[[Y]žH[™Ú[H™]\›œÈ™]ÛÜšÈÝ]\ÝXÜÈ›ÜˆRH[\™˜XÙCB\œ›Ý]J‹Ø\KØZKÝ[[Y]žH‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÝ[[Y]žJ
NƒBˆˆˆ”™]\›ˆ™]ÛÜšÈ[[Y]žH›ÜˆRHÚ][\™˜XÙHˆˆƒBˆžNƒBˆÈÙ]Ø[]œ›ÛHÛÛÚÚYHÈÚXÚÈRHÜ™Y]ÃBˆ—ÝØ[]H™\]Y\Ý˜ÛÛÚÚY\Ë™Ù]
—ØY™\ÜÈŠHÜˆˆƒBˆZWØÜ™Y]ÈHBˆYˆ—ÝØ[]ƒBˆÜ™Y]×ÛX\HØYØZWØÜ™Y]Ê
CBˆžNƒBˆZWØÜ™Y]ÈH[
Ü™Y]×ÛX\™Ù]
—ÝØ[]
HÜˆ
CBˆ^Ù\
\Q\œ›Ü‹˜[YQ\œ›ÜŠNƒBˆZWØÜ™Y]ÈHBƒBˆÈÙ]™]ÛÜšÈÝ]ÃBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆY[\ÛÛÙ]HHØYÚœÛÛŠQSTÓÓÑ’SK×JCBˆ[™[™×ÝÈH[ŠY[\ÛÛÙ]JCBƒBˆÈØ[Ý[]HY™šXÝ[H[™\Ú˜]H
Ø[YHÙÚXÈ\ÈØ\KÛ™]ÛÜš×Û]™JCBˆ›ØÚÜÈHÚZ[ƒBˆ\™Ù]HÙ]ÛZ[š[™×Ý\™Ù]

CBˆY™šXÝ[HH[
S’UPSÕT‘ÑUËÈ\™Ù]
CBˆ\Ú˜]HHBƒBˆÈØ[Ý[]H\Ú˜]Hœ›ÛH™XÙ[›ØÚÜÃBˆYˆ[Š›ØÚÜÊHHLƒBˆZ[H›ØÚÜÖËLL—CBˆžNƒBˆœ›ÛH]][YH[\Ü]][YCBˆÙ›]H‰VKI[KIY	R‰SN‰TÈUÈƒBˆH]][YKœÝœ[YJZ[ÌVÈ[Y\Ý[\—KÙ›]
K[Y\Ý[\

CBˆHH]][YKœÝœ[YJZ[ËLWVÈ[Y\Ý[\—KÙ›]
K[Y\Ý[\

CBˆ]™×Ý[YHH
HH
HÈX^
K
[ŠZ[
HHJJCBˆYˆ]™×Ý[YH[™]™×Ý[YHˆƒBˆ\Ú˜]HH[
Y™šXÝ[H
ˆ
ŠŠŒÌŠHÈ]™×Ý[YJCBˆ^Ù\^Ù\[ÛŽƒBˆ\Ú˜]HHBƒBˆ™]\›ˆœÛÛšYžJÃBˆš\Ú˜]HŽˆ\Ú˜]KBˆœ[™[™×ÝÈŽˆ[™[™×ÝËBˆ™Y™šXÝ[HŽˆY™šXÝ[KBˆ˜ZWØÜ™Y]ÈŽˆZWØÜ™Y]ÃBˆJCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÝŠJ_JKLBƒBƒB\œ›Ý]J‹Ø\KØZKÜ›ÝšY\œËÚX[‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÜ›ÝšY\œ×ÚX[

NƒBˆ›ÝšY\œÈHÈ›Ü[˜ZHŽˆ™\œ›Üˆ‹˜[›ÜXÈŽˆ™\œ›Üˆ‹™ÛÛÙÛHŽˆ™\œ›ÜˆŸCBˆ›Üˆ˜[YH[ˆ›ÝšY\œËšÙ^\Ê
NƒBˆ›ÝšY\œÖÛ˜[YWHHØÚXÚ×Ü›ÝšY\—ÚX[
˜[YJCBˆ™]\›ˆœÛÛšYžJ›ÝšY\œÊCBƒBƒB™YˆÙÙ]Ù˜[˜XÚ×Û[Ù[Ê
NƒBˆˆˆ”™]\›ˆZ[š[X[Ý\˜]Y[Ù[\Ý›ÜˆYÜ˜YY[ÙKˆˆˆƒBˆžNƒBˆœ›ÛHZWÛ[Ù[×ØÛÛ™šYÈ[\ÜÕTUQÓSÑSÃBˆ˜[˜XÚÈH×CBˆ›Üˆ›ÝšY\‹]H[ˆÕTUQÓSÑSËš][\Ê
NƒBˆ›Üˆ[Ù[[ˆ]K™Ù]
›[Ù[È‹×JNƒBˆ˜[˜XÚË˜\[™
ÃBˆšYŽˆ[Ù[ÈšY—KBˆœ›ÝšY\ˆŽˆ›ÝšY\‹Bˆ›X™[Žˆ[Ù[™Ù]
›X™[‹[Ù[ÈšY—JKBˆ™\Ü^WÛ˜[YHŽˆ[Ù[™Ù]
›X™[‹[Ù[ÈšY—JKBˆ™[˜X›YŽˆ˜[ÙKÈX\šÈ\È\ØX›Y[ˆYÜ˜YY[ÙCBˆ™YÜ˜YYŽˆYKBˆY\ˆŽˆ™˜[˜XÚÈ‹Bˆ™Y˜][Žˆ[Ù[™Ù]
™Y˜][‹˜[ÙJKBˆœÝ]ÈŽˆÈÝ[ØØ[ÈŽˆ˜]™×Û][˜ÞWÛ\ÈŽˆŒCBˆJCBˆ™]\›ˆ˜[˜XÚÃBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈØY˜[˜XÚÈ[Ù[ÎˆÙ_HŠCBˆ™]\›ˆÞÃBˆšYŽˆ˜]]È‹Bˆœ›ÝšY\ˆŽˆ›Û›ÜÈ‹Bˆ›X™[ŽˆUUÈ
[Y\™Ù[˜ÞH˜[˜XÚÊH‹Bˆ™\Ü^WÛ˜[YHŽˆUUÈ
[Y\™Ù[˜ÞH˜[˜XÚÊH‹Bˆ™[˜X›YŽˆYKBˆ™YÜ˜YYŽˆYKBˆY\ˆŽˆ™[Y\™Ù[˜ÞH‹Bˆ™Y˜][ŽˆYKBˆœÝ]ÈŽˆÈÝ[ØØ[ÈŽˆ˜]™×Û][˜ÞWÛ\ÈŽˆŒCBˆWCBƒBƒB\œ›Ý]J‹Ø\KØZWÛ[Ù[È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÛ[Ù[Ê
NƒBƒBˆˆˆƒBˆ3¥sà3®sàóá3às«sá³­s®H3­s¯s¯óà3¯ó®s­ó¯3«s¯s­È3®ó«óàóá3¬H3¯3¯ó¯sá3«s®óâs¯H3¬ó®s¬H3á3¯È›Û›ÜÈ]X[[HRKƒBˆ3©óàs­óàó®s¯3¯óà3¯ó®s­s«È3á3¯ÈRWÓSÑSÔ‘QÒTÕ–H3®³¬s®H3á3¬HÝ]È3¬sà3ã3á3¯ÈRH[\˜XÝ[ÛˆYÙ\‹ƒBˆ3¥3­s¯H3àó®³«3­s®H3¬s¯H3®³«3à3¯ó®s¯óàˆ›ÝšY\ˆ3­3­s¯H3«sáó­s®HTHÙ^H8 $È3¬sà3®ó«3á3¯ó¯H3¯3¬sàs®³«3às­s®H3âsàˆ\ØX›YƒBˆ‘U‘Tˆ™]\›œÈLH[Ø^\È™]\›œÈŒÚ]YÜ˜YY[ÙH˜[˜XÚÈYˆ™YYYƒBˆˆˆƒBˆÈ8¥ 8¥ 8¥ ›ÞH[ÙNˆZKXÛÜ™H›ÜØ\™È[Ù[Ø][ÙÈÈXY\‹ÛX\Ý\ˆ8¥ 8¥ 8¥ BˆYˆÚ\×Ü›ÞWÛ[ÙWÙ[˜X›Y

NƒBˆ˜\ÙWÝ\›HØZWÜ›ÞWØ˜\ÙWÝ\›

CBˆYˆ˜\ÙWÝ\›ƒBˆ\™Ù]H˜\ÙWÝ\›œœÝš\
‹ÈŠH
È‹Ø\KØZWÛ[Ù[ÈƒBˆžNƒBˆ™\ÜH™\]Y\ÝË™Ù]
\™Ù]\˜[\Ï^ÚÎˆˆ›ÜˆËˆ[ˆ™\]Y\Ý˜\™ÜËš][\Ê
_K[Y[Ý]LÌ
CBˆÙÙÙ\‹š[™›Ê–ÐRWÔ“ÖWH›ÜØ\™[™È	\ÈÈ	\È
[ÙOI\ÊH‹‹Ø\KØZWÛ[Ù[È‹˜\ÙWÝ\›“Ó“Ô×ÐRWÓSÑJCBˆ™]\›ˆ™\ÜÛœÙJ™\Ü˜ÛÛ[Ý]\Ï\™\ÜœÝ]\×ØÛÙKZ[Y]\OH˜\XØ][Û‹ÚœÛÛˆŠCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆÙÙÙ\‹™\œ›ÜŠ–ÐRWÔ“ÖWH\Ý™X[H	\È[œ™XXÚX›Nˆ	\È‹\™Ù]^ÊCBˆ™]\›ˆœÛÛšYžJÃBˆ›[Ù[ÈŽˆÞÈšYŽˆ˜]]È‹›X™[Žˆ]]È
›Û›ÜÈÚÛÜÙ\ÊH‹œ›ÝšY\ˆŽˆœÞ\Ý[H‹™[˜X›YŽˆYK™YÜ˜YYŽˆY_WKBˆ™Y˜][Û[Ù[ÚYŽˆ˜]]È‹Bˆ™\œ›ÜˆŽˆ\Ý™X[WÝ[œ™XXÚX›H‹Bˆ›Y\ÜØYÙHŽˆ”]X[[HÛÜ™HØ[››Ý™XXÚXY\ˆ›ÙHšYÚ›ÝËˆ‹BˆJKLƒBƒBˆÈ8¥ 8¥ 8¥ ØØ[RH[™[™È
˜[˜XÚÈÜˆÚ[ˆ\×ØZWØÛÜ™JH8¥ 8¥ 8¥ BˆžNƒBˆØ\WÙ[—Ù›YÜÊÙ]Ü›ÝšY\—ÜÝ]\Ê
JCBˆ[Ù[ÈHØZ[ØZWÛ[Ù[ØØ][ÙÊ
CBˆ›ÜˆH[ˆ[Ù[ÎƒBˆKœÙ]Y˜][
›X™[‹K™Ù]
™\Ü^WÛ˜[YHŠHÜˆK™Ù]
šYŠJCBƒBˆ^[ØYHÃBˆ›[Ù[ÈŽˆ[Ù[ËBˆ™Y˜][Û[Ù[ÚYŽˆÙY˜][Û[Ù[ÚY

HÜˆ˜]]È‹Bˆ™[™Ú[™HŽˆ™Û›ÚH‹Bˆ›[ÙHŽˆ˜ÛÜ™H‹Bˆ››ÙWÜ›ÛHŽˆ“ÑWÔ“ÓKBˆCBˆ™]\›ˆœÛÛšYžJ^[ØY
KŒBƒBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆ\›ÙÙÙ\‹™^Ù\[ÛŠ˜\WØZWÛ[Ù[ÈØ]\Ý›ÜXÈ\œ›ÜˆŠCBˆ˜[˜XÚ×Û[Ù[ÈHÃBˆÈšYŽˆK™Ù]
šYŠK›X™[ŽˆK™Ù]
›X™[ŠKœ›ÝšY\ˆŽˆK™Ù]
œ›ÝšY\ˆŠK™[˜X›YŽˆY_CBˆ›ÜˆH[ˆÙÙ]Ù˜[˜XÚ×Û[Ù[Ê
CBˆCBˆ™]\›ˆ
BˆœÛÛšYžJBˆÃBˆ›[Ù[ÈŽˆ˜[˜XÚ×Û[Ù[ÈÜˆÞÈšYŽˆ˜]]È‹›X™[Žˆ]]È
›Û›ÜÈÚÛÜÙ\ÊH‹œ›ÝšY\ˆŽˆœÞ\Ý[H‹™[˜X›YŽˆY_WKBˆ™Y˜][Û[Ù[ÚYŽˆ˜[˜XÚ×Û[Ù[ÖÌVÈšY—HYˆ˜[˜XÚ×Û[Ù[È[ÙH˜]]È‹Bˆ™\œ›Ü—ØÛÙHŽˆÐUTÕ“ÔP×ÑRST‘H‹Bˆ™\œ›Ü—ÛY\ÜØYÙHŽˆÝŠ^ÊKBˆCBˆ
KBˆŒBˆ
CBƒBƒB\œ›Ý]J‹Ø\KØZKÛ[Ù[È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÛ[Ù[×ØØ[›ÛšXØ[

NƒBˆ™]\›ˆ\WØZWÛ[Ù[Ê
CBƒBƒB\œ›Ý]J‹Ø\KØZWÛ[Ù[‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÛ[Ù[Ø[X\Ê
NƒBˆ™]\›ˆ\WØZWÛ[Ù[Ê
CBƒBƒB\œ›Ý]J‹Ø\KØZKÜ›ÝšY\œÈ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÜ›ÝšY\œÊ
NƒBˆ[ÙWÜ˜]ÈH
ÜË™Ù][Š•“Ó“Ô×ÐRWÓSÑHŠHÜˆœ›Ý]\ˆŠKœÝš\

K›ÝÙ\Š
CBˆš[X\žWÛ[ÙHH[ÙWÜ˜]ÈYˆ[ÙWÜ˜]È[ˆÈœ›ÞH‹™\™XÝ‹œ›Ý]\ˆŸH[ÙHœ›Ý]\ˆƒBˆÛÜ™WÝ\›H
RWÐÓÔ‘WÕT“ÜˆˆŠKœÝš\

CBˆ›ÝšY\œÈHÃBˆÈšYŽˆ˜[›ÜXÈ‹›˜[YHŽˆ[›ÜXÈ‹™[˜X›YŽˆ›ÛÛ

ÜË™Ù][ŠS•“ÔP×ÐTWÒÑVHŠHÜˆˆŠKœÝš\

J_KBˆÈšYŽˆ™Ù[Z[šH‹›˜[YHŽˆ‘ÛÛÙÛHÙ[Z[šH‹™[˜X›YŽˆ›ÛÛ

ÜË™Ù][Š‘ÑSRS’WÐTWÒÑVHŠHÜˆÜË™Ù][Š‘ÓÓÑÓWÐTWÒÑVHŠHÜˆˆŠKœÝš\

J_KBˆÈšYŽˆ›Ü[˜ZH‹›˜[YHŽˆ“Ü[RH‹™[˜X›YŽˆ›ÛÛ

ÜË™Ù][Š“ÔSRWÐTWÒÑVHŠHÜˆÜË™Ù][Š“ÔSRWÒÑVHŠHÜˆˆŠKœÝš\

J_KBˆÈšYŽˆ˜Ý\ÝÛH‹›˜[YHŽˆRHÛÜ™H
›ÙM
H‹™[˜X›YŽˆ›ÛÛ
ÛÜ™WÝ\›
K˜˜\ÙWÝ\›ŽˆÛÜ™WÝ\›KBˆCBˆ™]\›ˆœÛÛšYžJÈœš[X\žWÛ[ÙHŽˆš[X\žWÛ[ÙKœ›ÝšY\œÈŽˆ›ÝšY\œßJKŒBƒBƒB™YˆÛY]ÙÛ›ÝØ[ÝÙYÜÜÝÚ[

NƒBˆ™\ÜHœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ›Y]ÙÛ›ÝØ[ÝÙY‹š[Žˆ•\ÙHÔÕ›Üˆ\È[™Ú[ˆŸJCBˆ™\ÜšXY\œÖÈ[ÝÈ—HH”ÔÕƒBˆ™]\›ˆ™\ÜCBƒBƒB\œ›Ý]J‹Ø\KØZKØ\ÚÈ‹Y]ÙÏVÈ‘ÑU‹”ÔÕ—JCB™Yˆ\WØZWØ\ÚÊ
NƒBˆYˆ™\]Y\Ý›Y]ÙOH”ÔÕŽƒBˆ™]\›ˆÛY]ÙÛ›ÝØ[ÝÙYÜÜÝÚ[

CBƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆ›ÙXÝH
]K™Ù]
œ›ÙXÝŠHÜˆ˜Ú]ŠKœÝš\

K›ÝÙ\Š
CBˆYˆ›ÙXÝ›Ý[ˆÈ˜Ú]‹˜\˜Ú]XÝ‹˜ÛÙ^‹˜Z[ˆŸNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆš[˜[YÜ›ÙXÝŸJKBƒBˆ™\]Y\ÝÚYH]K™Ù]
œ™\]Y\ÝÚYŠHÜˆˆ˜ZX\ÚË^Ú[
[YK[YJ
JŒL
_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆÝ\H[YK[YJ
CBƒBˆÙ\ÜÚ[Û—ÚYH
]K™Ù]
œÙ\ÜÚ[Û—ÚYŠHÜˆˆŠKœÝš\

CBˆØ[]H
]K™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

CBˆÙ\ÜÚ[ÛˆHÜÙ\ÜÚ[Û—ØžWÚY
Ù\ÜÚ[Û—ÚY
HYˆÙ\ÜÚ[Û—ÚY[ÙH›Û™CBˆYˆ›ÝÙ\ÜÚ[ÛŽƒBˆÙ\ÜÚ[ÛˆHØÜ™X]WÜÙ\ÜÚ[Û—Ü™XÛÜ™
Ù\ÜÚ[Û—Ý\O\›ÙXÝØ[]]Ø[]Ù\ÜÚ[Û—ÚY\Ù\ÜÚ[Û—ÚYÜˆ›Û™JCBˆÙ\ÜÚ[Û—ÚYHÙ\ÜÚ[Û‹™Ù]
šYŠCBƒBˆÙ\ÜÚ[Û—Ý\HH
Ù\ÜÚ[Û‹™Ù]
œÙ\ÜÚ[Û—Ý\HŠHÜˆ˜Ú]ŠK›ÝÙ\Š
CBˆš[[™×Û[ÙWÛØÚÙYH
Ù\ÜÚ[Û‹™Ù]
˜š[[™×Û[ÙWÛØÚÙYŠHÜˆÜÙ\ÜÚ[Û—Øš[[™×Û[ÙJÙ\ÜÚ[Û—Ý\JJK›ÝÙ\Š
CBƒBˆYˆ›ÙXÝOHÙ\ÜÚ[Û—Ý\NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆœÙ\ÜÚ[Û—Ý\WÛZ\ÛX]Ú‹œÙ\ÜÚ[Û—Ý\HŽˆÙ\ÜÚ[Û—Ý\Kœ›ÙXÝŽˆ›ÙXÝJKCBƒBˆš[[™×ÜÝ]HHÛØYØš[[™×ÚY[\Ý[˜ÞJ
CBˆš[[™×Ù[žHHš[[™×ÜÝ]K™Ù]
™\]Y\ÝÚY
CBˆYˆ›Ýš[[™×Ù[žNƒBˆš[[™×Ù[žHHÃBˆœ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆœÙ\ÜÚ[Û—Ý\HŽˆÙ\ÜÚ[Û—Ý\KBˆ˜š[[™×Û[ÙWÛØÚÙYŽˆš[[™×Û[ÙWÛØÚÙYBˆœ›ÙXÝŽˆ›ÙXÝBˆØ[]ŽˆØ[]BˆœÝ]\ÈŽˆœ[™[™È‹Bˆ˜Ü™X]YØ]Žˆ]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆ‹BˆCBƒBˆYˆÙ\ÜÚ[Û—Ý\HOH˜Ú]ŽƒBˆYˆ›ÝØ[]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆØ[]Ü™\]Z\™YÙ›Ü—ØÚ]Øš[[™È‹œ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYJKBˆÚË\œ‹[[Y]žHHš[[™Ë˜ÛÛœÝ[YWØÜ™Y]ÊØ[]RWÐÔ‘QUÐÓÔÕÔT—ÓTÑË›ÙXÝH˜Ú]ŠCBˆYˆ›ÝÚÎƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜š[[™×Ù˜Z[Y‹™]Z[Žˆ\œ‹[[Y]žHŽˆ[[Y]žKœ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYJKƒBˆš[[™×Ù[žK\]JÈœÝ]\ÈŽˆ™Xš]Y‹˜š[[™×ØÚ[›™[Žˆ˜Ü™Y]È‹[[Y]žHŽˆ[[Y]ž_JCBˆ[YˆÙ\ÜÚ[Û—Ý\HOH˜\˜Ú]XÝŽƒBˆYˆ›ÝØ[]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆØ[]Ü™\]Z\™YÙ›Ü—Ø\˜Ú]XÝØš[[™È‹œ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYJKBˆ˜\ÙWÙ™YHHš[[™Ë˜Ø[Ý[]WØ\˜Ú]XÝÙ™YJÚÙ[œ×ÛÝ]Lš[\×ØÛÝ[L›Y\š[ØÛÛ\^]OLJCBˆÚË\œ‹[[Y]žHHš[[™Ë˜Ú\™ÙWÝŠBˆØ[]]Ø[]Bˆ[[Ý[X˜\ÙWÙ™YKBˆ™X\ÛÛH˜\˜Ú]XÝÝ\ØYÙWÜ™XÚ\™ÙH‹Bˆ›ÙXÝH˜\˜Ú]XÝ‹BˆY]Y]O^Èœ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYœ™XÚ\™ÙHŽˆY_KBˆ
CBˆYˆ›ÝÚÎƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜š[[™×Ù˜Z[Y‹™]Z[Žˆ\œ‹[[Y]žHŽˆ[[Y]žKœ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYJKƒBˆš[[™×Ù[žK\]JÈœÝ]\ÈŽˆ™Xš]Y‹˜š[[™×ØÚ[›™[Žˆˆ‹[[Y]žHŽˆ[[Y]žK˜[[Ý[ÝˆŽˆ›Ø]
˜\ÙWÙ™YJ_JCBˆ[ÙNƒBˆš[[™×Ù[žK\]JÈœÝ]\ÈŽˆœÚÚ\Y‹˜š[[™×ØÚ[›™[Žˆ˜Z[ˆŸJCBƒBˆš[[™×ÜÝ]VÜ™\]Y\ÝÚYHHš[[™×Ù[žCBˆÜØ]™WØš[[™×ÚY[\Ý[˜ÞJš[[™×ÜÝ]JCBƒBˆ›ÞWÛ[ÙHH
ÜË™Ù][Š•“Ó“Ô×ÐRWÓSÑHŠHÜˆˆŠKœÝš\

K›ÝÙ\Š
HOHœ›ÞHƒBˆYˆ›ÞWÛ[ÙH[™RWÐÓÔ‘WÕT“[™›Ý\×ØZWØÛÜ™J
NƒBˆ›ÞYYHXÝ
]JCBˆ›ÞYY\]JÈœ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYJCBˆ™\Ý[HØ[ØZWØÛÜ™J‹Ø\KØZKØ\ÚÈ‹›ÞYY[Y[Ý]MŒY]ÙH”ÔÕŠCBˆYˆ\Ú[œÝ[˜ÙJ™\Ý[XÝ
NƒBˆ][˜ÞHH[

[YK[YJ
HHÝ\
H
ˆL
CBˆ™\Ý[œÙ]Y˜][
›ÚÈ‹YJCBˆ™\Ý[œÙ]Y˜][
œ™\]Y\ÝÚY‹™\]Y\ÝÚY
CBˆ™\Ý[œÙ]Y˜][
˜ZWÜ›Ý]H‹˜ÛÜ™HŠCBˆ™\Ý[œÙ]Y˜][
›][˜ÞWÛ\È‹][˜ÞJCBˆ\›ÙÙÙ\‹š[™›Ê˜ZWØ\Ú×Ü™\]Y\Ý‹^˜O^È˜ZWÜ™\]Y\ÝŽˆÃBˆœ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆœÙ\ÜÚ[Û—Ý\HŽˆÙ\ÜÚ[Û—Ý\KBˆ˜š[[™×Û[ÙWÛØÚÙYŽˆš[[™×Û[ÙWÛØÚÙYBˆœ›ÙXÝŽˆ›ÙXÝBˆ˜ZWÜ›Ý]HŽˆ™\Ý[™Ù]
˜ZWÜ›Ý]HŠKBˆœ›ÝšY\—Ý\ÙYŽˆ™\Ý[™Ù]
œ›ÝšY\—Ý\ÙYŠKBˆ›][˜ÞWÛ\ÈŽˆ][˜ÞKBˆ›[Ù[Žˆ™\Ý[™Ù]
›[Ù[ŠKBˆ››ÙWÜ›ÛHŽˆ“ÑWÔ“ÓKBˆ_JCBˆ™]\›ˆœÛÛšYžJ™\Ý[
KŒBƒBˆYˆ›ÙXÝOH˜\˜Ú]XÝŽƒBˆ\ÙÜÈH]K™Ù]
›Y\ÜØYÙ\ÈŠHÜˆ×CBˆ\Ù\—Ý^HˆƒBˆYˆ\Ú[œÝ[˜ÙJ\ÙÜË\Ý
NƒBˆ›Üˆ][H[ˆ™]™\œÙY
\ÙÜÊNƒBˆYˆ\Ú[œÝ[˜ÙJ][KXÝ
H[™
][K™Ù]
œ›ÛHŠHÜˆˆŠK›ÝÙ\Š
HOH\Ù\ˆŽƒBˆ\Ù\—Ý^H
][K™Ù]
˜ÛÛ[ŠHÜˆˆŠKœÝš\

CBˆYˆ\Ù\—Ý^ƒBˆœ™XZÃBˆ^[ØYHÃBˆØ[]ŽˆØ[]BˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆ˜›Y\š[Žˆ]K™Ù]
˜›Y\š[ÚYŠHÜˆ
]K™Ù]
›Ü[ÛœÈŠHÜˆßJK™Ù]
˜›Y\š[ŠHÜˆ™Y˜][‹BˆœÜXÈŽˆ
]K™Ù]
›Ü[ÛœÈŠHÜˆßJK™Ù]
œÜXÈŠHÜˆ\Ù\—Ý^Bˆ›[Ù[Žˆ]K™Ù]
›[Ù[ŠHÜˆ˜]]È‹Bˆ˜š[[™×Ü™XÚ\™ÙYŽˆYKBˆœ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYBˆCBˆÚ]\\ÝÜ™\]Y\ÝØÛÛ^
‹Ø\KØ\˜Ú]XÝÙÙ[™\˜]H‹Y]ÙH”ÔÕ‹œÛÛ\^[ØY
NƒBˆ™\ÜÛœÙHH\WØ\˜Ú]XÝÙÙ[™\˜]J
CBˆ›ÙHH™\ÜÛœÙVÌK™Ù]ÚœÛÛŠ
HYˆ\Ú[œÝ[˜ÙJ™\ÜÛœÙK\JH[ÙH™\ÜÛœÙK™Ù]ÚœÛÛŠ
CBˆÝ]\×ØÛÙHH™\ÜÛœÙVÌWHYˆ\Ú[œÝ[˜ÙJ™\ÜÛœÙK\JH[ÙHŒBˆ^[ØYÛÝ]HÃBˆ›ÚÈŽˆÝ]\×ØÛÙHBˆœ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYBˆ˜ZWÜ›Ý]HŽˆ™˜[˜XÚÈ‹Bˆœ›ÝšY\—Ý\ÙYŽˆ
›ÙHÜˆßJK™Ù]
œ›ÝšY\ˆ‹›ØØ[ŠKBˆ›][˜ÞWÛ\ÈŽˆ[

[YK[YJ
HHÝ\
H
ˆL
KBˆ›[Ù[Žˆ
›ÙHÜˆßJK™Ù]
›[Ù[ŠHÜˆ]K™Ù]
›[Ù[ŠHÜˆ˜]]È‹Bˆ˜ÛÜÝÙ\Ý[X]HŽˆÈ˜š[[™×ØÚ[›™[Žˆ
›ÙHÜˆßJK™Ù]
˜š[[™×ØÚ[›™[Š_KBˆ›Ý]]Žˆ›ÙHÜˆßKBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆœÙ\ÜÚ[Û—Ý\HŽˆÙ\ÜÚ[Û—Ý\KBˆ˜š[[™×Û[ÙWÛØÚÙYŽˆš[[™×Û[ÙWÛØÚÙYBˆœ›ÙXÝŽˆ›ÙXÝBˆCBˆ\›ÙÙÙ\‹š[™›Ê˜ZWØ\Ú×Ü™\]Y\Ý‹^˜O^È˜ZWÜ™\]Y\ÝŽˆÃBˆœ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆœÙ\ÜÚ[Û—Ý\HŽˆÙ\ÜÚ[Û—Ý\KBˆ˜š[[™×Û[ÙWÛØÚÙYŽˆš[[™×Û[ÙWÛØÚÙYBˆœ›ÙXÝŽˆ›ÙXÝBˆ˜ZWÜ›Ý]HŽˆ^[ØYÛÝ]È˜ZWÜ›Ý]H—KBˆœ›ÝšY\—Ý\ÙYŽˆ^[ØYÛÝ]Èœ›ÝšY\—Ý\ÙY—KBˆ›][˜ÞWÛ\ÈŽˆ^[ØYÛÝ]È›][˜ÞWÛ\È—KBˆ›[Ù[Žˆ^[ØYÛÝ]È›[Ù[—KBˆ››ÙWÜ›ÛHŽˆ“ÑWÔ“ÓKBˆ_JCBˆ™]\›ˆœÛÛšYžJ^[ØYÛÝ]
KÝ]\×ØÛÙCBƒBˆ\ÙÜÈH]K™Ù]
›Y\ÜØYÙ\ÈŠHÜˆ×CBˆYˆ›Ý\Ú[œÝ[˜ÙJ\ÙÜË\Ý
HÜˆ›Ý\ÙÜÎƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ›Y\ÜØYÙ\È™\]Z\™YŸJKBƒBˆÚ]\\ÝÜ™\]Y\ÝØÛÛ^
‹Ø\KØZKÜ›ÝšY\œËØÚ]‹Y]ÙH”ÔÕ‹œÛÛ^ÃBˆ›Y\ÜØYÙ\ÈŽˆ\ÙÜËBˆ›[Ù[Žˆ]K™Ù]
›[Ù[ŠHÜˆ˜]]È‹BˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆØ[]ŽˆØ[]Bˆ˜š[[™×Ü™XÚ\™ÙYŽˆÙ\ÜÚ[Û—Ý\HOH˜Ú]‹BˆJNƒBˆ™\ÜÛœÙHH\WØZWÜ›ÝšY\—ØÚ]

CBˆ›ÙHH™\ÜÛœÙVÌK™Ù]ÚœÛÛŠ
HYˆ\Ú[œÝ[˜ÙJ™\ÜÛœÙK\JH[ÙH™\ÜÛœÙK™Ù]ÚœÛÛŠ
CBˆÝ]\×ØÛÙHH™\ÜÛœÙVÌWHYˆ\Ú[œÝ[˜ÙJ™\ÜÛœÙK\JH[ÙHŒBˆ^[ØYHÃBˆ›ÚÈŽˆÝ]\×ØÛÙHBˆœ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYBˆ˜ZWÜ›Ý]HŽˆ™˜[˜XÚÈ‹Bˆœ›ÝšY\—Ý\ÙYŽˆ
›ÙHÜˆßJK™Ù]
œ›ÝšY\ˆ‹›ØØ[ŠKBˆ›][˜ÞWÛ\ÈŽˆ[

[YK[YJ
HHÝ\
H
ˆL
KBˆ›[Ù[Žˆ
›ÙHÜˆßJK™Ù]
›[Ù[ŠHÜˆ]K™Ù]
›[Ù[ŠHÜˆ˜]]È‹Bˆ˜ÛÜÝÙ\Ý[X]HŽˆßKBˆ›Ý]]Žˆ›ÙHÜˆßKBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆœÙ\ÜÚ[Û—Ý\HŽˆÙ\ÜÚ[Û—Ý\KBˆ˜š[[™×Û[ÙWÛØÚÙYŽˆš[[™×Û[ÙWÛØÚÙYBˆœ›ÙXÝŽˆ›ÙXÝBˆCBˆ\›ÙÙÙ\‹š[™›Ê˜ZWØ\Ú×Ü™\]Y\Ý‹^˜O^È˜ZWÜ™\]Y\ÝŽˆÃBˆœ™\]Y\ÝÚYŽˆ™\]Y\ÝÚYBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆœÙ\ÜÚ[Û—Ý\HŽˆÙ\ÜÚ[Û—Ý\KBˆ˜š[[™×Û[ÙWÛØÚÙYŽˆš[[™×Û[ÙWÛØÚÙYBˆœ›ÙXÝŽˆ›ÙXÝBˆ˜ZWÜ›Ý]HŽˆ^[ØYÈ˜ZWÜ›Ý]H—KBˆœ›ÝšY\—Ý\ÙYŽˆ^[ØYÈœ›ÝšY\—Ý\ÙY—KBˆ›][˜ÞWÛ\ÈŽˆ^[ØYÈ›][˜ÞWÛ\È—KBˆ›[Ù[Žˆ^[ØYÈ›[Ù[—KBˆ››ÙWÜ›ÛHŽˆ“ÑWÔ“ÓKBˆ_JCBˆ™]\›ˆœÛÛšYžJ^[ØY
KÝ]\×ØÛÙCBƒBƒB\œ›Ý]J‹Ø\KØ\˜Ú]XÝÙÙ[™\˜]H‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØ\˜Ú]XÝÙÙ[™\˜]WÙÙ]Û›ÝØ[ÝÙY

NƒBˆ™]\›ˆÛY]ÙÛ›ÝØ[ÝÙYÜÜÝÚ[

CBƒBƒB\œ›Ý]J‹Ø\KÝ™KÜÝX›Z]‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝ™WÜÝX›Z]

NƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆØ[]H
]K™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

CBˆÙ\ÜÚ[Û—ÚYH
]K™Ù]
œÙ\ÜÚ[Û—ÚYŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝØ[]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆØ[]™\]Z\™YŸJKBˆYˆ›ÝÙ\ÜÚ[Û—ÚY[™›Ý]K™Ù]
™Y™ˆŠH[™›Ý]K™Ù]
›Y]Y]HŠNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜Z[š[™ÈÛÛšX][Ûˆ™\]Z\™YŸJKBƒBˆ]™[ÚYH
]K™Ù]
™]™[ÚYŠHÜˆ]K™Ù]
œ™\]Y\ÝÚYŠHÜˆˆ™K^Ú[
[YK[YJ
JŒL
_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HŠKœÝš\

CBˆ]™[ÈHØYÚœÛÛŠRWÕ‘WÑU‘S•×Ñ’SKßJCBˆYˆ›Ý\Ú[œÝ[˜ÙJ]™[ËXÝ
NƒBˆ]™[ÈHßCBƒBˆYˆ]™[ÚY[ˆ]™[ÎƒBˆ]ˆH]™[ÖÙ]™[ÚYCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYKšY[\Ý[ŽˆYK™]™[ÚYŽˆ]™[ÚYœÙ\ÜÚ[Û—ÚYŽˆ]‹™Ù]
œÙ\ÜÚ[Û—ÚYŠKœÙ\ÜÚ[Û—Ý\HŽˆ˜Z[ˆ‹˜Ü™Y]×Ù[HŽˆ]‹™Ù]
˜Ü™Y]×Ù[H‹
_JKŒBƒBˆÙ\ÜÚ[ÛˆHÜÙ\ÜÚ[Û—ØžWÚY
Ù\ÜÚ[Û—ÚY
HYˆÙ\ÜÚ[Û—ÚY[ÙH›Û™CBˆYˆ›ÝÙ\ÜÚ[ÛŽƒBˆÙ\ÜÚ[ÛˆHØÜ™X]WÜÙ\ÜÚ[Û—Ü™XÛÜ™
Ù\ÜÚ[Û—Ý\OH˜Z[ˆ‹Ø[]]Ø[]Ù\ÜÚ[Û—ÚY\Ù\ÜÚ[Û—ÚYÜˆ›Û™JCBˆÙ\ÜÚ[Û—ÚYHÙ\ÜÚ[Û‹™Ù]
šYŠCBƒBˆYˆ
Ù\ÜÚ[Û‹™Ù]
œÙ\ÜÚ[Û—Ý\HŠHÜˆ˜Z[ˆŠHOH˜Z[ˆŽƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆœÙ\ÜÚ[Û—Ý\WÛZ\ÛX]Ú‹™^XÝYŽˆ˜Z[ˆ‹™›Ý[™ŽˆÙ\ÜÚ[Û‹™Ù]
œÙ\ÜÚ[Û—Ý\HŠ_JKCBƒBˆ™Y›Ü™HHÙ]ØZWØÜ™Y]ÊØ[]
CBˆ[HH[
]K™Ù]
˜Ü™Y]×Ù[HŠHÜˆJCBˆY\ˆHYØZWØÜ™Y]ÊØ[][K™X\ÛÛH™WÜ™]Ø\™‹Y]Y]O^È™]™[ÚYŽˆ]™[ÚYœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYJCBƒBˆ]™[HÃBˆ™]™[ÚYŽˆ]™[ÚYBˆØ[]ŽˆØ[]BˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆœÙ\ÜÚ[Û—Ý\HŽˆ˜Z[ˆ‹Bˆœ›ÙXÝŽˆ˜Z[ˆ‹Bˆ™\™XÝ[ÛˆŽˆ˜Ü™Y]‹Bˆœ™Y™\™[˜ÙWÚYŽˆ]™[ÚYBˆ˜Ü™Y]×Ù[HŽˆ[KBˆ˜Ü™X]YØ]Žˆ]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆ‹BˆœÝ]\ÈŽˆ˜Ü™Y]Y‹BˆCBˆ]™[ÖÙ]™[ÚYHH]™[BˆØ]™WÚœÛÛŠRWÕ‘WÑU‘S•×Ñ’SK]™[ÊCBƒBˆžNƒBˆ™XÛÜ™ØZWÚ[\˜XÝ[ÛŠBˆÙ\ÜÚ[Û—ÚY\Ù\ÜÚ[Û—ÚYÜˆ›Û™KBˆ\Ù\—ÝØ[]]Ø[]Bˆ›ÝšY\H›Û›ÜÈ‹Bˆ[Ù[H™KX]\ÝÜˆ‹Bˆ›Û\H™WÜÝX›Z]‹BˆÝ]]H˜XØÙ\Y‹BˆÚÙ[œ×Ú[œ]LBˆÚÙ[œ×ÛÝ]]LBˆÛÜÝÝ\ÙLŒBˆ][˜ÞWÛ\ÏLBˆZWØÜ™Y]×ÜÜ[LŒBˆY]Y]OY]™[BˆÝXØÙ\ÜÏUYKBˆ
CBˆ^Ù\^Ù\[ÛŽƒBˆ\›ÙÙÙ\‹™^Ù\[ÛŠ™WÜÝX›Z]Ü™XÛÜ™Ù˜Z[YŠCBƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK™]™[ÚYŽˆ]™[ÚYœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYœÙ\ÜÚ[Û—Ý\HŽˆ˜Z[ˆ‹˜Ü™Y]×Ø™Y›Ü™HŽˆ™Y›Ü™K˜Ü™Y]×Ù[HŽˆ[K˜Ü™Y]×ØY\ˆŽˆY\ŸJKŒBƒBƒB\œ›Ý]J‹Ø\KØZKÚX[‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÚX[

NƒBˆYˆÚ\×Ü›ÞWÛ[ÙWÙ[˜X›Y

NƒBˆÛØ˜[RWÔ“ÖWÒPSÓTÕÓÑ×ÕÃBˆ›Ý×ÝÈH[YK[YJ
CBˆØXÚYHRWÔ“ÖWÒPSÐÐPÒK™Ù]
œ^[ØYŠCBˆØXÚWØYÙHH›Ý×ÝÈH›Ø]
RWÔ“ÖWÒPSÐÐPÒK™Ù]
È‹
HÜˆ
CBˆYˆØXÚY[™ØXÚWØYÙHRWÔ“ÖWÒPSÐÐPÒWÕƒBˆ™]\›ˆœÛÛšYžJØXÚY
KŒBƒBˆ˜\ÙWÝ\›HØZWÜ›ÞWØ˜\ÙWÝ\›

CBˆYˆ˜\ÙWÝ\›ƒBˆ\™Ù]H˜\ÙWÝ\›œœÝš\
‹ÈŠH
È‹Ø\KØZKÚX[ƒBˆÙÙÙ\‹š[™›Ê–ÐRWÔ“ÖWH›ÜØ\™[™È	\ÈÈ	\È
[ÙOI\ÊH‹‹Ø\KØZKÚX[‹˜\ÙWÝ\›“Ó“Ô×ÐRWÓSÑJCBˆžNƒBˆ™\ÜH™\]Y\ÝË™Ù]
\™Ù][Y[Ý]MJCBˆ]HH™\ÜšœÛÛŠ
HYˆ™\ÜšXY\œË™Ù]
˜ÛÛ[]\H‹ˆŠKœÝ\ÝÚ]
˜\XØ][Û‹ÚœÛÛˆŠH[ÙHßCBˆ]HH]HYˆ\Ú[œÝ[˜ÙJ]KXÝ
H[ÙHßCBˆ]KœÙ]Y˜][
›ÚÈ‹YJCBˆ]VÈ››ÙWÜ›ÛH—HH˜ZWØÛÜ™HƒBˆ]VÈ›Û›Ü×ØZWÛ[ÙH—HHœ›ÞHƒBˆ]KœÙ]Y˜][
›Ù™›[™WØÛÜœ\È‹ÃBˆ™[˜X›YŽˆ˜[ÙKBˆ™YÜ˜YYŽˆYKBˆœ]ŽˆRWÐÓÔ”T×Ñ’SKBˆœ™X\ÛÛˆŽˆœ›ÞWÛ›ÙH‹BˆJCBˆ]KœÙ]Y˜][
˜ZH‹ÃBˆ™[˜X›YŽˆ˜[ÙKBˆ™YÜ˜YYŽˆYKBˆœ›Ý]\—Ý\›Žˆ
RÓ×ÓPT×ÓSÑSÕT“ÜˆˆŠKœÝš\

KBˆœ™X\ÛÛˆŽˆœ›ÞWÛ›ÙH‹BˆJCBˆRWÔ“ÖWÒPSÐÐPÒVÈÈ—HH›Ý×ÝÃBˆRWÔ“ÖWÒPSÐÐPÒVÈœ^[ØY—HH]CBˆ™]\›ˆœÛÛšYžJ]JK™\ÜœÝ]\×ØÛÙCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆYˆ
›Ý×ÝÈHRWÔ“ÖWÒPSÓTÕÓÑ×ÕÊHHRWÔ“ÖWÒPSÓÑ×ÐÓÓÓÕÓŽƒBˆÙÙÙ\‹™\œ›ÜŠ–ÐRWÔ“ÖWH\Ý™X[H	\È[œ™XXÚX›Nˆ	\È‹\™Ù]^ÊCBˆRWÔ“ÖWÒPSÓTÕÓÑ×ÕÈH›Ý×ÝÃBƒBˆ^[ØYHÃBˆ›ÚÈŽˆYKBˆ››ÙWÜ›ÛHŽˆ˜ZWØÛÜ™H‹Bˆ›Û›Ü×ØZWÛ[ÙHŽˆœ›ÞH‹Bˆ™[˜X›YÛ[Ù[ÚYÈŽˆ×KBˆœ›ÝšY\—ÜÝ]\ÈŽˆßKBˆ›Ù™›[™WØÛÜœ\ÈŽˆÃBˆ™[˜X›YŽˆ˜[ÙKBˆ™YÜ˜YYŽˆYKBˆœ]ŽˆRWÐÓÔ”T×Ñ’SKBˆœ™X\ÛÛˆŽˆœ›ÞWÛ›ÙH‹BˆKBˆ˜ZHŽˆÃBˆ™[˜X›YŽˆ˜[ÙKBˆ™YÜ˜YYŽˆYKBˆœ›Ý]\—Ý\›Žˆ
RÓ×ÓPT×ÓSÑSÕT“ÜˆˆŠKœÝš\

KBˆœ™X\ÛÛˆŽˆœ›ÞWÛ›ÙH‹BˆCBˆCBˆRWÔ“ÖWÒPSÐÐPÒVÈÈ—HH›Ý×ÝÃBˆRWÔ“ÖWÒPSÐÐPÒVÈœ^[ØY—HH^[ØYBˆ™]\›ˆœÛÛšYžJ^[ØY
KŒBƒBˆžNƒBˆØ][ÙÈHØZ[ØZWÛ[Ù[ØØ][ÙÊ
CBˆ[˜X›YÚYÈHÛK™Ù]
šYŠH›ÜˆH[ˆØ][ÙÈYˆK™Ù]
™[˜X›YŠWCBˆ^Ù\^Ù\[ÛŽƒBˆØ][ÙÈH×CBˆ[˜X›YÚYÈH×CBƒBˆÙ™›[™WÛÚËÙ™›[™WÜ™X\ÛÛˆHÛÙ™›[™WØÛÜœ\×ÚX[

CBˆ˜ZWÛÚË˜ZWÜ™X\ÛÛˆHÝ˜ZWÜ›Ý]\—ÚX[

CBˆ›ÝšY\—ÜÝ]\ÈHÙ]Ü›ÝšY\—ÜÝ]\Ê
CBˆ›ÝšY\œ×Ø›ØÚÈHßCBˆ›Üˆ˜[YH[ˆ
›Ü[˜ZH‹˜[›ÜXÈ‹™Ù[Z[šHŠNƒBˆ[™›ÈH›ÝšY\—ÜÝ]\Ë™Ù]
˜[YKßJHYˆ\Ú[œÝ[˜ÙJ›ÝšY\—ÜÝ]\ËXÝ
H[ÙHßCBˆ›ÝšY\œ×Ø›ØÚÖÜ˜[YWHHÃBˆ™[˜X›YŽˆ›ÛÛ
[™›Ë™Ù]
˜ÛÛ™šYÝ\™YŠH[™[™›Ë™Ù]
›Xœ˜\žWÛØYY‹YJH\È›Ý˜[ÙJKBˆ™YÜ˜YYŽˆ›ÛÛ
›Ý[™›Ë™Ù]
˜ÛÛ™šYÝ\™YŠHÜˆ[™›Ë™Ù]
›Xœ˜\žWÛØYY‹YJH\È˜[ÙJKBˆœ™X\ÛÛˆŽˆ[™›Ë™Ù]
›\ÝÙ\œ›ÜˆŠHÜˆ
›Û™HYˆ[™›Ë™Ù]
˜ÛÛ™šYÝ\™YŠH[ÙH›Z\ÜÚ[™×Ø\WÚÙ^HŠKBˆCBƒBˆ^[ØYHÃBˆ›ÚÈŽˆYKBˆ››ÙWÜ›ÛHŽˆ“ÑWÔ“ÓKBˆ›Û›Ü×ØZWÛ[ÙHŽˆÜË™Ù][Š•“Ó“Ô×ÐRWÓSÑH‹˜[ŠKBˆ›[ÙHŽˆ˜ÛÜ™H‹Bˆ™[™Ú[™HŽˆ™Û›ÚH‹Bˆ™[˜X›YÛ[Ù[ÚYÈŽˆ[˜X›YÚYËBˆ›[Ù[ÈŽˆØ][ÙËBˆœ›ÝšY\œÈŽˆ›ÝšY\œ×Ø›ØÚËBˆ›Ù™›[™WØÛÜœ\ÈŽˆÃBˆ™[˜X›YŽˆ›ÛÛ
—ÓÑ‘“S‘WÐÓÔ”T×ÑSP“Q[™Ù™›[™WÛÚÊKBˆ™YÜ˜YYŽˆ˜[ÙHYˆ›Ý—ÓÑ‘“S‘WÐÓÔ”T×ÑSP“Q[ÙH
›ÝÙ™›[™WÛÚÊKBˆšX[ÛÚÈŽˆ›ÛÛ
Ù™›[™WÛÚÊKBˆœ]ŽˆRWÐÓÔ”T×Ñ’SKBˆœ™X\ÛÛˆŽˆÙ™›[™WÜ™X\ÛÛ‹BˆKBˆ˜ZHŽˆÃBˆ™[˜X›YŽˆ›ÛÛ
—ÕRWÑSP“Q[™˜ZWÛÚÊKBˆ™YÜ˜YYŽˆ›ÛÛ
—ÕRWÑSP“Q[™›Ý˜ZWÛÚÊKBˆšX[ÛÚÈŽˆ›ÛÛ
˜ZWÛÚÊKBˆœ›Ý]\—Ý\›Žˆ
RÓ×ÓPT×ÓSÑSÕT“ÜˆˆŠKœÝš\

KBˆœ™X\ÛÛˆŽˆ˜ZWÜ™X\ÛÛ‹BˆKBˆœ›ÝšY\—ÜÝ]\ÈŽˆ›ÝšY\—ÜÝ]\ËBˆ›[Ù[ÜÛ˜\ÚÝŽˆÛØYÛ[Ù[ØØ][Ù×ÜÛ˜\ÚÝ

KBˆœ]ZXHŽˆ
[X™Nˆ
[X™HÝˆÈœÝ]\ÈŽˆ›ÚÈˆYˆÝ[ÙH[šÛ›ÝÛˆ‹›\ÝÜ[ˆŽˆÝ™Ù]
›\ÝÝ\]HŠHYˆ\Ú[œÝ[˜ÙJÝXÝ
H[ÙH›Û™K›\ÝÙ\œ›ÜˆŽˆ›Û™_JJØYÚœÛÛŠÜË™Ù][Š”URPWÔÕUWÑ’SH‹ÜËœ]š›Ú[ŠUWÑT‹œ]ZXWÜÝ]KšœÛÛˆŠJKßJJJJ
KBˆCBˆ™]\›ˆœÛÛšYžJ^[ØY
KŒBƒBƒB\œ›Ý]J‹Ø\KØZKÜ›ÝšY\—ÜÝ]\È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÜ›ÝšY\—ÜÝ]\Ê
NƒBˆˆˆ“YÚÙZYÚ›ÝšY\ˆÝ]\È›ÜˆXYÙÚ[™ÈØ[Xš[]H
”ÓÓˆÛ›JKˆˆˆƒBˆžNƒBˆ™]\›ˆœÛÛšYžJÈœ›ÝšY\œÈŽˆÙ]Ü›ÝšY\—ÜÝ]\Ê
_JKŒBˆ^Ù\^Ù\[Ûˆ\È^ÎˆÈ˜YÛXNˆ›ÈÛÝ™\ˆHY™[œÚ]™CBˆ\›ÙÙÙ\‹Ø\›š[™Êœ›ÝšY\—ÜÝ]\×Ù˜Z[Y‹^˜O^È™\œ›ÜˆŽˆÝŠ^Ê_JCBˆ™]\›ˆœÛÛšYžJÈœ›ÝšY\œÈŽˆßK™\œ›ÜˆŽˆÝŠ^Ê_JKŒBƒBƒB\œ›Ý]J‹Ø\KØZKÙXYÈ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÙXYÊ
NƒBˆˆˆƒBˆXYÈ[™Ú[ÚÝÚ[™ÈRHÛÛ™šYÝ\˜][Û‹›ÙH›ÛK[™ÛÛ›™XÝ[ÛˆÝ]\ËƒBˆ\ÙH\ÈÈXYÛ›ÜÙHÚH[Ù[ÈZYÚ›Ý™HÚÝÚ[™ËƒBˆXØÙ\ÜÈ]ˆØ\KØZKÙXYÃBˆˆˆƒBˆXY×Ú[™›ÈHÃBˆ››ÙHŽˆÃBˆœ›ÛHŽˆ“ÑWÔ“ÓKBˆš\×ÛX\Ý\ˆŽˆ\×ÛX\Ý\Š
KBˆš\×ØZWØÛÜ™HŽˆ\×ØZWØÛÜ™J
KBˆš\×Ü™\XØHŽˆ\×Ü™\XØJ
KBˆKBˆ˜ZWØÛÜ™WÜ›ÞHŽˆÃBˆ˜ZWØÛÜ™WÝ\›ŽˆRWÐÓÔ‘WÕT“ÜˆŠ›ÝÛÛ™šYÝ\™Y
H‹Bˆœ›ÞWÙ[˜X›YŽˆ›ÛÛ
RWÐÓÔ‘WÕT“
H[™›Ý\×ØZWØÛÜ™J
KBˆÚ[Ü›ÞWÝ×Û›ÙMŽˆ›ÛÛ
RWÐÓÔ‘WÕT“
H[™›Ý\×ØZWØÛÜ™J
KBˆKBˆ˜\WÚÙ^\×ØÛÛ™šYÝ\™YŽˆÃBˆ›Ü[˜ZHŽˆ›ÛÛ

ÜË™Ù][Š“ÔSRWÐTWÒÑVHŠHÜˆÜË™Ù][Š“ÔSRWÒÑVHŠHÜˆˆŠKœÝš\

JKBˆ˜[›ÜXÈŽˆ›ÛÛ

ÜË™Ù][ŠS•“ÔP×ÐTWÒÑVHŠHÜˆˆŠKœÝš\

JKBˆ™Ù[Z[šHŽˆ›ÛÛ

ÜË™Ù][Š‘ÑSRS’WÐTWÒÑVHŠHÜˆÜË™Ù][Š‘ÓÓÑÓWÐTWÒÑVHŠHÜˆˆŠKœÝš\

JKBˆKBˆ›Û›Ü×ØZWÛ[ÙHŽˆÜË™Ù][Š•“Ó“Ô×ÐRWÓSÑH‹˜[ŠKBˆœØÚY[\—Ù[˜X›YŽˆÐÒQST—ÑSP“QBˆCBƒBˆÈ\ÝÛÛ›™XÝ[ÛˆÈRHÛÜ™HYˆÛÛ™šYÝ\™YBˆYˆRWÐÓÔ‘WÕT“[™›Ý\×ØZWØÛÜ™J
NƒBˆžNƒBˆ\ÝÜ™\Ý[HØ[ØZWØÛÜ™J‹Ø\KØZKÜ›ÝšY\—ÜÝ]\È‹ßK[Y[Ý]MKY]ÙH‘ÑUŠCBˆXY×Ú[™›ÖÈ˜ZWØÛÜ™WØÛÛ›™XÝ[Ûˆ—HHÃBˆœÝ]\ÈŽˆ˜ÛÛ›™XÝYˆYˆ\ÝÜ™\Ý[[ÙH™˜Z[Y‹Bˆœ™\ÜÛœÙHŽˆ\ÝÜ™\Ý[Yˆ\ÝÜ™\Ý[[ÙH›Û™KBˆCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆXY×Ú[™›ÖÈ˜ZWØÛÜ™WØÛÛ›™XÝ[Ûˆ—HHÃBˆœÝ]\ÈŽˆ™\œ›Üˆ‹Bˆ™\œ›ÜˆŽˆÝŠJKBˆCBˆ[ÙNƒBˆXY×Ú[™›ÖÈ˜ZWØÛÜ™WØÛÛ›™XÝ[Ûˆ—HHÃBˆœÝ]\ÈŽˆ›ØØ[ˆYˆ\×ØZWØÛÜ™J
H[ÙH››ÝØÛÛ™šYÝ\™Y‹BˆCBƒBˆÈÙ]›ÝšY\ˆÝ]\ÃBˆžNƒBˆXY×Ú[™›ÖÈœ›ÝšY\œÈ—HHÙ]Ü›ÝšY\—ÜÝ]\Ê
CBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆXY×Ú[™›ÖÈœ›ÝšY\œ×Ù\œ›Üˆ—HHÝŠJCBƒBˆÈÙ][˜X›Y[Ù[ÈÛÝ[BˆžNƒBˆ[˜X›YH\ÝÙ[˜X›YÛ[Ù[ÚYÊ
CBˆXY×Ú[™›ÖÈ™[˜X›YÛ[Ù[È—HHÃBˆ˜ÛÝ[Žˆ[Š[˜X›Y
KBˆšYÈŽˆ[˜X›YBˆCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆXY×Ú[™›ÖÈ™[˜X›YÛ[Ù[×Ù\œ›Üˆ—HHÝŠJCBƒBˆ™]\›ˆœÛÛšYžJXY×Ú[™›ÊKŒBƒBƒB\œ›Ý]J‹Ø\KØZKÙ™YY˜XÚÈ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØZWÙ™YY˜XÚÊ
NƒBˆˆˆ”™XÛÜ™\Ù\ˆ™YY˜XÚÈ
[XœÈ\ÙÝÛŠHÛˆRH™\ÜÛœÙ\È[™œšYÙHÈÛÜœ\È›ÜˆX\›š[™ÈˆˆƒBˆžNƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆÙ\ÜÚ[Û—ÚYH]K™Ù]
œÙ\ÜÚ[Û—ÚY‹ˆŠCBˆY\ÜØYÙWÝ^H]K™Ù]
›Y\ÜØYÙWÝ^‹ˆŠCBˆ[Xœ×Ý\H]K™Ù]
[Xœ×Ý\‹˜[ÙJCBƒBˆÈÙ]Ø[]Yˆ]˜Z[X›CBˆ—ÝØ[]H™\]Y\Ý˜ÛÛÚÚY\Ë™Ù]
—ØY™\ÜÈŠHÜˆˆƒBƒBˆÈÜ™X]H™YY˜XÚÈ[žCBˆ™YY˜XÚ×Ù[žHHÃBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆØ[]Žˆ—ÝØ[]Bˆ›Y\ÜØYÙWÝ^ŽˆY\ÜØYÙWÝ^ÎLKBˆ[Xœ×Ý\Žˆ[Xœ×Ý\Bˆ[Y\Ý[\Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆCBƒBˆÈØY^\Ý[™È™YY˜XÚÃBˆ™YY˜XÚ×Ùš[HHÜËœ]š›Ú[ŠUWÑT‹˜ZWÙ™YY˜XÚËšœÛÛˆŠCBˆ™YY˜XÚ×Û\ÝHØYÚœÛÛŠ™YY˜XÚ×Ùš[K×JCBˆ™YY˜XÚ×Û\Ý˜\[™
™YY˜XÚ×Ù[žJCBˆØ]™WÚœÛÛŠ™YY˜XÚ×Ùš[K™YY˜XÚ×Û\Ý
CBƒBˆÈœšYÙH™YY˜XÚÈ[ÈÛÜœ\È›ÜˆX\›š[™ÈÛÜBˆÛÜœ\×Ý\]YH˜[ÙCBˆžNƒBˆœ›ÛHZWÛX\›š[™×Ù[™Ú[™H[\Ü\WÙ™YY˜XÚËX^X™WÜ™XZ[BˆÛÜœ\×Ý\]YH\WÙ™YY˜XÚÊÙ\ÜÚ[Û—ÚYY\ÜØYÙWÝ^[Xœ×Ý\
CBˆX^X™WÜ™XZ[

CBˆ^Ù\^Ù\[ÛŽƒBˆ\›ÙÙÙ\‹™XYÊ“X\›š[™È[™Ú[™H™YY˜XÚÈœšYÙHÚÚ\YŠCBƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK›Y\ÜØYÙHŽˆ‘™YY˜XÚÈ™XÛÜ™Y‹˜ÛÜœ\×Ý\]YŽˆÛÜœ\×Ý\]YJCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™^Ù\[ÛŠ‘™YY˜XÚÈ\œ›ÜˆŠCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆÝŠJ_JKLBƒBƒB\œ›Ý]J‹Ø\KØZKÛX\›š[™ËÜÝ]È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÛX\›š[™×ÜÝ]Ê
NƒBˆˆˆ”™]\›ˆX\›š[™È[™Ú[™HÝ]\ÝXÜÈ8 %ÛÜœ\ÈÚ^™K™YY˜XÚÈÛÝ[ËÛ›ÝÛYÙH›ØÚÜÈˆˆƒBˆžNƒBˆœ›ÛHZWÛX\›š[™×Ù[™Ú[™H[\ÜÙ]ÛX\›š[™×ÜÝ]ÃBˆ™]\›ˆœÛÛšYžJÙ]ÛX\›š[™×ÜÝ]Ê
JCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÝŠJ_JKLBƒBƒB\œ›Ý]J‹Ø\KØZKÛX\›š[™ËÜ™XZ[‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØZWÛX\›š[™×Ü™XZ[

NƒBˆˆˆ”™XZ[Û›ÝÛYÙH˜\ÙHœ›ÛHÛÜœ\È
YZ[ˆÈÛ‹Y[X[™
HˆˆƒBˆžNƒBˆœ›ÛHZWÛX\›š[™×Ù[™Ú[™H[\Ü™XZ[ÚÛ›ÝÛYÙWØ˜\ÙCBˆ™\Ý[H™XZ[ÚÛ›ÝÛYÙWØ˜\ÙJ›Ü˜ÙOUYJCBˆ™]\›ˆœÛÛšYžJ™\Ý[
CBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÝŠJ_JKLBƒBƒB\œ›Ý]J‹Ø\KØZKÛX\›š[™ËÜ]Y\žH‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØZWÛX\›š[™×Ü]Y\žJ
NƒBˆˆˆ”]Y\žHHÛ›ÝÛYÙH˜\ÙH8 %™]\›œÈ™[]˜[\ÝYÚ\˜]Y™\ÜÛœÙ\ÈˆˆƒBˆžNƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ›Û\H]K™Ù]
œ›Û\ŠHÜˆ]K™Ù]
œ]Y\žHŠHÜˆˆƒBˆYˆ›Ý›Û\ƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆœ›Û\\È™\]Z\™YŸJKBˆœ›ÛHZWÛX\›š[™×Ù[™Ú[™H[\Ü™]šY]™WÚÛ›ÝÛYÙCBˆ™\Ý[ÈH™]šY]™WÚÛ›ÝÛYÙJ›Û\ÜÚÏZ[
]K™Ù]
ÜÚÈ‹JJJCBˆ™]\›ˆœÛÛšYžJÈœ™\Ý[ÈŽˆ™\Ý[Ë˜ÛÝ[Žˆ[Š™\Ý[Ê_JCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÝŠJ_JKLBƒBƒBˆÈ\]HØÚ]›Ý]HÈ\ÜÈØ[]È[\]CB\œ›Ý]J‹ØÚ]ŠCB™YˆÚ]ÜYÙWÝŒŠ
NƒBˆˆˆ”™[™\ˆÚ][\™˜XÙHÚ]Ø[]œ›ÛHÛÛÚÚYHˆˆƒBˆ—ÝØ[]H™\]Y\Ý˜ÛÛÚÚY\Ë™Ù]
—ØY™\ÜÈŠHÜˆˆƒBˆ™]\›ˆ™[™\—Ý[\]J˜Ú]š[‹—ÝØ[]]—ÝØ[]
CBƒBƒB\œ›Ý]J‹ØZKÜÙ][™ÜÈŠCB™YˆZWÜÙ][™Ü×ÜYÙJ
NƒBˆˆˆ”™[™\ˆRHÙ][™ÜËØÛÛ™šYÝ\˜][ÛˆYÙHÚÝÚ[™È[Ù[[™›ÝšY\ˆÝ]\ÈˆˆƒBˆ™]\›ˆ™[™\—Ý[\]J˜ZWÜÙ][™ÜËš[ŠCBƒBƒBˆÈ8¥ 8¥ 8¥ PÑS•UTÒPÈU“Ô“H8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BˆÈXÙ[˜[^™Y]\ÚXÈ]›Ü›HÚ\™H\\ÝÈØ[ˆ\ØY˜XÚÜÈ[™™XÙZ]™CBˆÈˆ›ÞX[Y\Èœ›ÛH^\È[™\Èœ›ÛH\Ý[™\œËƒBƒB“UTÒP×Ñ’SHHÜËœ]š›Ú[ŠUWÑT‹›]\ÚX×Ü™YÚ\ÝžKšœÛÛˆŠCBƒBƒB™YˆØYÛ]\ÚX×Ü™YÚ\ÝžJ
NƒBˆˆˆ“ØY]\ÚXÈ™YÚ\ÝžHœ›ÛHš[HˆˆƒBˆ™]\›ˆØYÚœÛÛŠUTÒP×Ñ’SKÈ˜XÚÜÈŽˆ×K˜\\ÝÈŽˆßKœ^\ÈŽˆß_JCBƒBƒB™YˆØ]™WÛ]\ÚX×Ü™YÚ\ÝžJ™YÚ\ÝžJNƒBˆˆˆ”Ø]™H]\ÚXÈ™YÚ\ÝžHÈš[HˆˆƒBˆØ]™WÚœÛÛŠUTÒP×Ñ’SK™YÚ\ÝžJCBƒBƒB™Yˆ[œšXÚÝ˜XÚ×ÛYYXJ˜XÚÎˆXÝ
HOˆXÝƒBˆˆˆ‘[œÝ\™H˜XÚÈXÝ[Û˜\šY\È^ÜÙHYYXHT“Èœ›ÛHÝÜ™Y]ËˆˆˆƒBˆYˆ˜XÚË™Ù]
˜]Y[×Ü]ŠH[™›Ý˜XÚË™Ù]
˜]Y[×Ý\›ŠNƒBˆ˜XÚÖÈ˜]Y[×Ý\›—HHˆ‹ÛYYXKÞÝ˜XÚÖÉØ]Y[×Ü]	×_HƒBˆYˆ˜XÚË™Ù]
˜]Y[×Ý\›ŠNƒBˆ˜XÚÖÈ˜]Y[×Ý\›—HH›Ü›X[^™WÛYYXWÝ\›
˜XÚË™Ù]
˜]Y[×Ý\›ŠJCBˆYˆ˜XÚË™Ù]
˜ÛÝ™\—Ü]ŠNƒBˆ˜XÚÖÈ˜ÛÝ™\—Ý\›—HHˆ‹ÛYYXKÞÝ˜XÚÖÉØÛÝ™\—Ü]	×_HƒBˆYˆ˜XÚË™Ù]
˜ÛÝ™\—Ý\›ŠNƒBˆ˜XÚÖÈ˜ÛÝ™\—Ý\›—HH›Ü›X[^™WÛYYXWÝ\›
˜XÚË™Ù]
˜ÛÝ™\—Ý\›ŠJCBˆ™]\›ˆ˜XÚÃBƒBƒB\œ›Ý]J‹Û]\ÚXÈŠCB™Yˆ]\ÚX×ÜYÙJ
NƒBˆˆˆ”™[™\ˆHXÙ[]\ÚXÈ]›Ü›HˆˆƒBˆ™]\›ˆ™[™\—Ý[\]J›]\ÚXËš[ŠCBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜÝ]\ÈŠCB™Yˆ\WÛ]\ÚX×ÜÝ]\Ê
NƒBˆˆˆ“YÚÙZYÚÝ]\È[™Ú[ÛÛœÝ[YYžHHšY]Ù\ˆ]\ÚXÈX‹ˆˆˆƒBƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÜÈHÝ›Üˆ[ˆ™YÚ\ÝžK™Ù]
˜XÚÜÈ‹×JHYˆ™Ù]
œX›\ÚY‹YJWCBˆÝ[Ø\\ÝÈH[Š™YÚ\ÝžK™Ù]
˜\\ÝÈ‹ßJJCBˆÝ[Ý˜XÚÜÈH[Š˜XÚÜÊCBˆÝ[Ü^\ÈHÝ[J[ŠŠH›Üˆˆ[ˆ™YÚ\ÝžK™Ù]
œ^\È‹ßJK˜[Y\Ê
JCBˆÝ[Ü›ÞX[Y\ÈHŒBˆ›Üˆ\\Ý[ˆ™YÚ\ÝžK™Ù]
˜\\ÝÈ‹ßJK˜[Y\Ê
NƒBˆžNƒBˆÝ[Ü›ÞX[Y\È
ÏH›Ø]
\\Ý™Ù]
Ý[ÙX\›š[™ÜÈ‹Œ
JCBˆ^Ù\^Ù\[ÛŽƒBˆÛÛ[YCBƒBˆÛÛ›™XÝYH›ÛÛ
™YÚ\ÝžJHÜˆÜËœ]™^\ÝÊUTÒP×Ñ’SJCBˆ›ÝHHœ™YÚ\ÝžHÛÛ›™XÝYƒBˆYˆ›ÝÛÛ›™XÝYƒBˆ›ÝHH›]\ÚXÈ™YÚ\ÝžHZ\ÜÚ[™ÈƒBˆ[YˆÝ[Ý˜XÚÜÈOHƒBˆ›ÝHHœ™YÚ\ÝžHÛÛ›™XÝY
›È˜XÚÜÈÛÛ™šYÝ\™Y
HƒBƒBˆ™]\›ˆœÛÛšYžJÃBˆ˜ÛÛ›™XÝYŽˆÛÛ›™XÝYBˆ˜\\ÝÈŽˆÝ[Ø\\ÝËBˆ˜XÚÜÈŽˆÝ[Ý˜XÚÜËBˆœ^\ÈŽˆÝ[Ü^\ËBˆœ›ÞX[Y\×ÝˆŽˆ›Ý[™
Ý[Ü›ÞX[Y\ËŠKBˆœÝ]\×Û›ÝHŽˆ›ÝKBˆJKŒBƒBƒB“UTÒP×ÔÑTÔÒSÓ”×Ñ’SHHÜËœ]š›Ú[ŠUWÑT‹›]\ÚX×ÜÙ\ÜÚ[ÛœËšœÛÛˆŠCB“UTÒP×ÑÔ×Ñ’SHHÜËœ]š›Ú[ŠUWÑT‹›]\ÚX×ÙÜ×Ý[[Y]žKšœÛÛˆŠCBƒBƒB™YˆÜ›ÞWÛ]\ÚX×Ü™\]Y\Ý
]ˆÝ‹^[ØYˆXÝ›Û™HH›Û™K[Y[Ý]ˆ[HŠNƒBˆYˆ›Ý‘PQÓÓ“NƒBˆ™]\›ˆ›Û™CBˆYˆPTÕT—ÒS•T“SÕT“œÝ\ÝÚ]
š‹ËÛØØ[ÜÝŠNƒBˆ™]\›ˆ›Û™CBˆžNƒBˆ™\ÜÛœÙHH™\]Y\ÝËœÜÝ
BˆˆžÓPTÕT—ÒS•T“SÕT“^Ü]H‹BˆœÛÛ\^[ØYÜˆßKBˆ[Y[Ý]L‹Bˆ
CBˆ™]\›ˆ™\ÜÛœÙCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆÙÙÙ\‹Ø\›š[™Ê–ÓUTÒP×H›ÞHÈX\Ý\ˆ˜Z[Yˆ	\È‹^ÊCBˆ™]\›ˆ›Û™CBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜÙ\ÜÚ[Û‹ÜÝ\‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×ÜÙ\ÜÚ[Û—ÜÝ\

NƒBˆˆˆƒBˆÝ\]\ÚXÈÙ\ÜÚ[ÛˆÚ]Ü[Û˜[ÔÈ˜XÚÚ[™ËƒBƒBˆ^[ØYƒBˆHY™\ÜÎˆØ[]Y™\ÜÈ
™\]Z\™Y
CBˆH˜XÚ×ÚYˆ˜XÚÈ™Z[™È^YY
Ü[Û˜[
CBˆH\\ÝØY™\ÜÎˆ\\ÝØ[]
Ü[Û˜[
CBˆHÜ×Û]ˆ[š]X[ÔÈ]]YH
Ü[Û˜[
CBˆHÜ×Û™Îˆ[š]X[ÔÈÛ™Ú]YH
Ü[Û˜[
CBˆHÛÝ\˜ÙNˆÙ\ÜÚ[ÛˆÛÝ\˜ÙH
Y˜][ˆ›[Ù[ŠCBƒBˆˆ[YÜ˜][ÛŽˆ˜XÚÜÈ]\ÚXÈ^\È[ˆ]\ÚX×Ü^\ÈX›H›Üˆ[[Y]žCBˆˆˆƒBˆ^[ØYH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆYˆ‘PQÓÓ“NƒBˆ™\ÜÛœÙHHÜ›ÞWÛ]\ÚX×Ü™\]Y\Ý
‹Ø\KÛ]\ÚXËÜÙ\ÜÚ[Û‹ÜÝ\‹^[ØY
CBˆYˆ™\ÜÛœÙH\È›Ý›Û™NƒBˆ™]\›ˆœÛÛšYžJ™\ÜÛœÙKšœÛÛŠ
JK™\ÜÛœÙKœÝ]\×ØÛÙCBƒBˆY™\ÜÈH
^[ØY™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

CBˆ˜XÚ×ÚYH
^[ØY™Ù]
˜XÚ×ÚYŠHÜˆˆŠKœÝš\

CBˆ\\ÝØY™\ÜÈH
^[ØY™Ù]
˜\\ÝØY™\ÜÈŠHÜˆˆŠKœÝš\

CBˆÜ×Û]H^[ØY™Ù]
™Ü×Û]ŠCBˆÜ×Û™ÈH^[ØY™Ù]
™Ü×Û™ÈŠCBƒBˆÙ\ÜÚ[Û—ÚYHˆ“UTÒPË^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBƒBˆÈYØXÞNˆØ]™HÈ”ÓÓˆš[H
˜XÚÝØ\™ÛÛ\]Xš[]JCBˆÙ\ÜÚ[ÛœÈHØYÚœÛÛŠUTÒP×ÔÑTÔÒSÓ”×Ñ’SK×JCBˆÙ\ÜÚ[ÛœË˜\[™
ÃBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆ˜Y™\ÜÈŽˆY™\ÜËBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆ˜\\ÝØY™\ÜÈŽˆ\\ÝØY™\ÜËBˆœÝ\YØ]Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆœÛÝ\˜ÙHŽˆ^[ØY™Ù]
œÛÝ\˜ÙH‹›[Ù[ŠKBˆ\Ù\—ØYÙ[Žˆ™\]Y\ÝšXY\œË™Ù]
•\Ù\‹PYÙ[‹ˆŠKBˆ™Ü×Û]ŽˆÜ×Û]Bˆ™Ü×Û™ÈŽˆÜ×Û™ËBˆJCBˆØ]™WÚœÛÛŠUTÒP×ÔÑTÔÒSÓ”×Ñ’SKÙ\ÜÚ[ÛœÊCBƒBˆÈ‘UÎˆ˜XÚÈ[ˆˆ›ÜˆÔËÓ]\ÚXÈ[[Y]žCBˆYˆ˜XÚ×ÚY[™Y™\ÜÎƒBˆžNƒBˆÝ˜XÚ×Û]\ÚX×Ü^JBˆ˜XÚ×ÚY]˜XÚ×ÚYBˆØ[]ØY™\ÜÏXY™\ÜËBˆ\\ÝØY™\ÜÏX\\ÝØY™\ÜÈÜˆ›Û™KBˆÜ×Û]YÜ×Û]BˆÜ×Û™ÏYÜ×Û™ËBˆ
CBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹Ø\›š[™Êˆ‘˜Z[YÈ˜XÚÈ]\ÚXÈ^H[ˆŽˆÙ_HŠCBƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYKœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYJKŒBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜÙ\ÜÚ[Û‹Ù[™‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×ÜÙ\ÜÚ[Û—Ù[™

NƒBˆˆˆƒBˆ[™]\ÚXÈÙ\ÜÚ[Ûˆ[™™XÛÜ™\[[Ý[ƒBƒBˆ^[ØYƒBˆHÙ\ÜÚ[Û—ÚYˆ]\ÚXÈÙ\ÜÚ[ÛˆQ
™\]Z\™Y
CBˆH™X\ÛÛŽˆ[™™X\ÛÛˆ
Ü[Û˜[Y˜][ˆ›[Ù[ØÛÜÙHŠCBˆH\Ø[[Ý[ˆ\[[Ý[[ˆˆ
Ü[Û˜[Y˜][ˆŒ
CBƒBˆˆ[YÜ˜][ÛŽˆ\]\È]\ÚX×Ü^\È™XÛÜ™Ú]\Ø[[Ý[[™\˜][ÛƒBˆˆˆƒBˆ^[ØYH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆYˆ‘PQÓÓ“NƒBˆ™\ÜÛœÙHHÜ›ÞWÛ]\ÚX×Ü™\]Y\Ý
‹Ø\KÛ]\ÚXËÜÙ\ÜÚ[Û‹Ù[™‹^[ØY
CBˆYˆ™\ÜÛœÙH\È›Ý›Û™NƒBˆ™]\›ˆœÛÛšYžJ™\ÜÛœÙKšœÛÛŠ
JK™\ÜÛœÙKœÝ]\×ØÛÙCBƒBˆÙ\ÜÚ[Û—ÚYH
^[ØY™Ù]
œÙ\ÜÚ[Û—ÚYŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝÙ\ÜÚ[Û—ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆœÙ\ÜÚ[Û—ÚY™\]Z\™YŸJKBƒBˆÈYØXÞNˆ\]H”ÓÓˆš[H
˜XÚÝØ\™ÛÛ\]Xš[]JCBˆÙ\ÜÚ[ÛœÈHØYÚœÛÛŠUTÒP×ÔÑTÔÒSÓ”×Ñ’SK×JCBˆÙ\ÜÚ[Û—Ù›Ý[™H›Û™CBˆ›ÜˆÙ\ÜÚ[Ûˆ[ˆÙ\ÜÚ[ÛœÎƒBˆYˆÙ\ÜÚ[Û‹™Ù]
œÙ\ÜÚ[Û—ÚYŠHOHÙ\ÜÚ[Û—ÚY[™›ÝÙ\ÜÚ[Û‹™Ù]
™[™YØ]ŠNƒBˆ[™YØ]H[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÙ\ÜÚ[Û–È™[™YØ]—HH[™YØ]BˆÙ\ÜÚ[Û–È™[™YÜ™X\ÛÛˆ—HH^[ØY™Ù]
œ™X\ÛÛˆ‹›[Ù[ØÛÜÙHŠCBˆÙ\ÜÚ[Û—Ù›Ý[™HÙ\ÜÚ[ÛƒBˆœ™XZÃBˆØ]™WÚœÛÛŠUTÒP×ÔÑTÔÒSÓ”×Ñ’SKÙ\ÜÚ[ÛœÊCBƒBˆÈ‘UÎˆ\]HˆÚ]\[[Ý[[™\˜][ÛƒBˆYˆÙ\ÜÚ[Û—Ù›Ý[™ƒBˆ˜XÚ×ÚYHÙ\ÜÚ[Û—Ù›Ý[™™Ù]
˜XÚ×ÚYŠCBˆY™\ÜÈHÙ\ÜÚ[Û—Ù›Ý[™™Ù]
˜Y™\ÜÈŠCBˆ\Ø[[Ý[H›Ø]
^[ØY™Ù]
\Ø[[Ý[‹Œ
JCBƒBˆÈØ[Ý[]HÙ\ÜÚ[Ûˆ\˜][ÛƒBˆ\˜][Û—ÜÙXÛÛ™ÈH›Û™CBˆžNƒBˆÝ\YØ]HÙ\ÜÚ[Û—Ù›Ý[™™Ù]
œÝ\YØ]ŠCBˆ[™YØ]HÙ\ÜÚ[Û—Ù›Ý[™™Ù]
™[™YØ]ŠCBˆYˆÝ\YØ][™[™YØ]ƒBˆÝ\Ý[YHH[YK›ZÝ[YJ[YKœÝœ[YJÝ\YØ]‰VKI[KIY	R‰SN‰TÈUÈŠJCBˆ[™Ý[YHH[YK›ZÝ[YJ[YKœÝœ[YJ[™YØ]‰VKI[KIY	R‰SN‰TÈUÈŠJCBˆ\˜][Û—ÜÙXÛÛ™ÈH[
[™Ý[YHHÝ\Ý[YJCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹Ø\›š[™Êˆ‘˜Z[YÈØ[Ý[]HÙ\ÜÚ[Ûˆ\˜][ÛŽˆÙ_HŠCBƒBˆÈ\]H]\ÚXÈ^H™XÛÜ™Ú]\[™\˜][ÛƒBˆYˆ˜XÚ×ÚY[™Y™\ÜÎƒBˆžNƒBˆÝ\]WÛ]\ÚX×Ü^WÝ\
˜XÚ×ÚYY™\ÜË\Ø[[Ý[\˜][Û—ÜÙXÛÛ™ÊCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹Ø\›š[™Êˆ‘˜Z[YÈ\]H]\ÚXÈ^H\[ˆŽˆÙ_HŠCBƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYKœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYJKŒBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÙÜ×Ý[[Y]žH‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×ÙÜ×Ý[[Y]žJ
NƒBˆˆˆƒBˆÝX›Z]ÔÈ[[Y]žH\š[™È]\ÚXÈ^X˜XÚËƒBƒBˆ^[ØYƒBˆHÙ\ÜÚ[Û—ÚYˆ]\ÚXÈÙ\ÜÚ[ÛˆQBˆHY™\ÜÎˆØ[]Y™\ÜÃBˆH˜XÚ×ÚYˆÝ\œ™[H^Z[™È˜XÚÈ
Ü[Û˜[
CBˆH\\ÝØY™\ÜÎˆ\\ÝØ[]
Ü[Û˜[
CBˆH]]YNˆÔÈ]]YH
™\]Z\™Y
CBˆHÛ™Ú]YNˆÔÈÛ™Ú]YH
™\]Z\™Y
CBˆH[]YNˆÔÈ[]YH
Ü[Û˜[
CBˆHÜYYˆÔÈÜYY
Ü[Û˜[
CBˆHXY[™ÎˆÔÈXY[™È
Ü[Û˜[
CBƒBˆˆ[YÜ˜][ÛŽˆÜ™X]\È™]È]\ÚX×Ü^\È[žHÚ]ÔÈÛÛÜ™ÃBˆˆˆƒBˆ^[ØYH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆYˆ‘PQÓÓ“NƒBˆ™\ÜÛœÙHHÜ›ÞWÛ]\ÚX×Ü™\]Y\Ý
‹Ø\KÛ]\ÚXËÙÜ×Ý[[Y]žH‹^[ØY
CBˆYˆ™\ÜÛœÙH\È›Ý›Û™NƒBˆ™]\›ˆœÛÛšYžJ™\ÜÛœÙKšœÛÛŠ
JK™\ÜÛœÙKœÝ]\×ØÛÙCBƒBˆ]]YHH^[ØY™Ù]
›]]YHŠCBˆÛ™Ú]YHH^[ØY™Ù]
›Û™Ú]YHŠCBˆYˆ]]YH\È›Û™HÜˆÛ™Ú]YH\È›Û™NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ›]]YH[™Û™Ú]YH™\]Z\™YŸJKBƒBˆ[žWÚYHˆ“UTÒPËQÔË^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆ×Û›ÝÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÙ\ÜÚ[Û—ÚYH^[ØY™Ù]
œÙ\ÜÚ[Û—ÚYŠHÜˆˆ“TÑTÔË^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆY™\ÜÈH
^[ØY™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

CBˆ˜XÚ×ÚYH^[ØY™Ù]
˜XÚ×ÚYŠCBˆ\\ÝØY™\ÜÈH
^[ØY™Ù]
˜\\ÝØY™\ÜÈŠHÜˆˆŠKœÝš\

CBƒBˆÈZ[ÔÈ[žCBˆ[žHHÃBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆ˜Y™\ÜÈŽˆY™\ÜËBˆ›]]YHŽˆ]]YKBˆ›Û™Ú]YHŽˆÛ™Ú]YKBˆ˜[]YHŽˆ^[ØY™Ù]
˜[]YHŠKBˆœÜYYŽˆ^[ØY™Ù]
œÜYYŠKBˆšXY[™ÈŽˆ^[ØY™Ù]
šXY[™ÈŠKBˆ[Y\Ý[\Žˆ^[ØY™Ù]
[Y\Ý[\ŠHÜˆ×Û›ÝËBˆ™[žWÚYŽˆ[žWÚYBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆCBˆÜ×Ù]HHØYÚœÛÛŠUTÒP×ÑÔ×Ñ’SK×JCBˆÜ×Ù]K˜\[™
[žJCBˆYˆ[ŠÜ×Ù]JHˆLƒBˆÜ×Ù]HHÜ×Ù]VËLL—CBˆØ]™WÚœÛÛŠUTÒP×ÑÔ×Ñ’SKÜ×Ù]JCBƒBˆÈ\ÚHÔÈ]HÚ[›Üˆ[ÕÚZ[ˆ™\šYšXØ][ÛƒBˆ[[Y]žWÜ^[ØYHˆžØY™\ÜßNžÛ]]Y_NžÛÛ™Ú]Y_NžÙ[žK™Ù]
	Ø[]YIË	ÉÊ_NžÙ[žK™Ù]
	ÜÜYY	Ë	ÉÊ_NžÝ×Û›ÝßHƒBˆ[[Y]žWÚ\ÚH\ÚX‹œÚLMŠ[[Y]žWÜ^[ØY™[˜ÛÙJ
JKš^YÙ\Ý

CBƒBˆÈ™XÛÜ™[[Y]žH\ÚÛˆ[ÕÚZ[ˆ›ÜˆTÒPÈ™\šYšXØ][ÛƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆ[ÝÝHÃBˆ\HŽˆš[ÝÝ[[Y]žH‹BˆšÚ[™Žˆ›]\ÚX×ÙÜ×Ý[[Y]žH‹Bˆ˜Ø]YÛÜžHŽˆš[Ý‹Bˆ™œ›ÛHŽˆY™\ÜÈÜˆ˜[›Ûž[[Ý\È‹BˆÈŽˆRWÕÐSUÐQ‘TÔËBˆ˜[[Ý[ŽˆBˆ[[Y]žWÚ\ÚŽˆ[[Y]žWÚ\ÚBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆ[Y\Ý[\Žˆ×Û›ÝËBˆÚYŽˆ[žWÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ—ØY™\ÜÈŽˆY™\ÜËBˆ›Y]HŽˆÃBˆ™]WÝ\HŽˆ›]\ÚX×ÙÜ×Ý[[Y]žH‹Bˆ›]Žˆ]]YKBˆ›™ÈŽˆÛ™Ú]YKBˆ[[Y]žWÚ\ÚŽˆ[[Y]žWÚ\ÚBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆCBˆCBˆÚZ[‹˜\[™
[ÝÝ
CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBƒBˆÈ™XÛÜ™‘H˜Z[š[™ÈÛÛšX][Ûˆ
›Ý]H]H›Üˆ]]Ü[ÝRJCBˆYˆY™\ÜÎƒBˆ™XÛÜ™Ý˜Z[š[™×ØÛÛšX][ÛŠBˆ]šXÙWÚYYˆ“TÕS‘T‹^ØY™\ÜÖÎŒM—_H‹BˆØ[]ØY™\ÜÏXY™\ÜËBˆ]WÝ\OH›]\ÚX×Ý[[Y]žH‹Bˆ]WÜÚ[ÏLKBˆÜ×Ù]O^È›]Žˆ]]YK›™ÈŽˆÛ™Ú]YKœÜYYŽˆ^[ØY™Ù]
œÜYYŠKšXY[™ÈŽˆ^[ØY™Ù]
šXY[™ÈŠ_CBˆ
CBƒBˆÈ˜XÚÈ]\ÚXÈ^H[ˆˆYˆ˜XÚÈ[™›È›ÝšYYBˆYˆ˜XÚ×ÚY[™Y™\ÜÎƒBˆžNƒBˆÝ˜XÚ×Û]\ÚX×Ü^JBˆ˜XÚ×ÚY]˜XÚ×ÚYBˆØ[]ØY™\ÜÏXY™\ÜËBˆ\\ÝØY™\ÜÏX\\ÝØY™\ÜËBˆÜ×Û]Y›Ø]
]]YJKBˆÜ×Û™ÏY›Ø]
Û™Ú]YJKBˆ
CBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹Ø\›š[™Êˆ‘˜Z[YÈ˜XÚÈÔÈ[[Y]žH[ˆŽˆÙ_HŠCBƒBˆÈÛÝ[Ù\ÜÚ[ÛˆÔÈÚ[ÈH™]Ø\™\\Ýœ›ÛH^\ÈÚ[ˆ[›ÝYÚXØÝ[][]CBˆÙ\ÜÚ[Û—ÜÚ[ÈHÝ[JH›ÜˆÈ[ˆÜ×Ù]HYˆË™Ù]
œÙ\ÜÚ[Û—ÚYŠHOHÙ\ÜÚ[Û—ÚY
CBˆ\\ÝÜ™]Ø\™ÜZYHŒBˆVWÔ“ÖPSHHŒHÈˆ\ˆ^KÜÙ\ÜÚ[ÛˆXÚÃBƒBˆÈ]™\žHLÔÈØ[\\È[ˆHÙ\ÜÚ[ÛˆHH^H™]Ø\™È\\ÝBˆYˆÙ\ÜÚ[Û—ÜÚ[Èˆ[™Ù\ÜÚ[Û—ÜÚ[È	HLOH[™\\ÝØY™\ÜÈ[™˜XÚ×ÚYƒBˆžNƒBˆYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆZWØ˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
RWÕÐSUÐQ‘TÔË
JCBˆYˆZWØ˜[[˜ÙHHVWÔ“ÖPSNƒBˆYÙ\–ÐRWÕÐSUÐQ‘TÔ×HH›Ý[™
ZWØ˜[[˜ÙHHVWÔ“ÖPSKŠCBˆYÙ\–Ø\\ÝØY™\Ü×HH›Ý[™
›Ø]
YÙ\‹™Ù]
\\ÝØY™\ÜË
JH
ÈVWÔ“ÖPSKŠCBˆØ]™WÚœÛÛŠQÑT—Ñ’SKYÙ\ŠCBˆ\\ÝÜ™]Ø\™ÜZYHVWÔ“ÖPSCBƒBˆÈ™XÛÜ™\\Ý^H™]Ø\™ÛˆÚZ[ƒBˆ™]Ø\™ÝHÃBˆ\HŽˆ›]\ÚX×Ü›ÞX[H‹BˆšÚ[™Žˆ›]\ÚX×Ü›ÞX[H‹Bˆ˜Ø]YÛÜžHŽˆ›]\ÚX×Ü›ÞX[H‹Bˆ™œ›ÛHŽˆRWÕÐSUÐQ‘TÔËBˆÈŽˆ\\ÝØY™\ÜËBˆ˜[[Ý[ŽˆVWÔ“ÖPSKBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆ[Y\Ý[\Žˆ×Û›ÝËBˆÚYŽˆˆ”VKT‘UÐT‘^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_H‹BˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ—ØY™\ÜÈŽˆ\\ÝØY™\ÜËBˆ››ÝHŽˆˆ”^H›ÞX[Hœ›ÛH]\ÚXÈ[[Y]žHÙ\ÜÚ[Ûˆ‹Bˆ›Y]HŽˆÃBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆœÙ\ÜÚ[Û—ÙÜ×ÜÚ[ÈŽˆÙ\ÜÚ[Û—ÜÚ[ËBˆœ›ÞX[WÝ\HŽˆœ^WÜ™]Ø\™‹BˆœÛÛÜÛÝ\˜ÙHŽˆRWÕÐSU‹Bˆ›\Ý[™\ˆŽˆY™\ÜËBˆCBˆCBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆÚZ[‹˜\[™
™]Ø\™Ý
CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆ\œÚ\ÝÛ›Ü›X[^™YÝ
™]Ø\™Ý
CBˆÙÙÙ\‹š[™›Êˆ–ÓUTÒP×ÕSSQU–WH^H™]Ø\™ÔVWÔ“ÖPS_HˆÈ\\ÝØ\\ÝØY™\ÜßH
Ù\ÜÚ[ÛˆÜÙ\ÜÚ[Û—ÚYKÜÙ\ÜÚ[Û—ÜÚ[ßHÚ[ÊHŠCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹Ø\›š[™Êˆ‘˜Z[YÈ^H^H›ÞX[NˆÙ_HŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ™[žWÚYŽˆ[žWÚYBˆœÙ\ÜÚ[Û—ÚYŽˆÙ\ÜÚ[Û—ÚYBˆ[[Y]žWÚ\ÚŽˆ[[Y]žWÚ\ÚBˆœÙ\ÜÚ[Û—ÙÜ×ÜÚ[ÈŽˆÙ\ÜÚ[Û—ÜÚ[ËBˆ˜\\ÝÜ™]Ø\™ÜZYŽˆ\\ÝÜ™]Ø\™ÜZYBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÝ˜XÚÜÈŠCB™Yˆ\WÛ]\ÚX×Ý˜XÚÜ×ØÛÛ\XÝ

NƒBˆˆˆÛÛ\XÝ[X\È›ÜˆHŒH˜XÚÜÈ[™Ú[ˆ[Ø^\È™]\›œÈ˜[Y”ÓÓ‹ˆˆˆƒBˆžNƒBˆ[Z]H[
™\]Y\Ý˜\™ÜË™Ù]
›[Z]‹JJCBˆ^Ù\^Ù\[ÛŽƒBˆ[Z]HCBƒBˆžNƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÜÈHÙ[œšXÚÝ˜XÚ×ÛYYXJ
H›Üˆ[ˆ™YÚ\ÝžK™Ù]
˜XÚÜÈ‹×JHYˆ™Ù]
œX›\ÚY‹YJWCBˆ˜XÚÜËœÛÜ
Ù^O[[X™Hˆ™Ù]
\ØYYØ]‹ˆŠK™]™\œÙOUYJCBˆ›Üˆ[ˆ˜XÚÜÎƒBˆÈœ^WØÛÝ[—HH[Š™YÚ\ÝžK™Ù]
œ^\È‹ßJK™Ù]
™Ù]
šYŠK×JJCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYKœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹˜XÚÜÈŽˆ˜XÚÜÖÎ›[Z]KÝ[Žˆ[Š˜XÚÜÊ_JKŒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹™^Ù\[ÛŠ‘˜Z[YÈØY]\ÚXÈ˜XÚÜÈŠCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK˜XÚÜÈŽˆ×KÝ[Žˆ™\œ›ÜˆŽˆÝŠJ_JKŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÛ]\ÚXËÝ˜XÚÜÈŠCB™Yˆ\WÝŒWÛ]\ÚX×Ý˜XÚÜÊ
NƒBˆˆˆ‘Ù][X›\ÚY˜XÚÜËˆ[Ø^\È™]\›œÈ˜[Y”ÓÓ‹ˆˆˆƒBˆžNƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÜÈHÙ[œšXÚÝ˜XÚ×ÛYYXJ
H›Üˆ[ˆ™YÚ\ÝžK™Ù]
˜XÚÜÈ‹×JHYˆ™Ù]
œX›\ÚY‹YJWCBˆÈY^HÛÝ[ÃBˆ›Üˆ˜XÚÈ[ˆ˜XÚÜÎƒBˆ˜XÚÖÈœ^WØÛÝ[—HH[Š™YÚ\ÝžK™Ù]
œ^\È‹ßJK™Ù]
˜XÚË™Ù]
šYŠK×JJCBˆÈÛÜžH™]Ù\Ýš\œÝBˆ˜XÚÜËœÛÜ
Ù^O[[X™Hˆ™Ù]
\ØYYØ]‹ˆŠK™]™\œÙOUYJCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹˜XÚÜÈŽˆ˜XÚÜßJKŒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹™^Ù\[ÛŠ‘˜Z[YÈØYŒH]\ÚXÈ˜XÚÜÈŠCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹˜XÚÜÈŽˆ×K™\œ›ÜˆŽˆÝŠJ_JKŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÛ]\ÚXËÝ˜XÚÜËÝ™[™[™ÈŠCB\œ›Ý]J‹Ø\KÛ]\ÚXËÝ˜XÚÜËÝ™[™[™ÈŠCB™Yˆ\WÝŒWÛ]\ÚX×Ý™[™[™Ê
NƒBˆˆˆ‘Ù]™[™[™È˜XÚÜÈ
[ÜÝ^\È[ˆ\ÝÈ^\ÊKˆ[Ø^\È™]\›œÈ˜[Y”ÓÓ‹ˆˆˆƒBˆžNƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÜÈHÙ[œšXÚÝ˜XÚ×ÛYYXJ
H›Üˆ[ˆ™YÚ\ÝžK™Ù]
˜XÚÜÈ‹×JHYˆ™Ù]
œX›\ÚY‹YJWCBƒBˆÈØ[Ý[]H™XÙ[^HÛÝ[ÃBˆÙYZ×ØYÛÈH[YK[YJ
HH
È
ˆ
ˆŒ
ˆŒ
CBˆ›Üˆ˜XÚÈ[ˆ˜XÚÜÎƒBˆ™XÙ[Ü^\ÈHÜ›Üˆ[ˆ™YÚ\ÝžK™Ù]
œ^\È‹ßJK™Ù]
˜XÚË™Ù]
šYŠK×JCBˆYˆ›Ø]
™Ù]
[Y\Ý[\‹
JHˆÙYZ×ØYÛ×CBˆ˜XÚÖÈœ™XÙ[Ü^\È—HH[Š™XÙ[Ü^\ÊCBˆ˜XÚÖÈœ^WØÛÝ[—HH[Š™YÚ\ÝžK™Ù]
œ^\È‹ßJK™Ù]
˜XÚË™Ù]
šYŠK×JJCBƒBˆÈÛÜžH™XÙ[^\ÃBˆ˜XÚÜËœÛÜ
Ù^O[[X™Hˆ™Ù]
œ™XÙ[Ü^\È‹
K™]™\œÙOUYJCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹˜XÚÜÈŽˆ˜XÚÜÖÎŒŒ_JKŒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹™^Ù\[ÛŠ‘˜Z[YÈØY™[™[™È˜XÚÜÈŠCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹˜XÚÜÈŽˆ×K™\œ›ÜˆŽˆÝŠJ_JKŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÛ]\ÚXËØ\\ÝÏ\\ÝØY™\ÜÏˆŠCB\œ›Ý]J‹Ø\KÛ]\ÚXËØ\\ÝÏ\\ÝØY™\ÜÏˆŠCB™Yˆ\WÝŒWÛ]\ÚX×Ø\\Ý
\\ÝØY™\ÜÊNƒBˆˆˆ‘Ù]\\Ý›Ùš[H[™˜XÚÜÈˆˆƒBˆYˆ›Ý˜[Y]WÝ—ØY™\ÜÊ\\ÝØY™\ÜÊNƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[YY™\ÜÈŸJKBƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ\\ÝH™YÚ\ÝžVÈ˜\\ÝÈ—K™Ù]
\\ÝØY™\ÜËßJCBˆ˜XÚÜÈHÙ[œšXÚÝ˜XÚ×ÛYYXJ
H›Üˆ[ˆ™YÚ\ÝžVÈ˜XÚÜÈ—HYˆ™Ù]
˜\\ÝØY™\ÜÈŠHOH\\ÝØY™\Ü×CBƒBˆÈØ[Ý[]HÝ]ÃBˆÝ[Ü^\ÈHÝ[J[Š™YÚ\ÝžVÈœ^\È—K™Ù]
ÈšY—K×JJH›Üˆ[ˆ˜XÚÜÊCBˆÝ[ÙX\›š[™ÜÈH›Ø]
\\Ý™Ù]
Ý[ÙX\›š[™ÜÈ‹
JCBƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ˜\\ÝŽˆ\\ÝBˆ˜XÚÜÈŽˆ˜XÚÜËBˆœÝ]ÈŽˆÃBˆÝ[Ý˜XÚÜÈŽˆ[Š˜XÚÜÊKBˆÝ[Ü^\ÈŽˆÝ[Ü^\ËBˆÝ[ÙX\›š[™Ü×ÝˆŽˆÝ[ÙX\›š[™ÜÃBˆCBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÛ]\ÚXËÜ™YÚ\Ý\—Ø\\Ý‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÛ]\ÚX×Ü™YÚ\Ý\—Ø\\Ý

NƒBˆˆˆ”™YÚ\Ý\ˆ\È[ˆ\\ÝÛˆH]›Ü›HˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆY™\ÜÈH
]K™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

CBˆ\\ÝÛ˜[YHH
]K™Ù]
›˜[YHŠHÜˆˆŠKœÝš\

CBˆš[ÈH
]K™Ù]
˜š[ÈŠHÜˆˆŠKœÝš\

CBƒBˆYˆ›ÝY™\ÜÈÜˆ›Ý˜[Y]WÝ—ØY™\ÜÊY™\ÜÊNƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[YˆY™\ÜÈŸJKBƒBˆYˆ›Ý\\ÝÛ˜[YHÜˆ[Š\\ÝÛ˜[YJHŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ\\Ý˜[YH™\]Z\™Y
Z[ˆˆÚ\œÊHŸJKBƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBƒBˆÈÚXÚÈYˆ[™XYH™YÚ\Ý\™YBˆYˆY™\ÜÈ[ˆ™YÚ\ÝžVÈ˜\\ÝÈ—NƒBˆÈ\]H›Ùš[CBˆ™YÚ\ÝžVÈ˜\\ÝÈ—VØY™\Ü×VÈ›˜[YH—HH\\ÝÛ˜[YCBˆ™YÚ\ÝžVÈ˜\\ÝÈ—VØY™\Ü×VÈ˜š[È—HHš[ÃBˆ[ÙNƒBˆÈ™]È™YÚ\Ý˜][ÛƒBˆ™YÚ\ÝžVÈ˜\\ÝÈ—VØY™\Ü×HHÃBˆ˜Y™\ÜÈŽˆY™\ÜËBˆ›˜[YHŽˆ\\ÝÛ˜[YKBˆ˜š[ÈŽˆš[ËBˆœ™YÚ\Ý\™YØ]Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆÝ[ÙX\›š[™ÜÈŽˆBˆ™\šYšYYŽˆ˜[ÙCBˆCBƒBˆØ]™WÛ]\ÚX×Ü™YÚ\ÝžJ™YÚ\ÝžJCBˆÙÙÙ\‹š[™›Êˆ\\Ý™YÚ\Ý\™YÝ\]YˆØ\\ÝÛ˜[Y_H
ØY™\ÜßJHŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ˜\\ÝŽˆ™YÚ\ÝžVÈ˜\\ÝÈ—VØY™\Ü×CBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÛ]\ÚXËÝ˜[œÙ™\—Ø\\ÝØY™\ÜÈ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÛ]\ÚX×Ý˜[œÙ™\—Ø\\ÝØY™\ÜÊ
NƒBˆˆˆ•˜[œÙ™\ˆ\\Ý›Ùš[H[™˜XÚÜÈœ›ÛHÛ
YØXÞJHY™\ÜÈÈ™]È
ZYÜ˜]Y
HØ[]ƒBˆ™\]Z\™\È›ÛÙˆÙˆZYÜ˜][ÛŽˆÛ[™™]ÈY™\ÜÙ\È]\Ý^\Ý[ˆHØ[]ÝŒWÛZYÜ˜][ÛˆX\ƒBˆHØ[\ˆ]\Ý]][XØ]H\ÈH‘UÈY™\ÜÈ\Ú[™ÈHØ[]ŒHÚYÛ™Y\™\]Y\Ý›Ü›X]ˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆÛØY™\ÜÈH
]K™Ù]
›ÛØY™\ÜÈŠHÜˆˆŠKœÝš\

CBˆ™]×ØY™\ÜÈH
]K™Ù]
›™]×ØY™\ÜÈŠHÜˆˆŠKœÝš\

CBƒBˆYˆ›ÝÛØY™\ÜÈÜˆ›Ý˜[Y]WÝ—ØY™\ÜÊÛØY™\ÜÊNƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[YÛØY™\ÜÈŸJKBˆYˆ›Ý™]×ØY™\ÜÈÜˆ›Ý˜[Y]WÝ—ØY™\ÜÊ™]×ØY™\ÜÊNƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[Y™]×ØY™\ÜÈŸJKBˆYˆÛØY™\ÜÈOH™]×ØY™\ÜÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆY™\ÜÙ\È\™HHØ[YHŸJKBƒBˆÈ™\šYžHZYÜ˜][Ûˆ™XÛÜ™[šÜÈ\ÙHÛÈY™\ÜÙ\ÃBˆZYÜ˜][Û—Ü™XÈHÛØYÝØ[]ÝŒWÛZYÜ˜][Û—Ü™XÛÜ™
ÛØY™\ÜË™]×ØY™\ÜÊCBˆYˆ›ÝZYÜ˜][Û—Ü™XÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“›È™\šYšYYZYÜ˜][Ûˆ™XÛÜ™›Ý[™›Üˆ\ÙHY™\ÜÙ\ÈŸJKÃBƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ\\ÝÈH™YÚ\ÝžK™Ù]
˜\\ÝÈ‹ßJCBˆ˜XÚÜÈH™YÚ\ÝžK™Ù]
˜XÚÜÈ‹×JCBƒBˆYˆÛØY™\ÜÈ›Ý[ˆ\\ÝÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“ÛY™\ÜÈ\È›È\\Ý›Ùš[HŸJKBƒBˆYˆ™]×ØY™\ÜÈ[ˆ\\ÝÎƒBˆÈY\™ÙNˆÙY\™]ÈY™\ÜÈ›Ùš[H]YÛX\›š[™ÜÃBˆÛÙX\›š[™ÜÈH›Ø]
\\ÝÖÛÛØY™\Ü×K™Ù]
Ý[ÙX\›š[™ÜÈ‹
JCBˆ\\ÝÖÛ™]×ØY™\Ü×VÈÝ[ÙX\›š[™ÜÈ—HH›Ø]
\\ÝÖÛ™]×ØY™\Ü×K™Ù]
Ý[ÙX\›š[™ÜÈ‹
JH
ÈÛÙX\›š[™ÜÃBˆ[\\ÝÖÛÛØY™\Ü×CBˆ[ÙNƒBˆÈ[Ý™H\\Ý›Ùš[HÈ™]ÈY™\ÜÃBˆ›Ùš[HH\\ÝËœÜ
ÛØY™\ÜÊCBˆ›Ùš[VÈ˜Y™\ÜÈ—HH™]×ØY™\ÜÃBˆ›Ùš[VÈ›ZYÜ˜]YÙœ›ÛH—HHÛØY™\ÜÃBˆ\\ÝÖÛ™]×ØY™\Ü×HH›Ùš[CBƒBˆÈ\]H[˜XÚÜÃBˆ\]YÝ˜XÚÜÈHBˆ›Üˆ˜XÚÈ[ˆ˜XÚÜÎƒBˆYˆ˜XÚË™Ù]
˜\\ÝØY™\ÜÈŠHOHÛØY™\ÜÎƒBˆ˜XÚÖÈ˜\\ÝØY™\ÜÈ—HH™]×ØY™\ÜÃBˆ\]YÝ˜XÚÜÈ
ÏHCBƒBˆ™YÚ\ÝžVÈ˜\\ÝÈ—HH\\ÝÃBˆ™YÚ\ÝžVÈ˜XÚÜÈ—HH˜XÚÜÃBˆØ]™WÛ]\ÚX×Ü™YÚ\ÝžJ™YÚ\ÝžJCBƒBˆÈ˜[œÙ™\ˆ‘HÛÝ\œÙ\ÈXXÚ\ˆÝÛ™\œÚ\BˆÛÝ\œÙ\×Ý\]YHÝ˜[œÙ™\—ØÛÝ\œÙWÝXXÚ\ŠÛØY™\ÜË™]×ØY™\ÜÊCBƒBˆÙÙÙ\‹š[™›Êˆ\\ÝY™\ÜÈ˜[œÙ™\œ™YˆÛÛØY™\ÜßHOˆÛ™]×ØY™\ÜßH
Ý\]YÝ˜XÚÜßH˜XÚÜËØÛÝ\œÙ\×Ý\]YHÛÝ\œÙ\ÊHŠCBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ˜XÚÜ×Ý\]YŽˆ\]YÝ˜XÚÜËBˆ˜ÛÝ\œÙ\×Ý\]YŽˆÛÝ\œÙ\×Ý\]YBˆJKŒBƒBƒB™YˆÝ˜[œÙ™\—ØÛÝ\œÙWÝXXÚ\ŠÛØY™\ÜÎˆÝ‹™]×ØY™\ÜÎˆÝŠHOˆ[ƒBˆˆˆ•\]HXXÚ\‹ØÜ™X]ÜˆšY[[ˆ[‘HÛÝ\œÙ\Èœ›ÛHÛÈ™]ÈY™\ÜËˆ™]\›œÈÛÝ[\]YˆˆˆƒBˆžNƒBˆÛÝ\œÙ\×Ùš[HHÜËœ]š›Ú[ŠUWÑT‹˜ÛÝ\œÙ\ËšœÛÛˆŠCBˆYˆ›ÝÜËœ]™^\ÝÊÛÝ\œÙ\×Ùš[JNƒBˆ™]\›ˆBˆÚ]Ü[ŠÛÝ\œÙ\×Ùš[Kœˆ‹[˜ÛÙ[™ÏH]‹NŠH\ÈŽƒBˆÛÝ\œÙ\×Ù]HHœÛÛ‹›ØY
ŠCBˆ\]YHBˆÛÝ\œÙ\×Û\ÝHÛÝ\œÙ\×Ù]HYˆ\Ú[œÝ[˜ÙJÛÝ\œÙ\×Ù]K\Ý
H[ÙHÛÝ\œÙ\×Ù]K™Ù]
˜ÛÝ\œÙ\È‹×JCBˆ›ÜˆÛÝ\œÙH[ˆÛÝ\œÙ\×Û\ÝƒBˆYˆÛÝ\œÙK™Ù]
XXÚ\ˆŠHOHÛØY™\ÜÎƒBˆÛÝ\œÙVÈXXÚ\ˆ—HH™]×ØY™\ÜÃBˆ\]Y
ÏHCBˆYˆÛÝ\œÙK™Ù]
˜Ü™X]YØžHŠHOHÛØY™\ÜÎƒBˆÛÝ\œÙVÈ˜Ü™X]YØžH—HH™]×ØY™\ÜÃBˆYˆ\]YƒBˆYˆ\Ú[œÝ[˜ÙJÛÝ\œÙ\×Ù]K\Ý
NƒBˆÚ]Ü[ŠÛÝ\œÙ\×Ùš[KÈ‹[˜ÛÙ[™ÏH]‹NŠH\ÈŽƒBˆœÛÛ‹™[\
ÛÝ\œÙ\×Û\Ý‹[™[L‹[œÝ\™WØ\ØÚZOQ˜[ÙJCBˆ[ÙNƒBˆÛÝ\œÙ\×Ù]VÈ˜ÛÝ\œÙ\È—HHÛÝ\œÙ\×Û\ÝBˆÚ]Ü[ŠÛÝ\œÙ\×Ùš[KÈ‹[˜ÛÙ[™ÏH]‹NŠH\ÈŽƒBˆœÛÛ‹™[\
ÛÝ\œÙ\×Ù]K‹[™[L‹[œÝ\™WØ\ØÚZOQ˜[ÙJCBˆ™]\›ˆ\]YBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹Ø\›š[™Êˆ–Õ˜[œÙ™\ÛÝ\œÙUXXÚ\—HÙ_HŠCBˆ™]\›ˆBƒBƒB\œ›Ý]J‹Ø\KÝŒKÛ]\ÚXËÝ\ØY‹Y]ÙÏVÈ”ÔÕ—JCB\œ›Ý]J‹Ø\KÛ]\ÚXËÝ\ØY‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÛ]\ÚX×Ý\ØY

NƒBˆˆˆ•\ØYH™]È˜XÚÈˆˆƒBˆÈ[™H›Ü›H]CBˆ\\ÝØY™\ÜÈH
™\]Y\Ý™›Ü›K™Ù]
˜\\ÝØY™\ÜÈŠHÜˆˆŠKœÝš\

CBˆ]HH
™\]Y\Ý™›Ü›K™Ù]
]HŠHÜˆˆŠKœÝš\

CBˆÙ[œ™HH
™\]Y\Ý™›Ü›K™Ù]
™Ù[œ™HŠHÜˆ“Ý\ˆŠKœÝš\

CBˆ\ØÜš\[ÛˆH
™\]Y\Ý™›Ü›K™Ù]
™\ØÜš\[ÛˆŠHÜˆˆŠKœÝš\

CBˆÝ]\ÈH
™\]Y\Ý™›Ü›K™Ù]
œÝ]\ÈŠHÜˆœX›\ÚYŠKœÝš\

K›ÝÙ\Š
CBˆ˜]×Ü^[\ÝÚYÈH™\]Y\Ý™›Ü›K™Ù]\Ý
œ^[\ÝÚYÈŠHÜˆ×CBˆYˆ›Ý˜]×Ü^[\ÝÚYÎƒBˆ˜]×Ý˜[YHH
™\]Y\Ý™›Ü›K™Ù]
œ^[\ÝÚYÈŠHÜˆˆŠKœÝš\

CBˆYˆ˜]×Ý˜[YNƒBˆ˜]×Ü^[\ÝÚYÈHÜYœÝš\

H›ÜˆY[ˆ˜]×Ý˜[YKœÜ]
‹ŠHYˆYœÝš\

WCBƒBˆYˆ›Ý\\ÝØY™\ÜÈÜˆ›Ý˜[Y]WÝ—ØY™\ÜÊ\\ÝØY™\ÜÊNƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[Y\\ÝY™\ÜÈŸJKBƒBˆYˆ›Ý]HÜˆ[Š]JHŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ•˜XÚÈ]H™\]Z\™YŸJKBƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBƒBˆÈÚXÚÈYˆ\\Ý\È™YÚ\Ý\™YBˆYˆ\\ÝØY™\ÜÈ›Ý[ˆ™YÚ\ÝžVÈ˜\\ÝÈ—NƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ”X\ÙH™YÚ\Ý\ˆ\È[ˆ\\Ýš\œÝŸJKBƒBˆÈ[™H]Y[Èš[CBˆYˆ˜]Y[Èˆ›Ý[ˆ™\]Y\Ý™š[\ÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ]Y[Èš[H™\]Z\™YŸJKBƒBˆ]Y[×Ùš[HH™\]Y\Ý™š[\ÖÈ˜]Y[È—CBˆYˆ›Ý]Y[×Ùš[K™š[[˜[YNƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ‘[\Hš[[˜[YHŸJKBƒBˆÈ˜[Y]Hš[H\CBˆ[ÝÙYÙ^[œÚ[ÛœÈHÉË›\ÉË	ËØ]‰Ë	Ë›ÙÙÉË	Ë™›XÉË	Ë›MIßCBˆ^HÜËœ]œÜ]^
ÙXÝ\™WÙš[[˜[YJ]Y[×Ùš[K™š[[˜[YJJVÌWK›ÝÙ\Š
CBˆYˆ^›Ý[ˆ[ÝÙYÙ^[œÚ[ÛœÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆˆ’[˜[Yš[H\Kˆ[ÝÙYˆÉË	Ëš›Ú[Š[ÝÙYÙ^[œÚ[ÛœÊ_HŸJKBƒBˆžNƒBˆÈÙ[™\˜]H˜XÚÈQBˆ˜XÚ×ÚYHˆ•PÒË^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBƒBˆÈØ]™H]Y[Èš[H[ˆ\œÚ\Ý[YYXH›Û[YCBˆ]Y[×Ùš[[˜[YHHˆžÝ˜XÚ×ÚY^Ù^HƒBˆ]Y[×Ü™[]]™HHÜËœ]š›Ú[Š›]\ÚX×Ø]Y[È‹]Y[×Ùš[[˜[YJCBˆ]Y[×Ùš[KœØ]™JÜËœ]š›Ú[ŠQQPWÑT‹]Y[×Ü™[]]™JJCBƒBˆÈ[™HÛÝ™\ˆ\Yˆ›ÝšYY
ÝÜ™Y\È˜XÚ×ÚY‹šœÈ[™\ˆ]\ÚX×ØÛÝ™\œÊCBˆÛÝ™\—Ü™[]]™HH›Û™CBˆYˆ˜ÛÝ™\ˆˆ[ˆ™\]Y\Ý™š[\ÎƒBˆÛÝ™\—Ùš[HH™\]Y\Ý™š[\ÖÈ˜ÛÝ™\ˆ—CBˆYˆÛÝ™\—Ùš[K™š[[˜[YNƒBˆÛÝ™\—Ùš[[˜[YHHˆžÝ˜XÚ×ÚYKšœÈƒBˆÛÝ™\—Ü™[]]™HHÜËœ]š›Ú[Š›]\ÚX×ØÛÝ™\œÈ‹ÛÝ™\—Ùš[[˜[YJCBˆÛÝ™\—Ùš[KœØ]™JÜËœ]š›Ú[ŠQQPWÑT‹ÛÝ™\—Ü™[]]™JJCBƒBˆÈÜ™X]H˜XÚÈ[žCBˆX›\ÚYHÝ]\ÈOHœX›\ÚYƒBˆ˜XÚÈHÃBˆšYŽˆ˜XÚ×ÚYBˆ]HŽˆ]KBˆ˜\\ÝØY™\ÜÈŽˆ\\ÝØY™\ÜËBˆ˜\\ÝÛ˜[YHŽˆ™YÚ\ÝžVÈ˜\\ÝÈ—VØ\\ÝØY™\Ü×VÈ›˜[YH—KBˆ™Ù[œ™HŽˆÙ[œ™KBˆ™\ØÜš\[ÛˆŽˆ\ØÜš\[Û‹Bˆ˜]Y[×Ü]Žˆ]Y[×Ü™[]]™KBˆ˜]Y[×Ý\›Žˆˆ‹ÛYYXKÞØ]Y[×Ü™[]]™_H‹Bˆ˜ÛÝ™\—Ü]ŽˆÛÝ™\—Ü™[]]™KBˆ˜ÛÝ™\—Ý\›Žˆˆ‹ÛYYXKÞØÛÝ™\—Ü™[]]™_HˆYˆÛÝ™\—Ü™[]]™H[ÙH›Û™KBˆ\ØYYØ]Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆœÝ]\ÈŽˆœX›\ÚYˆYˆX›\ÚY[ÙH™˜Y‹BˆœX›\ÚYŽˆX›\ÚYBˆ\×ÝÝ[ŽˆBˆCBƒBˆ™YÚ\ÝžVÈ˜XÚÜÈ—K˜\[™
˜XÚÊCBˆ™YÚ\ÝžVÈœ^\È—VÝ˜XÚ×ÚYHH×CBˆØ]™WÛ]\ÚX×Ü™YÚ\ÝžJ™YÚ\ÝžJCBƒBˆÙÙÙ\‹š[™›Êˆ•˜XÚÈ\ØYYˆÝ]_HžHÜ™YÚ\ÝžVÉØ\\ÝÉ×VØ\\ÝØY™\Ü×VÉÛ˜[YI×_HŠCBƒBˆ^[\ÝÚYÈHÜY›ÜˆY[ˆ˜]×Ü^[\ÝÚYÈYˆYCBˆ›Üˆ^[\ÝÚY[ˆ^[\ÝÚYÎƒBˆžNƒBˆØYÝ˜XÚ×Ý×Ü^[\Ý
^[\ÝÚY˜XÚ×ÚY\\ÝØY™\ÜÊCBˆ^Ù\^Ù\[Ûˆ\ÈYÙ\œ›ÜŽƒBˆÙÙÙ\‹Ø\›š[™Êˆ‘˜Z[YÈY˜XÚÈÝ˜XÚ×ÚYHÈ^[\ÝÜ^[\ÝÚYNˆØYÙ\œ›ÜŸHŠCBƒBˆ˜XÚÈH[œšXÚÝ˜XÚ×ÛYYXJ˜XÚÊCBˆ˜XÚÖÈœ^WØÛÝ[—HHBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ˜XÚÈŽˆ˜XÚÃBˆJKŒCBƒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹™\œ›ÜŠˆ•˜XÚÈ\ØY\œ›ÜŽˆÙ_H‹^×Ú[™›ÏUYJCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙKœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆˆ•\ØY˜Z[YˆÜÝŠJ_HŸJKLBƒBƒB\œ›Ý]J‹Ø\KÝŒKÛ]\ÚXËÜ^KÏ˜XÚ×ÚYˆ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÛ]\ÚX×Ü^J˜XÚ×ÚY
NƒBˆˆˆ”™XÛÜ™H˜XÚÈ^H[™^H›ÞX[HÈ\\ÝˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ\Ý[™\—ØY™\ÜÈH
]K™Ù]
›\Ý[™\—ØY™\ÜÈŠHÜˆˆŠKœÝš\

CBƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÈH™^

›Üˆ[ˆ™YÚ\ÝžVÈ˜XÚÜÈ—HYˆÈšY—HOH˜XÚ×ÚY
K›Û™JCBƒBˆYˆ›Ý˜XÚÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ•˜XÚÈ›Ý›Ý[™ŸJKBƒBˆÈ™XÛÜ™^CBˆ^HHÃBˆ›\Ý[™\ˆŽˆ\Ý[™\—ØY™\ÜÈÜˆ˜[›Ûž[[Ý\È‹Bˆ[Y\Ý[\Žˆ[YK[YJ
KBˆ™]][YHŽˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆCBƒBˆYˆ˜XÚ×ÚY›Ý[ˆ™YÚ\ÝžVÈœ^\È—NƒBˆ™YÚ\ÝžVÈœ^\È—VÝ˜XÚ×ÚYHH×CBˆ™YÚ\ÝžVÈœ^\È—VÝ˜XÚ×ÚYK˜\[™
^JCBƒBˆÈ^H›ÞX[H
ŒHˆ\ˆ^Hœ›ÛH]›Ü›H[™
CBˆVWÔ“ÖPSHHŒCBˆ\\ÝØY™\ÜÈH˜XÚÖÈ˜\\ÝØY™\ÜÈ—CBƒBˆžNƒBˆYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆZWØ˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
RWÕÐSUÐQ‘TÔË
JCBƒBˆYˆZWØ˜[[˜ÙHHVWÔ“ÖPSNƒBˆÈ^H\\Ýœ›ÛHRHØ[]BˆYÙ\–ÐRWÕÐSUÐQ‘TÔ×HH›Ý[™
ZWØ˜[[˜ÙHHVWÔ“ÖPSKŠCBˆYÙ\–Ø\\ÝØY™\Ü×HH›Ý[™
›Ø]
YÙ\‹™Ù]
\\ÝØY™\ÜË
JH
ÈVWÔ“ÖPSKŠCBˆØ]™WÚœÛÛŠQÑT—Ñ’SKYÙ\ŠCBƒBˆÈ\]H\\ÝX\›š[™ÜÃBˆYˆ\\ÝØY™\ÜÈ[ˆ™YÚ\ÝžVÈ˜\\ÝÈ—NƒBˆ™YÚ\ÝžVÈ˜\\ÝÈ—VØ\\ÝØY™\Ü×VÈÝ[ÙX\›š[™ÜÈ—HHBˆ›Ø]
™YÚ\ÝžVÈ˜\\ÝÈ—VØ\\ÝØY™\Ü×K™Ù]
Ý[ÙX\›š[™ÜÈ‹
JH
ÈVWÔ“ÖPSCBƒBˆÈ‹MYÎˆ™XÛÜ™^H›ÞX[H\ÈÛ‹XÚZ[ˆ˜[œØXÝ[Ûˆ›ÜˆØ[]\ÝÜžCBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆHÃBˆ\HŽˆ›]\ÚX×Ü›ÞX[H‹BˆšÚ[™Žˆ›]\ÚX×Ü›ÞX[H‹Bˆ˜Ø]YÛÜžHŽˆ›]\ÚX×Ü›ÞX[H‹Bˆ™œ›ÛHŽˆRWÕÐSUÐQ‘TÔËBˆÈŽˆ\\ÝØY™\ÜËBˆ˜[[Ý[ŽˆVWÔ“ÖPSKBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆ˜XÚ×Ý]HŽˆ˜XÚË™Ù]
]H‹•[]YŠKBˆ˜\\ÝÛ˜[YHŽˆ˜XÚË™Ù]
˜\\ÝÛ˜[YH‹•[šÛ›ÝÛˆ\\ÝŠKBˆ[Y\Ý[\Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆÚYŽˆˆ“UTÒPËTVK^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_H‹BˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ››ÝHŽˆˆ“]\ÚXÈÛÛX\›š[™ÜÎˆÝ˜XÚË™Ù]
	Ý]IË	Õ[]Y	Ê_H
^HÞÛ[Š™YÚ\ÝžVÉÜ^\É×K™Ù]
˜XÚ×ÚY×JJ_JH‹Bˆ›Y]HŽˆÃBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆ˜XÚ×Ý]HŽˆ˜XÚË™Ù]
]HŠKBˆœ^WÛ[X™\ˆŽˆ[Š™YÚ\ÝžVÈœ^\È—K™Ù]
˜XÚ×ÚY×JJKBˆœ›ÞX[WÝ\HŽˆœ^WÜ™]Ø\™‹BˆœÛÛÜÛÝ\˜ÙHŽˆRWÕÐSUƒBˆCBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆ\]WÛ\ÝØ›ØÚÊ\×Ø›ØÚÏQ˜[ÙJCBƒBˆ^VÈœ›ÞX[WÜZY—HHVWÔ“ÖPSCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹Ø\›š[™Êˆ”›ÞX[H^[Y[˜Z[YˆÙ_HŠCBƒBˆØ]™WÛ]\ÚX×Ü™YÚ\ÝžJ™YÚ\ÝžJCBƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆœ^WØÛÝ[Žˆ[Š™YÚ\ÝžVÈœ^\È—K™Ù]
˜XÚ×ÚY×JJKBˆœ›ÞX[WÜZYŽˆ^K™Ù]
œ›ÞX[WÜZY‹
CBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^KÏ˜XÚ×ÚYˆ‹Y]ÙÏVÈ‘ÑU‹”ÔÕ—JCB™Yˆ\WÛ]\ÚX×Ü^J˜XÚ×ÚY
NƒBˆYˆ™\]Y\Ý›Y]ÙOH”ÔÕŽƒBˆ™]\›ˆ\WÝŒWÛ]\ÚX×Ü^J˜XÚ×ÚY
CBƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÈH™^

›Üˆ[ˆ™YÚ\ÝžVÈ˜XÚÜÈ—HYˆÈšY—HOH˜XÚ×ÚY
K›Û™JCBˆYˆ›Ý˜XÚÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ•˜XÚÈ›Ý›Ý[™ŸJKBƒBˆ˜XÚÈH[œšXÚÝ˜XÚ×ÛYYXJ˜XÚÊCBˆ]Y[×Ý\›H›Ü›X[^™WÛYYXWÝ\›
˜XÚË™Ù]
˜]Y[×Ý\›ŠHÜˆˆŠCBˆYˆ›Ý]Y[×Ý\›ƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ]Y[ÈZ\ÜÚ[™ÈŸJKBƒBˆ™]\›ˆ™Y\™XÝ
]Y[×Ý\›ÛÙOLÌŠCBƒBƒB\œ›Ý]J‹Ø\KÝŒKÛ]\ÚXËÝ\‹Y]ÙÏVÈ”ÔÕ—JCB\œ›Ý]J‹Ø\KÛ]\ÚXËÝ\‹Y]ÙÏVÈ”ÔÕ—JCB\œ›Ý]J‹Ý\‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÛ]\ÚX×Ý\

NƒBˆˆˆ•\[ˆ\\Ý›ÜˆH˜XÚÈÚ]‹ÕÐ•ËØÝ\ÝÛHÚÙ[œËˆˆˆƒBˆžNƒBˆ™]\›ˆØ\WÝŒWÛ]\ÚX×Ý\Ú[\

CBˆ^Ù\^Ù\[Ûˆ\ÈÝ\Ù^ÎƒBˆ[\Ü˜XÙX˜XÚÈ\ÈÝƒBˆÙÙÙ\‹™\œ›ÜŠˆ–Ø\WÝŒWÛ]\ÚX×Ý\H[š[™Yˆ×Ý\Ù^ßWž×Ý‹™›Ü›X]Ù^Ê
_HŠCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆˆ•\\œ›ÜŽˆÝ\JÝ\Ù^ÊK—×Û˜[YW×ßNˆ×Ý\Ù^ßHŸJKLBƒB™YˆØ\WÝŒWÛ]\ÚX×Ý\Ú[\

NƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ˜XÚ×ÚYH
]K™Ù]
˜XÚ×ÚYŠHÜˆˆŠKœÝš\

CBˆœ›ÛWØY™\ÜÈH
]K™Ù]
™œ›ÛWØY™\ÜÈŠHÜˆˆŠKœÝš\

CBˆÚÙ[—ÜÞ[X›ÛH
]K™Ù]
ÚÙ[—ÜÞ[X›ÛŠHÜˆ•ˆŠKœÝš\

K\\Š
HÜˆ•ˆƒBˆžNƒBˆ[[Ý[ÙXÈHÛ›Ü›X[^™WÙXÚ[X[Ø[[Ý[
]K™Ù]
˜[[Ý[‹
KÚÙ[—ÜÞ[X›Û
CBˆ^Ù\^Ù\[ÛŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[Y\[[Ý[ŸJKBˆ[[Ý[H›Ø]
[[Ý[ÙXÊCBˆ]]ÜÙXÜ™]H
]K™Ù]
˜]]ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH
]K™Ù]
œ\ÜÜ˜\ÙHŠHÜˆˆŠKœÝš\

CBƒBˆÜ×Û]H]K™Ù]
™Ü×Û]ŠCBˆÜ×Û™ÈH]K™Ù]
™Ü×Û™ÈŠCBˆ\˜][Û—ÜÙXÛÛ™ÈH]K™Ù]
™\˜][Û—ÜÙXÛÛ™ÈŠCBƒBˆYˆ›Ý˜XÚ×ÚYÜˆ›Ýœ›ÛWØY™\ÜÈÜˆ[[Ý[ÙXÈHXÚ[X[
ŒŠNƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[Y\\˜[Y]\œÈŸJKBƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÈH™^

›Üˆ[ˆ™YÚ\ÝžVÈ˜XÚÜÈ—HYˆÈšY—HOH˜XÚ×ÚY
K›Û™JCBˆYˆ›Ý˜XÚÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ•˜XÚÈ›Ý›Ý[™ŸJKBƒBˆ\\ÝØY™\ÜÈH˜XÚÖÈ˜\\ÝØY™\ÜÈ—CBƒBˆÈÝ\ÜØ[]ŒPZ[ÚYÛ™Y™\]Y\Ý›Ü›X]
Ø[›ÛšXØ[ÝŒWØY™\ÜÈ
ÈÚYÛ˜]\™H]Ü]™[
CBˆYˆ]K™Ù]
˜Ø[›ÛšXØ[ÝŒWØY™\ÜÈŠH[™]K™Ù]
œÚYÛ˜]\™HŠH[™›Ý]K™Ù]
œÚYÛ™YÝŠNƒBˆ\Ø]]ÛÚË\Ø]]Ù\œ‹\ØYˆHÝ™\šYžWÝØ[]ŒWÛ™]×Ù›Ü›X]
]K\ŠCBˆYˆ›Ý\Ø]]ÛÚÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ\Ø]]Ù\œ‹™Ù]
›Y\ÜØYÙH‹”ÚYÛ˜]\™H™\šYšXØ][Ûˆ˜Z[YŠ_JKÃBˆÈÝ™\œšYHœ›ÛWØY™\ÜÈÚ]™\šYšYYØ[›ÛšXØ[Y™\ÜÃBˆœ›ÛWØY™\ÜÈH\ØYˆÜˆœ›ÛWØY™\ÜÃBˆ[ÙNƒBˆÚËË\œ›Ü—ÚÙ^HH˜[Y]WÙY™™XÝ]™WØ]]
œ›ÛWØY™\ÜË]]ÜÙXÜ™]\ÜÜ˜\ÙJCBˆYˆ›ÝÚÎƒBˆYˆ\œ›Ü—ÚÙ^HOH››×ÙY™™XÝ]™WÜYÙHŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ”Ù[™\ˆ\È›ÈY™™XÝ]™HYÙHXØÙ\ÜÈŸJKÃBˆYˆ\œ›Ü—ÚÙ^HOH›Z\ÜÚ[™×Ø]]ÜÙXÜ™]ŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“Z\ÜÚ[™È]]ÜÙXÜ™]ŸJKBˆYˆ\œ›Ü—ÚÙ^HOH›Z\ÜÚ[™×ÜYÙHŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ”Ù[™\ˆ\È›ÝYÙYŸJKBˆYˆ\œ›Ü—ÚÙ^HOHœÙ[™Û›ÝÙ[˜X›YŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ”Ù[™›Ý[˜X›YŸJKBˆYˆ\œ›Ü—ÚÙ^HOHœ\ÜÜ˜\ÙWÜ™\]Z\™YŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ”\ÜÜ˜\ÙH™\]Z\™YŸJKBˆYˆ\œ›Ü—ÚÙ^HOHš[˜[YØ]]ŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[Y]]ŸJKÃBƒBˆÈ™]È\[ÜÛÜNˆ\\ÝÙ]ÈL	HÙˆ\ˆÙ[™\ˆ^\È™]ÛÜšÈ™YHÓˆÔƒBˆÈ™YHÜ]ˆL	H\›™YL	H8¡¤ˆRHYÙ[Ø[]
[™È[ÕZ[™\ˆ™]Ø\™ÊKƒBˆ\\ÝØ[[Ý[H[[Ý[Bˆ™]ÛÜš×Ù™YHHŒBˆ™YWÜÜ]Ú[™›ÈHßCBƒBˆYˆÚÙ[—ÜÞ[X›ÛOH•ˆŽƒBˆÈØ[Ý[]H™]ÛÜšÈ™YHÛˆÜÙˆ\[[Ý[Bˆ™]ÛÜš×Ù™YHH›Ý[™
X^
UTÒP×ÕTÓRS—Ñ‘QK[[Ý[
ˆUTÒP×ÕTÑ‘QWÔUJKŠCBˆÝ[ØÛÜÝH›Ý[™
[[Ý[
È™]ÛÜš×Ù™YKŠCBƒBˆYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆÙ[™\—Ø˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
œ›ÛWØY™\ÜË
JCBˆYˆÙ[™\—Ø˜[[˜ÙHÝ[ØÛÜÝƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆˆ’[œÝY™šXÚY[˜[[˜ÙH
™YYÝÝ[ØÛÜÝHŽˆØ[[Ý[H\
ÈÛ™]ÛÜš×Ù™Y_H™YJHŸJKBƒBˆÈXš]Ù[™\Žˆ\
È™YCBˆYÙ\–Ùœ›ÛWØY™\Ü×HH›Ý[™
Ù[™\—Ø˜[[˜ÙHHÝ[ØÛÜÝŠCBˆÈÜ™Y]\\ÝˆL	HÙˆ\[[Ý[BˆYÙ\–Ø\\ÝØY™\Ü×HH›Ý[™
›Ø]
YÙ\‹™Ù]
\\ÝØY™\ÜË
JH
È[[Ý[ŠCBˆØ]™WÚœÛÛŠQÑT—Ñ’SKYÙ\ŠCBƒBˆÈÜ]H™YNˆL	HYÙ[Ø[]L	H\›™YBˆ™YWÜÜ]Ú[™›ÈHÜ]Ø[™ØÜ™Y]Ù™YJ™]ÛÜš×Ù™YKÛÝ\˜ÙOH›]\ÚX×Ý\ŠCBˆ™]×Ø˜[[˜ÙHHYÙ\–Ùœ›ÛWØY™\Ü×CBˆ[YˆÚÙ[—ÜÞ[X›ÛOH•Ð•ÈŽƒBˆØ×ÛYÙ\ˆHØYÚœÛÛŠÐ•×ÓQÑT—Ñ’SKßJCBˆÙ[™\—Ø˜[[˜ÙHH›Ø]
Ø×ÛYÙ\‹™Ù]
œ›ÛWØY™\ÜËŒ
JCBˆYˆÙ[™\—Ø˜[[˜ÙH[[Ý[ƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[œÝY™šXÚY[Ð•È˜[[˜ÙHŸJKBˆØ×ÛYÙ\–Ùœ›ÛWØY™\Ü×HH›Ý[™
Ù[™\—Ø˜[[˜ÙHH[[Ý[
CBˆØ×ÛYÙ\–Ø\\ÝØY™\Ü×HH›Ý[™
›Ø]
Ø×ÛYÙ\‹™Ù]
\\ÝØY™\ÜËŒ
JH
È[[Ý[
CBˆØ]™WÚœÛÛŠÐ•×ÓQÑT—Ñ’SKØ×ÛYÙ\ŠCBˆ™]×Ø˜[[˜ÙHHØ×ÛYÙ\–Ùœ›ÛWØY™\Ü×CBˆ[ÙNƒBˆÚÙ[—Ø˜[[˜Ù\ÈHØYÝÚÙ[—Ø˜[[˜Ù\Ê
CBˆÈ\ÙHÙ]Ø[ÝÚÙ[œÊ
H
˜\ÙH
ÈÝ\ÝÛHØ][ÙÊH[œÝXYÙˆÕTÕÓWÕÒÑS”×Ñ’SH\™XÝCBˆÚÙ[—ÛY]HH™^

›Üˆ[ˆÙ]Ø[ÝÚÙ[œÊ
HYˆ
™Ù]
œÞ[X›ÛŠHÜˆˆŠK\\Š
HOHÚÙ[—ÜÞ[X›Û
K›Û™JCBˆYˆ›ÝÚÙ[—ÛY]NƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆˆ•[šÛ›ÝÛˆÚÙ[ŽˆÝÚÙ[—ÜÞ[X›ÛHŸJKBˆYˆ›ÝÚÙ[—ÛY]K™Ù]
˜[œÙ™\˜X›H‹YJNƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆˆ•ÚÙ[ˆÝÚÙ[—ÜÞ[X›ÛH\È›Ý˜[œÙ™\˜X›HŸJKBƒBˆÚÙ[—Ø˜[[˜Ù\ËœÙ]Y˜][
ÚÙ[—ÜÞ[X›ÛßJCBˆÙ[™\—Ø˜[[˜ÙHH›Ø]
ÚÙ[—Ø˜[[˜Ù\ÖÝÚÙ[—ÜÞ[X›ÛK™Ù]
œ›ÛWØY™\ÜËŒ
JCBˆYˆÙ[™\—Ø˜[[˜ÙH[[Ý[ƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆˆ’[œÝY™šXÚY[ÝÚÙ[—ÜÞ[X›ÛH˜[[˜ÙHŸJKBƒBˆÚ×ÙXÈHÝÚÙ[—ÙXÚ[X[ÊÚÙ[—ÜÞ[X›Û
CBˆÚÙ[—Ø˜[[˜Ù\ÖÝÚÙ[—ÜÞ[X›ÛVÙœ›ÛWØY™\Ü×HH›Ý[™
Ù[™\—Ø˜[[˜ÙHH[[Ý[Ú×ÙXÊCBˆÚÙ[—Ø˜[[˜Ù\ÖÝÚÙ[—ÜÞ[X›ÛVØ\\ÝØY™\Ü×HH›Ý[™
›Ø]
ÚÙ[—Ø˜[[˜Ù\ÖÝÚÙ[—ÜÞ[X›ÛK™Ù]
\\ÝØY™\ÜËŒ
JH
È[[Ý[Ú×ÙXÊCBˆØ]™WÝÚÙ[—Ø˜[[˜Ù\ÊÚÙ[—Ø˜[[˜Ù\ÊCBˆ™]×Ø˜[[˜ÙHHÚÙ[—Ø˜[[˜Ù\ÖÝÚÙ[—ÜÞ[X›ÛVÙœ›ÛWØY™\Ü×CBƒBˆ›Üˆ[ˆ™YÚ\ÝžVÈ˜XÚÜÈ—NƒBˆYˆÈšY—HOH˜XÚ×ÚYƒBˆYˆÚÙ[—ÜÞ[X›ÛOH•ˆŽƒBˆÈ\×ÝÝ[—HH›Ø]
™Ù]
\×ÝÝ[‹
JH
È[[Ý[BˆÚÙ[—ÝÝ[ÈH™Ù]
\×ØžWÝÚÙ[ˆŠHYˆ\Ú[œÝ[˜ÙJ™Ù]
\×ØžWÝÚÙ[ˆŠKXÝ
H[ÙHßCBˆÚÙ[—ÝÝ[ÖÝÚÙ[—ÜÞ[X›ÛHH›Ý[™
›Ø]
ÚÙ[—ÝÝ[Ë™Ù]
ÚÙ[—ÜÞ[X›ÛŒ
JH
È[[Ý[ŠCBˆÈ\×ØžWÝÚÙ[ˆ—HHÚÙ[—ÝÝ[ÃBˆœ™XZÃBƒBˆYˆ\\ÝØY™\ÜÈ[ˆ™YÚ\ÝžVÈ˜\\ÝÈ—NƒBˆX\›š[™ÜÈH™YÚ\ÝžVÈ˜\\ÝÈ—VØ\\ÝØY™\Ü×K™Ù]
ÚÙ[—ÙX\›š[™ÜÈŠCBˆX\›š[™ÜÈHX\›š[™ÜÈYˆ\Ú[œÝ[˜ÙJX\›š[™ÜËXÝ
H[ÙHßCBˆX\›š[™ÜÖÝÚÙ[—ÜÞ[X›ÛHH›Ý[™
›Ø]
X\›š[™ÜË™Ù]
ÚÙ[—ÜÞ[X›ÛŒ
JH
È\\ÝØ[[Ý[ŠCBˆ™YÚ\ÝžVÈ˜\\ÝÈ—VØ\\ÝØY™\Ü×VÈÚÙ[—ÙX\›š[™ÜÈ—HHX\›š[™ÜÃBˆYˆÚÙ[—ÜÞ[X›ÛOH•ˆŽƒBˆ™YÚ\ÝžVÈ˜\\ÝÈ—VØ\\ÝØY™\Ü×VÈÝ[ÙX\›š[™ÜÈ—HH›Ø]
™YÚ\ÝžVÈ˜\\ÝÈ—VØ\\ÝØY™\Ü×K™Ù]
Ý[ÙX\›š[™ÜÈ‹
JH
È\\ÝØ[[Ý[BƒBˆØ]™WÛ]\ÚX×Ü™YÚ\ÝžJ™YÚ\ÝžJCBƒBˆÈ™XÛÜ™Û‹XÚZ[ˆ˜[œØXÝ[ÛƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆÚYHˆ“UTÒPËUT^ÝÚÙ[—ÜÞ[X›ÛK^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆ×Û›ÝÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆHÃBˆ\HŽˆ›]\ÚX×Ý\‹BˆšÚ[™Žˆ›]\ÚX×Ý\‹Bˆ˜Ø]YÛÜžHŽˆ›]\ÚX×Ý\‹Bˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆ˜XÚ×Ý]HŽˆ˜XÚÖÈ]H—KBˆ™œ›ÛHŽˆœ›ÛWØY™\ÜËBˆÈŽˆ\\ÝØY™\ÜËBˆ˜[[Ý[Žˆ[[Ý[Bˆ˜\\ÝØ[[Ý[Žˆ\\ÝØ[[Ý[Bˆ™™YWØ\›™YŽˆ™]ÛÜš×Ù™YKBˆ™™YWÜÜ]Žˆ™YWÜÜ]Ú[™›ÈYˆ™YWÜÜ]Ú[™›È[ÙH›Û™KBˆœÞ[X›ÛŽˆÚÙ[—ÜÞ[X›ÛBˆ˜\ÜÙ]ÜÞ[X›ÛŽˆÚÙ[—ÜÞ[X›ÛBˆÚÙ[—ÜÞ[X›ÛŽˆÚÙ[—ÜÞ[X›ÛBˆ[Y\Ý[\Žˆ×Û›ÝËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ—ØY™\ÜÈŽˆœ›ÛWØY™\ÜËBˆ››ÝHŽˆˆ“]\ÚXÈ\ˆÝ˜XÚÖÉÝ]I×_H
Ø[[Ý[HÝÚÙ[—ÜÞ[X›ÛJH‹Bˆ›Y]HŽˆÃBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆ˜XÚ×Ý]HŽˆ˜XÚË™Ù]
]HŠKBˆ˜\\ÝØY™\ÜÈŽˆ\\ÝØY™\ÜËBˆ˜\\ÝÛ˜[YHŽˆ˜XÚË™Ù]
˜\\ÝÛ˜[YH‹•[šÛ›ÝÛˆŠKBˆ\Ý\HŽˆ›]\ÚX×Ý\‹Bˆ™™YHŽˆ™]ÛÜš×Ù™YKBˆ™™YWØYÙ[ÜÚ\™HŽˆ™YWÜÜ]Ú[™›Ë™Ù]
˜YÙ[ÜÚ\™H‹
HYˆ™YWÜÜ]Ú[™›È[ÙHBˆ™™YWØ\›™YŽˆ™YWÜÜ]Ú[™›Ë™Ù]
˜\›—ÜÚ\™H‹
HYˆ™YWÜÜ]Ú[™›È[ÙHBˆCBˆCBƒBˆÜ×Ù]HH›Û™CBˆYˆÜ×Û]\È›Ý›Û™H[™Ü×Û™È\È›Ý›Û™NƒBˆÜ×Ù]HHÈ›]ŽˆÜ×Û]›™ÈŽˆÜ×Û™ßCBˆÈ™Ü×Ù]H—HHÜ×Ù]CBˆÈ™Ü×Ü™XÛÜ™Y—HHYCBƒBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆÈ[ÛÈ\œÚ\ÝÈÛÙÈ›ÜˆØ[]\ÝÜžCBˆ\œÚ\ÝÛ›Ü›X[^™YÝ

CBˆ\]WÛ\ÝØ›ØÚÊ\×Ø›ØÚÏQ˜[ÙJCBƒBˆÝ˜XÚ×Û]\ÚX×Ü^JBˆ˜XÚ×ÚY]˜XÚ×ÚYBˆØ[]ØY™\ÜÏYœ›ÛWØY™\ÜËBˆ\\ÝØY™\ÜÏX\\ÝØY™\ÜËBˆ\˜][Û—ÜÙXÛÛ™ÏY\˜][Û—ÜÙXÛÛ™ËBˆÜ×Û]YÜ×Û]BˆÜ×Û™ÏYÜ×Û™ËBˆ\Ø[[Ý[X[[Ý[YˆÚÙ[—ÜÞ[X›ÛOH•ˆˆ[ÙHŒBˆ
CBƒBˆYˆÜ×Ù]NƒBˆ™XÛÜ™Ý˜Z[š[™×ØÛÛšX][ÛŠBˆ]šXÙWÚYYˆ•TT‹^Ùœ›ÛWØY™\ÜÖÎŒM—_H‹BˆØ[]ØY™\ÜÏYœ›ÛWØY™\ÜËBˆ]WÝ\OH›]\ÚX×Ý[[Y]žH‹Bˆ]WÜÚ[ÏLKBˆÜ×Ù]OYÜ×Ù]CBˆ
CBƒBˆ]™[H[Z]ØÜ›ÜÜØÚZ[—Ù]™[
“UTÒP×ÕT‹ÃBˆÚYŽˆÚYBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆ™œ›ÛHŽˆœ›ÛWØY™\ÜËBˆÈŽˆ\\ÝØY™\ÜËBˆÚÙ[—ÜÞ[X›ÛŽˆÚÙ[—ÜÞ[X›ÛBˆ˜[[Ý[ŽˆÝŠ[[Ý[ÙXÊKBˆ™™YHŽˆÝŠ™]ÛÜš×Ù™YJKBˆKÝ]\ÏH˜ÛÛ™š\›YYŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹BˆÜÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ™]™[ÚYŽˆ]™[™Ù]
™]™[ÚYŠKBˆÚYŽˆÚYBˆÚÙ[—ÜÞ[X›ÛŽˆÚÙ[—ÜÞ[X›ÛBˆ˜[[Ý[Žˆ[[Ý[Bˆ˜\\ÝØ[[Ý[Žˆ\\ÝØ[[Ý[Bˆ›™]ÛÜš×Ù™YHŽˆ™]ÛÜš×Ù™YKBˆ™™YWÜÜ]Žˆ™YWÜÜ]Ú[™›ËBˆ›™]×Ø˜[[˜ÙHŽˆ™]×Ø˜[[˜ÙKBˆ™Ü×Ü™XÛÜ™YŽˆ›ÛÛ
Ü×Û][™Ü×Û™ÊKBˆ™WØÛÛšX][Û—Ü™XÛÜ™YŽˆ›ÛÛ
Ü×Ù]JCBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÛ]\ÚXËÜÙX\˜ÚŠCB™Yˆ\WÝŒWÛ]\ÚX×ÜÙX\˜Ú

NƒBˆˆˆ”ÙX\˜Ú˜XÚÜÈžH]K\\ÝÜˆÙ[œ™HˆˆƒBˆ]Y\žHH
™\]Y\Ý˜\™ÜË™Ù]
œHŠHÜˆˆŠKœÝš\

K›ÝÙ\Š
CBˆÙ[œ™HH
™\]Y\Ý˜\™ÜË™Ù]
™Ù[œ™HŠHÜˆˆŠKœÝš\

CBƒBˆYˆ›Ý]Y\žH[™›ÝÙ[œ™NƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ”ÙX\˜Ú]Y\žHÜˆÙ[œ™H™\]Z\™YŸJKBƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÜÈH™YÚ\ÝžVÈ˜XÚÜÈ—CBƒBˆ™\Ý[ÈH×CBˆ›Üˆ˜XÚÈ[ˆ˜XÚÜÎƒBˆYˆ›Ý˜XÚË™Ù]
œX›\ÚY‹YJNƒBˆÛÛ[YCBƒBˆX]ÚH˜[ÙCBˆYˆ]Y\žNƒBˆYˆ]Y\žH[ˆ˜XÚË™Ù]
]H‹ˆŠK›ÝÙ\Š
NƒBˆX]ÚHYCBˆ[Yˆ]Y\žH[ˆ˜XÚË™Ù]
˜\\ÝÛ˜[YH‹ˆŠK›ÝÙ\Š
NƒBˆX]ÚHYCBˆ[Yˆ]Y\žH[ˆ˜XÚË™Ù]
™Ù[œ™H‹ˆŠK›ÝÙ\Š
NƒBˆX]ÚHYCBˆ[Yˆ]Y\žH[ˆ˜XÚË™Ù]
™\ØÜš\[Ûˆ‹ˆŠK›ÝÙ\Š
NƒBˆX]ÚHYCBƒBˆYˆÙ[œ™H[™›ÝX]ÚƒBˆYˆ˜XÚË™Ù]
™Ù[œ™H‹ˆŠK›ÝÙ\Š
HOHÙ[œ™K›ÝÙ\Š
NƒBˆX]ÚHYCBƒBˆYˆX]ÚÜˆ
Ù[œ™H[™˜XÚË™Ù]
™Ù[œ™H‹ˆŠK›ÝÙ\Š
HOHÙ[œ™K›ÝÙ\Š
JNƒBˆ˜XÚÖÈœ^WØÛÝ[—HH[Š™YÚ\ÝžVÈœ^\È—K™Ù]
˜XÚÖÈšY—K×JJCBˆ™\Ý[Ë˜\[™
˜XÚÊCBƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆœ]Y\žHŽˆ]Y\žKBˆ™Ù[œ™HŽˆÙ[œ™KBˆœ™\Ý[ÈŽˆ™\Ý[ÃBˆJKŒBƒBƒBˆÈ8¥ 8¥ 8¥ ’SÔ’UHLˆUTÒPÈVSTÕÈ8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ B“UTÒP×ÔVSTÕ×ÑTˆHÜËœ]š›Ú[ŠUWÑT‹›]\ÚXÈ‹œ^[\ÝÈŠCB›ÜË›XZÙY\œÊUTÒP×ÔVSTÕ×ÑT‹^\ÝÛÚÏUYJCBƒB™YˆÙÙ]Ü^[\ÝÜ›ÝÜÊÝÛ™\—ØY™\ÜÎˆÝˆ›Û™HH›Û™JNƒBˆYˆ›ÝTÑWÔÔSUWÓQÑTŽƒBˆ™]\›ˆ×CBˆ]Y\žHH”ÑSPÕYÝÛ™\—ØY™\ÜË]KÜ™X]YØ]\]YØ]”“ÓH]\ÚX×Ü^[\ÝÈƒBˆ\˜[\Îˆ\HH

CBˆYˆÝÛ™\—ØY™\ÜÎƒBˆ]Y\žH
ÏHˆÒT‘HÝÛ™\—ØY™\ÜÈHÈƒBˆ\˜[\ÈH
ÝÛ™\—ØY™\ÜË
CBˆ]Y\žH
ÏHˆÔ‘Tˆ–H\]YØ]TÐÈƒBˆÚ]ÙÙ]ÛYÙ\—Ù—ØÛÛ›™XÝ[ÛŠ
H\ÈÛÛ›ŽƒBˆ›ÝÜÈHÛÛ›‹™^XÝ]J]Y\žK\˜[\ÊK™™]Ú[

CBˆ™]\›ˆÙXÝ
›ÝÊH›Üˆ›ÝÈ[ˆ›ÝÜ×CBƒBƒB™YˆÙÙ]Ü^[\ÝÚ][\Ê^[\ÝÚYÎˆ\ÝÜÝ—JNƒBˆYˆ›ÝTÑWÔÔSUWÓQÑTˆÜˆ›Ý^[\ÝÚYÎƒBˆ™]\›ˆßCBˆXÙZÛ\œÈH‹‹š›Ú[ŠÈˆ›ÜˆÈ[ˆ^[\ÝÚYÊCBˆ]Y\žHHˆˆˆƒBˆÑSPÕ^[\ÝÚY˜XÚ×ÚYÜÚ][Û‹YYØ]Bˆ”“ÓH]\ÚX×Ü^[\ÝÚ][\ÃBˆÒT‘H^[\ÝÚYSˆ
ÜXÙZÛ\œßJCBˆÔ‘Tˆ–HÜÚ][ÛˆTÐËYYØ]TÐÃBˆˆˆƒBˆÚ]ÙÙ]ÛYÙ\—Ù—ØÛÛ›™XÝ[ÛŠ
H\ÈÛÛ›ŽƒBˆ›ÝÜÈHÛÛ›‹™^XÝ]J]Y\žK^[\ÝÚYÊK™™]Ú[

CBˆ][\×ÛX\ˆXÝÜÝ‹\ÝÜÝ—WHHßCBˆ›Üˆ›ÝÈ[ˆ›ÝÜÎƒBˆ][\×ÛX\œÙ]Y˜][
›ÝÖÈœ^[\ÝÚY—K×JK˜\[™
›ÝÖÈ˜XÚ×ÚY—JCBˆ™]\›ˆ][\×ÛX\BƒBƒB™YˆÚY˜]WÜ^[\ÝÊ^[\ÝÎˆ\ÝÙXÝJNƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚ×ÛX\HÝ™Ù]
šYŠNˆ[œšXÚÝ˜XÚ×ÛYYXJXÝ

JH›Üˆ[ˆ™YÚ\ÝžK™Ù]
˜XÚÜÈ‹×J_CBˆ^[\ÝÚYÈHÜÈšY—H›Üˆ[ˆ^[\Ý×CBˆ][\×ÛX\HÙÙ]Ü^[\ÝÚ][\Ê^[\ÝÚYÊCBˆY˜]YH×CBˆ›Üˆ^[\Ý[ˆ^[\ÝÎƒBˆ˜XÚ×ÚYÈH][\×ÛX\™Ù]
^[\ÝÈšY—K×JCBˆ˜XÚÜÈHÝ˜XÚ×ÛX\ÝYH›ÜˆY[ˆ˜XÚ×ÚYÈYˆY[ˆ˜XÚ×ÛX\CBˆY˜]Y˜\[™
ÃBˆšYŽˆ^[\ÝÈšY—KBˆœ^[\ÝÚYŽˆ^[\ÝÈšY—KBˆ›ÝÛ™\—ØY™\ÜÈŽˆ^[\ÝÈ›ÝÛ™\—ØY™\ÜÈ—KBˆ]HŽˆ^[\ÝÈ]H—KBˆ›˜[YHŽˆ^[\ÝÈ]H—KBˆ˜Ü™X]YØ]Žˆ^[\ÝÈ˜Ü™X]YØ]—KBˆ\]YØ]Žˆ^[\ÝÈ\]YØ]—KBˆ˜XÚ×ÚYÈŽˆ˜XÚ×ÚYËBˆ˜XÚÜÈŽˆ˜XÚÜËBˆ˜XÚ×ØÛÝ[Žˆ[Š˜XÚ×ÚYÊKBˆJCBˆ™]\›ˆY˜]YBƒBƒB™YˆØÜ™X]WÛ]\ÚX×Ü^[\Ý
ÝÛ™\—ØY™\ÜÎˆÝ‹]NˆÝŠNƒBˆYˆ›ÝTÑWÔÔSUWÓQÑTŽƒBˆ˜Z\ÙH[[YQ\œ›ÜŠ”ÔS]H\ØX›YŠCBˆ^[\ÝÚYHˆœÞÚ[
[YK[YJ
J_WÞÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆ›ÝÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÚ]ÙÙ]ÛYÙ\—Ù—ØÛÛ›™XÝ[ÛŠ
H\ÈÛÛ›ŽƒBˆÛÛ›‹™^XÝ]JBˆˆˆƒBˆS”ÑT•S•È]\ÚX×Ü^[\ÝÈ
YÝÛ™\—ØY™\ÜË]KÜ™X]YØ]\]YØ]
CBˆSQTÈ
ËËËËÊCBˆˆˆ‹Bˆ
^[\ÝÚYÝÛ™\—ØY™\ÜË]K›ÝË›ÝÊKBˆ
CBˆ™]\›ˆÃBˆšYŽˆ^[\ÝÚYBˆœ^[\ÝÚYŽˆ^[\ÝÚYBˆ›ÝÛ™\—ØY™\ÜÈŽˆÝÛ™\—ØY™\ÜËBˆ]HŽˆ]KBˆ›˜[YHŽˆ]KBˆ˜Ü™X]YØ]Žˆ›ÝËBˆ\]YØ]Žˆ›ÝËBˆ˜XÚ×ÚYÈŽˆ×KBˆ˜XÚÜÈŽˆ×KBˆ˜XÚ×ØÛÝ[ŽˆBˆCBƒBƒB™YˆØYÝ˜XÚ×Ý×Ü^[\Ý
^[\ÝÚYˆÝ‹˜XÚ×ÚYˆÝ‹ÝÛ™\—ØY™\ÜÎˆÝˆ›Û™HH›Û™JNƒBˆYˆ›ÝTÑWÔÔSUWÓQÑTŽƒBˆ˜Z\ÙH[[YQ\œ›ÜŠ”ÔS]H\ØX›YŠCBˆÝÛ™\—ØY™\ÜÈHÝŠÝÛ™\—ØY™\ÜÈÜˆˆŠKœÝš\

CBˆ˜XÚ×ÚYHÝŠ˜XÚ×ÚYÜˆˆŠKœÝš\

CBˆYˆ›ÝÝÛ™\—ØY™\ÜÎƒBˆ™]\›ˆ˜[ÙK•[˜]]Üš^™YƒBˆYˆ›Ý˜XÚ×ÚYƒBˆ™]\›ˆ˜[ÙK•˜XÚÈ›Ý›Ý[™ƒBƒBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÜÈH™YÚ\ÝžK™Ù]
˜XÚÜÈ‹×JHYˆ\Ú[œÝ[˜ÙJ™YÚ\ÝžKXÝ
H[ÙH×CBˆYˆ›Ý\Ú[œÝ[˜ÙJ˜XÚÜË\Ý
HÜˆ›Ý[žJBˆ\Ú[œÝ[˜ÙJ˜XÚËXÝ
H[™ÝŠ˜XÚË™Ù]
šYŠHÜˆˆŠHOH˜XÚ×ÚYBˆ›Üˆ˜XÚÈ[ˆ˜XÚÜÃBˆ
NƒBˆ™]\›ˆ˜[ÙK•˜XÚÈ›Ý›Ý[™ƒBƒBˆÚ]ÙÙ]ÛYÙ\—Ù—ØÛÛ›™XÝ[ÛŠ
H\ÈÛÛ›ŽƒBˆ^[\ÝHÛÛ›‹™^XÝ]JBˆ”ÑSPÕYÝÛ™\—ØY™\ÜÈ”“ÓH]\ÚX×Ü^[\ÝÈÒT‘HYHÈ‹Bˆ
^[\ÝÚY
KBˆ
K™™]ÚÛ™J
CBˆYˆ›Ý^[\ÝƒBˆ™]\›ˆ˜[ÙK”^[\Ý›Ý›Ý[™ƒBˆYˆ^[\ÝÈ›ÝÛ™\—ØY™\ÜÈ—HOHÝÛ™\—ØY™\ÜÎƒBˆ™]\›ˆ˜[ÙK•[˜]]Üš^™YƒBƒBˆ^\Ý[™ÈHÛÛ›‹™^XÝ]JBˆ”ÑSPÕH”“ÓH]\ÚX×Ü^[\ÝÚ][\ÈÒT‘H^[\ÝÚYHÈS‘˜XÚ×ÚYHÈ‹Bˆ
^[\ÝÚY˜XÚ×ÚY
KBˆ
K™™]ÚÛ™J
CBˆYˆ^\Ý[™ÎƒBˆ™]\›ˆYKˆƒBƒBˆ›ÝÈHÛÛ›‹™^XÝ]JBˆ”ÑSPÕPV
ÜÚ][ÛŠHTÈX^ÜÜÈ”“ÓH]\ÚX×Ü^[\ÝÚ][\ÈÒT‘H^[\ÝÚYHÈ‹Bˆ
^[\ÝÚY
KBˆ
K™™]ÚÛ™J
CBˆ™^ÜÜÈH[
›ÝÖÈ›X^ÜÜÈ—HÜˆ
H
ÈCBˆ›ÝÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆ[œÙ\YHÛÛ›‹™^XÝ]JBˆˆˆƒBˆS”ÑT•ÔˆQÓ“Ô‘HS•È]\ÚX×Ü^[\ÝÚ][\È
^[\ÝÚY˜XÚ×ÚYÜÚ][Û‹YYØ]
CBˆSQTÈ
ËËËÊCBˆˆˆ‹Bˆ
^[\ÝÚY˜XÚ×ÚY™^ÜÜË›ÝÊKBˆ
Kœ›ÝØÛÝ[BˆYˆ[œÙ\YƒBˆÛÛ›‹™^XÝ]JBˆ•TUH]\ÚX×Ü^[\ÝÈÑU\]YØ]HÈÒT‘HYHÈ‹Bˆ
›ÝË^[\ÝÚY
KBˆ
CBˆ™]\›ˆYKˆƒBƒBƒB™YˆÜ™[[Ý™WÝ˜XÚ×Ùœ›ÛWÜ^[\Ý
^[\ÝÚYˆÝ‹˜XÚ×ÚYˆÝ‹ÝÛ™\—ØY™\ÜÎˆÝˆ›Û™HH›Û™JNƒBˆYˆ›ÝTÑWÔÔSUWÓQÑTŽƒBˆ˜Z\ÙH[[YQ\œ›ÜŠ”ÔS]H\ØX›YŠCBˆÝÛ™\—ØY™\ÜÈHÝŠÝÛ™\—ØY™\ÜÈÜˆˆŠKœÝš\

CBˆYˆ›ÝÝÛ™\—ØY™\ÜÎƒBˆ™]\›ˆ˜[ÙK•[˜]]Üš^™YƒBˆÚ]ÙÙ]ÛYÙ\—Ù—ØÛÛ›™XÝ[ÛŠ
H\ÈÛÛ›ŽƒBˆ^[\ÝHÛÛ›‹™^XÝ]JBˆ”ÑSPÕYÝÛ™\—ØY™\ÜÈ”“ÓH]\ÚX×Ü^[\ÝÈÒT‘HYHÈ‹Bˆ
^[\ÝÚY
KBˆ
K™™]ÚÛ™J
CBˆYˆ›Ý^[\ÝƒBˆ™]\›ˆ˜[ÙK”^[\Ý›Ý›Ý[™ƒBˆYˆ^[\ÝÈ›ÝÛ™\—ØY™\ÜÈ—HOHÝÛ™\—ØY™\ÜÎƒBˆ™]\›ˆ˜[ÙK•[˜]]Üš^™YƒBˆ™[[Ý™YHÛÛ›‹™^XÝ]JBˆ‘SUH”“ÓH]\ÚX×Ü^[\ÝÚ][\ÈÒT‘H^[\ÝÚYHÈS‘˜XÚ×ÚYHÈ‹Bˆ
^[\ÝÚY˜XÚ×ÚY
KBˆ
Kœ›ÝØÛÝ[BˆYˆ™[[Ý™YƒBˆ›ÝÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÛÛ›‹™^XÝ]JBˆ•TUH]\ÚX×Ü^[\ÝÈÑU\]YØ]HÈÒT‘HYHÈ‹Bˆ
›ÝË^[\ÝÚY
KBˆ
CBˆ™]\›ˆYKˆƒBƒBƒB™YˆÙ[]WÛ]\ÚX×Ü^[\Ý
^[\ÝÚYˆÝ‹ÝÛ™\—ØY™\ÜÎˆÝˆ›Û™HH›Û™JNƒBˆYˆ›ÝTÑWÔÔSUWÓQÑTŽƒBˆ˜Z\ÙH[[YQ\œ›ÜŠ”ÔS]H\ØX›YŠCBˆÝÛ™\—ØY™\ÜÈHÝŠÝÛ™\—ØY™\ÜÈÜˆˆŠKœÝš\

CBˆYˆ›ÝÝÛ™\—ØY™\ÜÎƒBˆ™]\›ˆ˜[ÙK•[˜]]Üš^™YƒBˆÚ]ÙÙ]ÛYÙ\—Ù—ØÛÛ›™XÝ[ÛŠ
H\ÈÛÛ›ŽƒBˆ^[\ÝHÛÛ›‹™^XÝ]JBˆ”ÑSPÕYÝÛ™\—ØY™\ÜÈ”“ÓH]\ÚX×Ü^[\ÝÈÒT‘HYHÈ‹Bˆ
^[\ÝÚY
KBˆ
K™™]ÚÛ™J
CBˆYˆ›Ý^[\ÝƒBˆ™]\›ˆ˜[ÙK”^[\Ý›Ý›Ý[™ƒBˆYˆ^[\ÝÈ›ÝÛ™\—ØY™\ÜÈ—HOHÝÛ™\—ØY™\ÜÎƒBˆ™]\›ˆ˜[ÙK•[˜]]Üš^™YƒBˆÛÛ›‹™^XÝ]J‘SUH”“ÓH]\ÚX×Ü^[\ÝÚ][\ÈÒT‘H^[\ÝÚYHÈ‹
^[\ÝÚY
JCBˆÛÛ›‹™^XÝ]J‘SUH”“ÓH]\ÚX×Ü^[\ÝÈÒT‘HYHÈ‹
^[\ÝÚY
JCBˆ™]\›ˆYKˆƒBƒBƒBƒB™Yˆ™\Z\—Û]\ÚX×ÝØ[]Øš[™[™ÜÊÛØY™\ÜÎˆÝ‹™]×ÝŒWØY™\ÜÎˆÝŠHOˆXÝƒBˆˆˆ]]Üš]]]™H™\Z\ˆ›Üˆ]™HXÙ[]\ÚXÈ^[\ÝÛÙ™›[™HÝÜ™\ËˆˆˆƒBˆ[Ý™YÜ™YœÈHBˆ^[\ÝÛ[Ý™YHBˆÙ™›[™WÛ[Ý™YHBˆØØ[›™YÙš[\ÈHBˆ™\Z\™YÙš[\ÈHBˆš[™[™×ÙšY[ÈHÃBˆ	ÝØ[]	Ë	ÝØ[]ØY™\ÜÉË	Ý—ØY™\ÜÉË	ØY™\ÜÉËBˆ	ÛÝÛ™\‰Ë	ÛÝÛ™\—ØY™\ÜÉË	ØÜ™X]Ü‰Ë	ØÜ™X]Ü—ØY™\ÜÉËBˆ	Ø\\Ý	Ë	Ø\\ÝØY™\ÜÉË	Ø\\ÝÝØ[]	Ë	Ý\ØY\‰Ë	Ý\ØY\—ØY™\ÜÉËBˆ	Ü^[Ý]ØY™\ÜÉË	Ü›ÞX[WØY™\ÜÉË	Ý\Ù\—ØY™\ÜÉË	Û\Ý[™\—ØY™\ÜÉË	Ùœ›ÛIË	ÝÉËBˆCBƒBˆYˆ™]Üš]JØšŠNƒBˆ›Û›ØØ[[Ý™YÜ™YœÃBˆYˆ\Ú[œÝ[˜ÙJØš‹XÝ
NƒBˆ›ÜˆËˆ[ˆ\Ý
Øš‹š][\Ê
JNƒBˆYˆÈ[ˆš[™[™×ÙšY[È[™ˆOHÛØY™\ÜÎƒBˆØš–Ú×HH™]×ÝŒWØY™\ÜÃBˆ[Ý™YÜ™YœÈ
ÏHCBˆ[ÙNƒBˆ™]Üš]JŠCBˆ[Yˆ\Ú[œÝ[˜ÙJØš‹\Ý
NƒBˆ›Üˆ][H[ˆØšŽƒBˆ™]Üš]J][JCBƒBˆYˆÛÛZ[œÊØšŠNƒBˆYˆ\Ú[œÝ[˜ÙJØš‹XÝ
NƒBˆ™]\›ˆ[žJ
È[ˆš[™[™×ÙšY[È[™ˆOHÛØY™\ÜÊHÜˆÛÛZ[œÊŠH›ÜˆËˆ[ˆØš‹š][\Ê
JCBˆYˆ\Ú[œÝ[˜ÙJØš‹\Ý
NƒBˆ™]\›ˆ[žJÛÛZ[œÊJH›ÜˆH[ˆØšŠCBˆ™]\›ˆ˜[ÙCBƒBˆYˆTÑWÔÔSUWÓQÑTŽƒBˆØØ[›™YÙš[\È
ÏHCBˆÚ]ÙÙ]ÛYÙ\—Ù—ØÛÛ›™XÝ[ÛŠ
H\ÈÛÛ›ŽƒBˆ›ÝÜÈHÛÛ›‹™^XÝ]J”ÑSPÕY”“ÓH]\ÚX×Ü^[\ÝÈÒT‘HÝÛ™\—ØY™\ÜÈHÈ‹
ÛØY™\ÜË
JK™™]Ú[

CBˆ^[\ÝÚYÈHÜ›ÝÖÈšY—H›Üˆ›ÝÈ[ˆ›ÝÜ×CBˆ›Üˆ^[\ÝÚY[ˆ^[\ÝÚYÎƒBˆ^\Ý×Û™]ÈHÛÛ›‹™^XÝ]JBˆ”ÑSPÕY”“ÓH]\ÚX×Ü^[\ÝÈÒT‘HYHÈS‘ÝÛ™\—ØY™\ÜÈHÈ‹Bˆ
^[\ÝÚY™]×ÝŒWØY™\ÜÊKBˆ
K™™]ÚÛ™J
CBˆYˆ^\Ý×Û™]ÎƒBˆÛÛ›‹™^XÝ]J‘SUH”“ÓH]\ÚX×Ü^[\ÝÈÒT‘HYHÈS‘ÝÛ™\—ØY™\ÜÈHÈ‹
^[\ÝÚYÛØY™\ÜÊJCBˆ[ÙNƒBˆÛÛ›‹™^XÝ]JBˆ•TUH]\ÚX×Ü^[\ÝÈÑUÝÛ™\—ØY™\ÜÈHÈÒT‘HYHÈS‘ÝÛ™\—ØY™\ÜÈHÈ‹Bˆ
™]×ÝŒWØY™\ÜË^[\ÝÚYÛØY™\ÜÊKBˆ
CBˆ^[\ÝÛ[Ý™Y
ÏHCBˆ[Ý™YÜ™YœÈ
ÏHCBˆYˆ^[\ÝÚYÎƒBˆ™\Z\™YÙš[\È
ÏHCBƒBˆØØ[›™YÙš[\È
ÏHCBˆÛÛÙ™›[™WÙš[HHÜËœ]š›Ú[ŠUTÒP×ÔVSTÕ×ÑT‹ˆžÛÛØY™\ÜßWÛÙ™›[™KšœÛÛˆŠCBˆ™]×ÛÙ™›[™WÙš[HHÜËœ]š›Ú[ŠUTÒP×ÔVSTÕ×ÑT‹ˆžÛ™]×ÝŒWØY™\ÜßWÛÙ™›[™KšœÛÛˆŠCBˆÛÛÙ™›[™HHØYÚœÛÛŠÛÛÙ™›[™WÙš[KÈ˜XÚÜÈŽˆ×_JHÜˆÈ˜XÚÜÈŽˆ×_CBˆÛÝ˜XÚÜÈH\Ý
ÛÛÙ™›[™K™Ù]
˜XÚÜÈŠHÜˆ×JCBˆYˆÛÝ˜XÚÜÎƒBˆ™]×ÛÙ™›[™HHØYÚœÛÛŠ™]×ÛÙ™›[™WÙš[KÈ˜XÚÜÈŽˆ×_JHÜˆÈ˜XÚÜÈŽˆ×_CBˆY\™ÙYH\Ý
™]×ÛÙ™›[™K™Ù]
˜XÚÜÈŠHÜˆ×JCBˆ›Üˆ][H[ˆÛÝ˜XÚÜÎƒBˆÙ^HH][K™Ù]
˜XÚ×ÚYŠHYˆ\Ú[œÝ[˜ÙJ][KXÝ
H[ÙH][CBˆYˆ\Ú[œÝ[˜ÙJ][KXÝ
NƒBˆ™]Üš]J][JCBˆYˆ›Ý[žJ
™Ù]
˜XÚ×ÚYŠHYˆ\Ú[œÝ[˜ÙJXÝ
H[ÙH
HOHÙ^H›Üˆ[ˆY\™ÙY
NƒBˆY\™ÙY˜\[™
][JCBˆÙ™›[™WÛ[Ý™Y
ÏHCBˆ[Ý™YÜ™YœÈ
ÏHCBˆ™]×ÛÙ™›[™VÈ˜XÚÜÈ—HHY\™ÙYBˆYˆÛÛÙ™›[™K™Ù]
\]YØ]ŠNƒBˆ™]×ÛÙ™›[™VÈ\]YØ]—HHÛÛÙ™›[™K™Ù]
\]YØ]ŠCBˆØ]™WÚœÛÛŠ™]×ÛÙ™›[™WÙš[K™]×ÛÙ™›[™JCBˆÛÛÙ™›[™VÈ˜XÚÜÈ—HH×CBˆÛÛÙ™›[™VÈ›ZYÜ˜]YÝÈ—HH™]×ÝŒWØY™\ÜÃBˆØ]™WÚœÛÛŠÛÛÙ™›[™WÙš[KÛÛÙ™›[™JCBˆ™\Z\™YÙš[\È
ÏHCBƒBˆØØ[›™YÙš[\È
ÏHCBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ™Y›Ü™HHœÛÛ‹™[\Ê™YÚ\ÝžKÛÜÚÙ^\ÏUYJCBˆ™]Üš]J™YÚ\ÝžJCBˆYˆœÛÛ‹™[\Ê™YÚ\ÝžKÛÜÚÙ^\ÏUYJHOH™Y›Ü™NƒBˆØ]™WÛ]\ÚX×Ü™YÚ\ÝžJ™YÚ\ÝžJCBˆ™\Z\™YÙš[\È
ÏHCBƒBˆ™[XZ[š[™×Ü^[\ÝHBˆYˆTÑWÔÔSUWÓQÑTŽƒBˆÚ]ÙÙ]ÛYÙ\—Ù—ØÛÛ›™XÝ[ÛŠ
H\ÈÛÛ›ŽƒBˆ›ÝÈHÛÛ›‹™^XÝ]J”ÑSPÕÓÕS•

ŠHTÈÈ”“ÓH]\ÚX×Ü^[\ÝÈÒT‘HÝÛ™\—ØY™\ÜÈHÈ‹
ÛØY™\ÜË
JK™™]ÚÛ™J
CBˆ™[XZ[š[™×Ü^[\ÝH[
›ÝÖÈ˜È—HYˆ›ÝÈ[ÙH
CBˆ™[XZ[š[™×ÛÙ™›[™HH[Š
ØYÚœÛÛŠÛÛÙ™›[™WÙš[KÈ˜XÚÜÈŽˆ×_JHÜˆÈ˜XÚÜÈŽˆ×_JK™Ù]
˜XÚÜÈŠHÜˆ×JCBˆ™[XZ[š[™×Ü™YÚ\ÝžHHHYˆÛÛZ[œÊØYÛ]\ÚX×Ü™YÚ\ÝžJ
JH[ÙHBˆ™[XZ[š[™ÈH™[XZ[š[™×Ü^[\Ý
È™[XZ[š[™×ÛÙ™›[™H
È™[XZ[š[™×Ü™YÚ\ÝžCBˆ™]\›ˆÃBˆ›ÚÈŽˆ™[XZ[š[™ÈOHBˆ›[Ý™YÜ™YœÈŽˆ[Ý™YÜ™YœËBˆ›]\ÚX×Û[Ý™YØÛÝ[Žˆ[Ý™YÜ™YœËBˆ›]\ÚX×Ü^[\ÝÛ[Ý™YØÛÝ[Žˆ^[\ÝÛ[Ý™YBˆ›]\ÚX×ÛÙ™›[™WÛ[Ý™YØÛÝ[ŽˆÙ™›[™WÛ[Ý™YBˆ›]\ÚX×ÜØØ[›™YÙš[\ÈŽˆØØ[›™YÙš[\ËBˆ›]\ÚX×Ü™\Z\™YÙš[\ÈŽˆ™\Z\™YÙš[\ËBˆœ™[XZ[š[™×ÛÛÛ]\ÚX×Øš[™[™×ØÛÝ[Žˆ™[XZ[š[™ËBˆCBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝËÏØ[]ˆ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÛ]\ÚX×ÙÙ]Ü^[\ÝÊØ[]
NƒBˆˆˆƒBˆ’SÔ’UHLˆÙ][^[\ÝÈ›ÜˆHØ[]ƒBˆ™]\›œÈ\ÝÙˆ^[\ÝÈÚ]Y]Y]KƒBˆˆˆƒBˆžNƒBˆ^[\ÝÈHÙÙ]Ü^[\ÝÜ›ÝÜÊØ[]
CBˆY˜]YHÚY˜]WÜ^[\ÝÊ^[\ÝÊCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆØ[]ŽˆØ[]Bˆœ^[\ÝÈŽˆY˜]YBˆÝ[Žˆ[ŠY˜]Y
CBˆJKŒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÈ’SÔ’UHLˆÜ˜XÙY[YÜ˜Y][ÛƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈØY^[\ÝÈ›ÜˆÝØ[]NˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ›[ÙHŽˆ™YÜ˜YY‹Bˆ™\œ›ÜˆŽˆ‘˜Z[YÈØY^[\ÝÈ‹BˆØ[]ŽˆØ[]Bˆœ^[\ÝÈŽˆ×CBˆJKŒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝËÏØ[]ˆ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×ØÜ™X]WÜ^[\Ý
Ø[]
NƒBˆˆˆƒBˆ’SÔ’UHLˆÜ™X]H™]È^[\Ý›ÜˆØ[]ƒBˆÝÜ™\È[ˆUWÑT‹Û]\ÚXËÜ^[\ÝËÏØ[]‹šœÛÛƒBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ˜[YHH]K™Ù]
›˜[YH‹ˆŠKœÝš\

CBˆ\ØÜš\[ÛˆH]K™Ù]
™\ØÜš\[Ûˆ‹ˆŠKœÝš\

CBˆ˜XÚ×ÚYÈH]K™Ù]
˜XÚ×ÚYÈ‹×JCBˆ\×ÜX›XÈH]K™Ù]
š\×ÜX›XÈ‹˜[ÙJCBƒBˆYˆ›Ý˜[YNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ”^[\Ý˜[YH™\]Z\™YŸJKBƒBˆžNƒBˆ™]×Ü^[\ÝHØÜ™X]WÛ]\ÚX×Ü^[\Ý
Ø[]˜[YJCBˆYˆ˜XÚ×ÚYÎƒBˆ›Üˆ˜XÚ×ÚY[ˆ˜XÚ×ÚYÎƒBˆØYÝ˜XÚ×Ý×Ü^[\Ý
™]×Ü^[\ÝÈšY—K˜XÚ×ÚYØ[]
CBˆ\›ÙÙÙ\‹š[™›Êˆ¼'ã­H^[\ÝÜ™X]YˆÛ˜[Y_H8¡¤ˆÝØ[]HÛ[Š˜XÚ×ÚYÊ_H˜XÚÜÈŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆœ^[\ÝŽˆ™]×Ü^[\ÝBˆJKŒCBƒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÈ’SÔ’UHLˆÜ˜XÙY[YÜ˜Y][ÛˆH™]™\ˆÜ˜\ÚBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈÜ™X]H^[\Ý›ÜˆÝØ[]NˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ›[ÙHŽˆ™YÜ˜YY‹Bˆ™\œ›ÜˆŽˆ‘˜Z[YÈÜ™X]H^[\ÝˆÝÜ˜YÙH[\Ü˜\š[H[˜]˜Z[X›KˆƒBˆJKŒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝËÏØ[]‹Ï^[\ÝÚYˆ‹Y]ÙÏVÈ‘SUH—JCB™Yˆ\WÛ]\ÚX×Ù[]WÜ^[\Ý
Ø[]^[\ÝÚY
NƒBˆˆˆ”’SÔ’UHLˆ[]H^[\ÝˆˆˆƒBˆžNƒBˆ[]YY\ÜØYÙHHÙ[]WÛ]\ÚX×Ü^[\Ý
^[\ÝÚYØ[]
CBˆYˆ›Ý[]YƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆY\ÜØYÙ_JKBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ›Y\ÜØYÙHŽˆˆ”^[\ÝÜ^[\ÝÚYH[]YƒBˆJKŒBƒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈ[]H^[\ÝÜ^[\ÝÚYNˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ›[ÙHŽˆ™YÜ˜YY‹Bˆ™\œ›ÜˆŽˆ‘˜Z[YÈ[]H^[\ÝƒBˆJKŒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÛÙ™›[™KÜØ]™H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×ÛÙ™›[™WÜØ]™J
NƒBˆˆˆƒBˆ’SÔ’UHLˆØ]™H˜XÚÈ›ÜˆÙ™›[™H\Ý[š[™ËƒBˆ\Y[YÚX›Nˆ\Ù\œÈØ[ˆ\ŒHˆÈ\\ÝÚ[ˆØ]š[™ÈÙ™›[™KƒBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆØ[]H]K™Ù]
Ø[]‹ˆŠKœÝš\

CBˆ˜XÚ×ÚYH]K™Ù]
˜XÚ×ÚY‹ˆŠKœÝš\

CBˆÙ[™Ý\H]K™Ù]
œÙ[™Ý\‹˜[ÙJCBƒBˆYˆ›ÝØ[]Üˆ›Ý˜XÚ×ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“Z\ÜÚ[™ÈØ[]Üˆ˜XÚ×ÚYŸJKBƒBˆžNƒBˆÈØY]\ÚXÈ™YÚ\ÝžHÈÙ]\\Ý[™›ÃBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÈH™^

›Üˆ[ˆ™YÚ\ÝžVÈ˜XÚÜÈ—HYˆÈšY—HOH˜XÚ×ÚY
K›Û™JCBƒBˆYˆ›Ý˜XÚÎƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ•˜XÚÈ›Ý›Ý[™ŸJKBƒBˆ\\ÝÝØ[]H˜XÚË™Ù]
˜\\ÝØY™\ÜÈŠCBˆ\Ø[[Ý[HŒHÈŒHˆ\›ÜˆÙ™›[™HØ]™CBƒBˆÈ[™HÜ[Û˜[\Bˆ\ÜÙ[H˜[ÙCBˆYˆÙ[™Ý\[™\\ÝÝØ[][™Ø[]OH\\ÝÝØ[]ƒBˆYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆØ[]Ø˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
Ø[]Œ
JCBƒBˆYˆØ[]Ø˜[[˜ÙHH\Ø[[Ý[ƒBˆÈYXÝœ›ÛH\Ù\‹Ü™Y]È\\ÝBˆYÙ\–ÝØ[]HH›Ý[™
Ø[]Ø˜[[˜ÙHH\Ø[[Ý[ŠCBˆYÙ\–Ø\\ÝÝØ[]HH›Ý[™
›Ø]
YÙ\‹™Ù]
\\ÝÝØ[]Œ
JH
È\Ø[[Ý[ŠCBˆØ]™WÚœÛÛŠQÑT—Ñ’SKYÙ\ŠCBƒBˆÈÜ™X]H\˜[œØXÝ[ÛƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆHÃBˆ\HŽˆ›]\ÚX×ÛÙ™›[™WÝ\‹BˆÚYŽˆˆ“UTÒP×ÕT^Û[ŠÚZ[Š_K^Ú[
[YK[YJ
J_H‹Bˆ™œ›ÛHŽˆØ[]BˆÈŽˆ\\ÝÝØ[]Bˆ˜[[Ý[Žˆ\Ø[[Ý[Bˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆ˜XÚ×Ý]HŽˆ˜XÚË™Ù]
]H‹•[šÛ›ÝÛˆŠKBˆ[Y\Ý[\Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ›Y]HŽˆÈ™™X]\™HŽˆ›]\ÚXÈ‹˜Ø]YÛÜžHŽˆ›]\ÚX×Ý\ŸKBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆ\]WÛ\ÝØ›ØÚÊ\×Ø›ØÚÏQ˜[ÙJCBˆ\œÚ\ÝÛ›Ü›X[^™YÝ

CBƒBˆ\ÜÙ[HYCBˆ\›ÙÙÙ\‹š[™›Êˆ¼'ã­HÙ™›[™H\ˆÝØ[]H8¡¤ˆØ\\ÝÝØ[]HÝ\Ø[[Ý[Hˆ˜XÚÎˆÝ˜XÚ×ÚYHŠCBƒBˆÈØ]™HÈÙ™›[™HÝÜ˜YÙCBˆÙ™›[™WÙš[HHÜËœ]š›Ú[ŠUTÒP×ÔVSTÕ×ÑT‹ˆžÝØ[]WÛÙ™›[™KšœÛÛˆŠCBˆÙ™›[™WÙ]HHØYÚœÛÛŠÙ™›[™WÙš[KÈ˜XÚÜÈŽˆ×_JCBƒBˆYˆ˜XÚ×ÚY›Ý[ˆÙ™›[™WÙ]K™Ù]
˜XÚÜÈ‹×JNƒBˆÙ™›[™WÙ]KœÙ]Y˜][
˜XÚÜÈ‹×JK˜\[™
˜XÚ×ÚY
CBˆÙ™›[™WÙ]VÈ\]YØ]—HH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆØ]™WÚœÛÛŠÙ™›[™WÙš[KÙ™›[™WÙ]JCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆœØ]™YÛÙ™›[™HŽˆYKBˆ\ÜÙ[Žˆ\ÜÙ[Bˆ\Ø[[Ý[Žˆ\Ø[[Ý[Yˆ\ÜÙ[[ÙHBˆ›Y\ÜØYÙHŽˆ•˜XÚÈØ]™Y›ÜˆÙ™›[™H\Ý[š[™Èˆ
È
ˆÚ]\Ù[È\\ÝˆYˆ\ÜÙ[[ÙHˆŠCBˆJKŒBƒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÈ’SÔ’UHLˆÜ˜XÙY[YÜ˜Y][ÛƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈØ]™HÙ™›[™H˜XÚÈÝ˜XÚ×ÚYNˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ›[ÙHŽˆ™YÜ˜YY‹Bˆ™\œ›ÜˆŽˆ‘˜Z[YÈØ]™HÙ™›[™H˜XÚËˆÝÜ˜YÙH[\Ü˜\š[H[˜]˜Z[X›KˆƒBˆJKŒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÛÙ™›[™KÏØ[]ˆ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÛ]\ÚX×ÙÙ]ÛÙ™›[™JØ[]
NƒBˆˆˆƒBˆ’SÔ’UHLˆÙ][Ù™›[™H˜XÚÜÈ›ÜˆHØ[]ƒBˆ™]\›œÈ[˜XÚÈØš™XÝÈ›ÜˆÙ™›[™H^X˜XÚËƒBˆˆˆƒBˆžNƒBˆÙ™›[™WÙš[HHÜËœ]š›Ú[ŠUTÒP×ÔVSTÕ×ÑT‹ˆžÝØ[]WÛÙ™›[™KšœÛÛˆŠCBˆÙ™›[™WÙ]HHØYÚœÛÛŠÙ™›[™WÙš[KÈ˜XÚÜÈŽˆ×_JCBˆ˜XÚ×ÚYÈHÙ™›[™WÙ]K™Ù]
˜XÚÜÈ‹×JCBƒBˆÈØY]\ÚXÈ™YÚ\ÝžH[™Ù][˜XÚÈØš™XÝÃBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÜÈH×CBˆ›Üˆ˜XÚ×ÚY[ˆ˜XÚ×ÚYÎƒBˆ˜XÚÈH™^

›Üˆ[ˆ™YÚ\ÝžVÈ˜XÚÜÈ—HYˆÈšY—HOH˜XÚ×ÚY
K›Û™JCBˆYˆ˜XÚÎƒBˆ˜XÚÜË˜\[™
[œšXÚÝ˜XÚ×ÛYYXJ˜XÚÊJCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹BˆØ[]ŽˆØ[]Bˆ˜XÚÜÈŽˆ˜XÚÜËBˆ\]YØ]ŽˆÙ™›[™WÙ]K™Ù]
\]YØ]‹ˆŠCBˆJKŒBƒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈØYÙ™›[™H˜XÚÜÈ›ÜˆÝØ[]NˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ›[ÙHŽˆ™YÜ˜YY‹Bˆ™\œ›ÜˆŽˆ‘˜Z[YÈØYÙ™›[™H˜XÚÜÈƒBˆJKŒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÛÙ™›[™KÏØ[]‹Ï˜XÚ×ÚYˆ‹Y]ÙÏVÈ‘SUH—JCB™Yˆ\WÛ]\ÚX×Ü™[[Ý™WÛÙ™›[™JØ[]˜XÚ×ÚY
NƒBˆˆˆ”’SÔ’UHLˆ™[[Ý™H˜XÚÈœ›ÛHÙ™›[™HÝÜ˜YÙKˆˆˆƒBˆžNƒBˆÙ™›[™WÙš[HHÜËœ]š›Ú[ŠUTÒP×ÔVSTÕ×ÑT‹ˆžÝØ[]WÛÙ™›[™KšœÛÛˆŠCBˆÙ™›[™WÙ]HHØYÚœÛÛŠÙ™›[™WÙš[KÈ˜XÚÜÈŽˆ×_JCBƒBˆYˆ˜XÚ×ÚY[ˆÙ™›[™WÙ]K™Ù]
˜XÚÜÈ‹×JNƒBˆÙ™›[™WÙ]VÈ˜XÚÜÈ—Kœ™[[Ý™J˜XÚ×ÚY
CBˆÙ™›[™WÙ]VÈ\]YØ]—HH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆØ]™WÚœÛÛŠÙ™›[™WÙš[KÙ™›[™WÙ]JCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ›Y\ÜØYÙHŽˆ•˜XÚÈ™[[Ý™Yœ›ÛHÙ™›[™HÝÜ˜YÙHƒBˆJKŒBˆ[ÙNƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ•˜XÚÈ›Ý›Ý[™[ˆÙ™›[™HÝÜ˜YÙHƒBˆJKBƒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈ™[[Ý™HÙ™›[™H˜XÚÈÝ˜XÚ×ÚYNˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ›[ÙHŽˆ™YÜ˜YY‹Bˆ™\œ›ÜˆŽˆ‘˜Z[YÈ™[[Ý™HÙ™›[™H˜XÚÈƒBˆJKŒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝËÏØ[]‹Ï^[\ÝÚY‹ØY‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×Ü^[\ÝØYÝ˜XÚÊØ[]^[\ÝÚY
NƒBˆˆˆ”’SÔ’UHLˆY˜XÚÈÈ^[\ÝˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ˜XÚ×ÚYH]K™Ù]
˜XÚ×ÚY‹ˆŠKœÝš\

CBƒBˆYˆ›Ý˜XÚ×ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“Z\ÜÚ[™È˜XÚ×ÚYŸJKBƒBˆžNƒBˆYYY\ÜØYÙHHØYÝ˜XÚ×Ý×Ü^[\Ý
^[\ÝÚY˜XÚ×ÚYØ[]
CBˆYˆ›ÝYYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆY\ÜØYÙ_JKBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ›Y\ÜØYÙHŽˆ•˜XÚÈYYÈ^[\ÝƒBˆJKŒBƒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈY˜XÚÈÈ^[\ÝˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ›[ÙHŽˆ™YÜ˜YY‹Bˆ™\œ›ÜˆŽˆ‘˜Z[YÈY˜XÚÈÈ^[\ÝƒBˆJKŒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝËÏØ[]‹Ï^[\ÝÚY‹Ü™[[Ý™H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×Ü^[\ÝÜ™[[Ý™WÝ˜XÚÊØ[]^[\ÝÚY
NƒBˆˆˆ”’SÔ’UHLˆ™[[Ý™H˜XÚÈœ›ÛH^[\ÝˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ˜XÚ×ÚYH]K™Ù]
˜XÚ×ÚY‹ˆŠKœÝš\

CBƒBˆYˆ›Ý˜XÚ×ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“Z\ÜÚ[™È˜XÚ×ÚYŸJKBƒBˆžNƒBˆ™[[Ý™YY\ÜØYÙHHÜ™[[Ý™WÝ˜XÚ×Ùœ›ÛWÜ^[\Ý
^[\ÝÚY˜XÚ×ÚYØ[]
CBˆYˆ›Ý™[[Ý™YƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆY\ÜØYÙ_JKBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ›Y\ÜØYÙHŽˆ•˜XÚÈ™[[Ý™Yœ›ÛH^[\ÝƒBˆJKŒBƒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈ™[[Ý™H˜XÚÈœ›ÛH^[\ÝˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ›[ÙHŽˆ™YÜ˜YY‹Bˆ™\œ›ÜˆŽˆ‘˜Z[YÈ™[[Ý™H˜XÚÈœ›ÛH^[\ÝƒBˆJKŒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝËÏØ[]‹Ï^[\ÝÚYˆ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÛ]\ÚX×ÙÙ]Ü^[\ÝÝ˜XÚÜÊØ[]^[\ÝÚY
NƒBˆˆˆ”’SÔ’UHLˆÙ][˜XÚÈØš™XÝÈ›ÜˆH^[\ÝˆˆˆƒBˆžNƒBˆ^[\ÝÈHÙÙ]Ü^[\ÝÜ›ÝÜÊØ[]
CBˆ^[\ÝH™^

›Üˆ[ˆ^[\ÝÈYˆÈšY—HOH^[\ÝÚY
K›Û™JCBˆYˆ›Ý^[\ÝƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ”^[\Ý›Ý›Ý[™ŸJKBˆY˜]YHÚY˜]WÜ^[\ÝÊÜ^[\ÝJVÌCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆœ^[\ÝŽˆY˜]YBˆJKŒBƒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈØY^[\Ý˜XÚÜÎˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ›[ÙHŽˆ™YÜ˜YY‹Bˆ™\œ›ÜˆŽˆ‘˜Z[YÈØY^[\Ý˜XÚÜÈƒBˆJKŒBƒBƒBˆÈ8¥ 8¥ 8¥ ‹MNˆ]\ÚXËÔ^[\ÝÈÛ‹PÚZ[ˆ[YÜ˜][Ûˆ8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÛXœ˜\žH‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÛ]\ÚX×ÛXœ˜\žJ
NƒBˆˆˆƒBˆ‹MNˆÙ]]\ÚXÈXœ˜\žH›ÜˆY™\ÜÈ
ÚZ[‹Y\š]™Y
KƒBˆ™]\›œÈ[]\ÚX×Ý˜XÚ×ØY˜[œØXÝ[ÛœÈ›Üˆ\ÈY™\ÜËƒBˆˆˆƒBˆY™\ÜÈH
™\]Y\Ý˜\™ÜË™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝY™\ÜÎƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜Y™\ÜÈ™\]Z\™YŸJKBƒBˆžNƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆXœ˜\žHH×CBƒBˆÈ‹MXŽˆZ[Ù]Ùˆ[]Y˜XÚÈQÃBˆ[]YÝ˜XÚÜÈHÙ]

CBˆ›Üˆ[ˆÚZ[ŽƒBˆYˆ›Ý\Ú[œÝ[˜ÙJXÝ
NƒBˆÛÛ[YCBˆÝ\HH
™Ù]
\HŠHÜˆ™Ù]
šÚ[™ŠHÜˆˆŠK›ÝÙ\Š
CBˆYˆÝ\HOH›]\ÚX×Ý˜XÚ×Ù[]HŽƒBˆY]HH™Ù]
›Y]HŠHÜˆßCBˆ˜XÚ×ÚYHY]K™Ù]
˜XÚ×ÚYŠCBˆYˆ˜XÚ×ÚYƒBˆ[]YÝ˜XÚÜË˜Y
˜XÚ×ÚY
CBƒBˆ›Üˆ[ˆÚZ[ŽƒBˆYˆ›Ý\Ú[œÝ[˜ÙJXÝ
NƒBˆÛÛ[YCBƒBˆÝ\HH
™Ù]
\HŠHÜˆ™Ù]
šÚ[™ŠHÜˆˆŠK›ÝÙ\Š
CBˆYˆÝ\HOH›]\ÚX×Ý˜XÚ×ØYŽƒBˆY]HH™Ù]
›Y]HŠHÜˆßCBˆ˜XÚ×ÚYHY]K™Ù]
˜XÚ×ÚYŠHÜˆ™Ù]
ÚYŠCBƒBˆÈ‹MXŽˆÚÚ\[]Y˜XÚÜÃBˆYˆ˜XÚ×ÚY[ˆ[]YÝ˜XÚÜÎƒBˆÛÛ[YCBƒBˆÈÛ›H[˜ÛYH˜XÚÜÈYYžH\ÈY™\ÜÃBˆYˆ™Ù]
™œ›ÛHŠHOHY™\ÜÈÜˆY]K™Ù]
˜YYØžHŠHOHY™\ÜÎƒBˆXœ˜\žK˜\[™
ÃBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆ]HŽˆY]K™Ù]
]H‹•[šÛ›ÝÛˆŠKBˆ˜\\ÝŽˆY]K™Ù]
˜\\Ý‹•[šÛ›ÝÛˆŠKBˆ˜[[HŽˆY]K™Ù]
˜[[HŠKBˆ™\˜][ÛˆŽˆY]K™Ù]
™\˜][ÛˆŠKBˆœÛÝ\˜ÙWÝ\›ŽˆY]K™Ù]
œÛÝ\˜ÙWÝ\›ŠKBˆš\œ×ØÚYŽˆY]K™Ù]
š\œ×ØÚYŠKBˆ˜ÛÝ™\—Ý\›ŽˆY]K™Ù]
˜ÛÝ™\—Ý\›ŠKBˆ˜YYØžHŽˆY]K™Ù]
˜YYØžHŠHÜˆ™Ù]
™œ›ÛHŠKBˆ˜YYØ]Žˆ™Ù]
[Y\Ý[\ŠKBˆÚYŽˆ™Ù]
ÚYŠKBˆJCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ˜Y™\ÜÈŽˆY™\ÜËBˆ›Xœ˜\žHŽˆXœ˜\žKBˆÝ[Žˆ[ŠXœ˜\žJCBˆJKŒBƒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈØY]\ÚXÈXœ˜\žH›ÜˆØY™\ÜßNˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ‘˜Z[YÈØYXœ˜\žHŸJKLBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝÈ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÛ]\ÚX×Ü^[\ÝÊ
NƒBˆˆˆ‘Ù]^[\ÝÈ›ÜˆY™\ÜÈ
‹X˜XÚÙY
KˆˆˆƒBˆY™\ÜÈH
™\]Y\Ý˜\™ÜË™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝY™\ÜÎƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜Y™\ÜÈ™\]Z\™YŸJKBƒBˆžNƒBˆ^[\ÝÈHÙÙ]Ü^[\ÝÜ›ÝÜÊY™\ÜÊCBˆY˜]YHÚY˜]WÜ^[\ÝÊ^[\ÝÊCBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ˜Y™\ÜÈŽˆY™\ÜËBˆœ^[\ÝÈŽˆY˜]YBˆÝ[Žˆ[ŠY˜]Y
CBˆJKŒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈØY^[\ÝÈ›ÜˆØY™\ÜßNˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ‘˜Z[YÈØY^[\ÝÈ‹œ^[\ÝÈŽˆ×_JKŒBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝÈ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×Ü^[\Ý×ØÜ™X]J
NƒBˆˆˆÜ™X]HH™]È^[\Ý
‹X˜XÚÙY
KˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆY™\ÜÈH
]K™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

CBˆ]HH
]K™Ù]
]HŠHÜˆ]K™Ù]
›˜[YHŠHÜˆˆŠKœÝš\

CBˆ˜XÚ×ÚYÈH]K™Ù]
˜XÚ×ÚYÈŠHÜˆ×CBƒBˆYˆ›ÝY™\ÜÈÜˆ›Ý]NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜Y™\ÜÈ[™]H™\]Z\™YŸJKBƒBˆžNƒBˆYˆ›Ý\Ú[œÝ[˜ÙJ˜XÚ×ÚYË\Ý
NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜XÚ×ÚYÈ]\Ý™HH\ÝŸJKBˆ˜XÚ×ÚYÈHÜÝŠ˜XÚ×ÚY
KœÝš\

H›Üˆ˜XÚ×ÚY[ˆ˜XÚ×ÚYÈYˆÝŠ˜XÚ×ÚY
KœÝš\

WCBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÜÈH™YÚ\ÝžK™Ù]
˜XÚÜÈ‹×JHYˆ\Ú[œÝ[˜ÙJ™YÚ\ÝžKXÝ
H[ÙH×CBˆÛ›ÝÛ—Ý˜XÚ×ÚYÈHÃBˆÝŠ˜XÚË™Ù]
šYŠHÜˆˆŠCBˆ›Üˆ˜XÚÈ[ˆ˜XÚÜÃBˆYˆ\Ú[œÝ[˜ÙJ˜XÚËXÝ
H[™˜XÚË™Ù]
šYŠCBˆCBˆYˆ[žJ˜XÚ×ÚY›Ý[ˆÛ›ÝÛ—Ý˜XÚ×ÚYÈ›Üˆ˜XÚ×ÚY[ˆ˜XÚ×ÚYÊNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ•˜XÚÈ›Ý›Ý[™ŸJKBƒBˆ^[\ÝHØÜ™X]WÛ]\ÚX×Ü^[\Ý
Y™\ÜË]JCBˆ›Üˆ˜XÚ×ÚY[ˆ˜XÚ×ÚYÎƒBˆØYÝ˜XÚ×Ý×Ü^[\Ý
^[\ÝÈšY—K˜XÚ×ÚYY™\ÜÊCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYKœ^[\ÝŽˆ^[\ÝJKŒCBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈÜ™X]H^[\Ý›ÜˆØY™\ÜßNˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ‘˜Z[YÈÜ™X]H^[\ÝŸJKŒBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝËØÜ™X]H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×Ü^[\Ý×ØÜ™X]WØ[X\Ê
NƒBˆˆˆ[X\È›Üˆ^[\ÝÜ™X][Ûˆ
Ø[][Ù[JKˆˆˆƒBˆ™]\›ˆ\WÛ]\ÚX×Ü^[\Ý×ØÜ™X]J
CBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝËØYÝ˜XÚÈ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×Ü^[\Ý×ØYÝ˜XÚÊ
NƒBˆˆˆYH˜XÚÈÈH^[\Ý
‹X˜XÚÙY
KˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆY™\ÜÈH
]K™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

CBˆ^[\ÝÚYH
]K™Ù]
œ^[\ÝÚYŠHÜˆˆŠKœÝš\

CBˆ˜XÚ×ÚYH
]K™Ù]
˜XÚ×ÚYŠHÜˆˆŠKœÝš\

CBƒBˆYˆ›ÝY™\ÜÈÜˆ›Ý^[\ÝÚYÜˆ›Ý˜XÚ×ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜Y™\ÜË^[\ÝÚY[™˜XÚ×ÚY™\]Z\™YŸJKBƒBˆžNƒBˆYYY\ÜØYÙHHØYÝ˜XÚ×Ý×Ü^[\Ý
^[\ÝÚY˜XÚ×ÚYY™\ÜÊCBˆYˆ›ÝYYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆY\ÜØYÙ_JKBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK›Y\ÜØYÙHŽˆ•˜XÚÈYYŸJKŒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈY˜XÚÈÝ˜XÚ×ÚYHÈ^[\ÝÜ^[\ÝÚYNˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ‘˜Z[YÈY˜XÚÈŸJKŒBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝËÏ^[\ÝÚY‹Ú][\È‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×Ü^[\ÝØYÚ][J^[\ÝÚY
NƒBˆˆˆYH˜XÚÈÈH^[\Ý
‹X˜XÚÙY
KˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆY™\ÜÈH
]K™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

CBˆ˜XÚ×ÚYH
]K™Ù]
˜XÚ×ÚYŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝY™\ÜÈÜˆ›Ý˜XÚ×ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜Y™\ÜÈ[™˜XÚ×ÚY™\]Z\™YŸJKBƒBˆžNƒBˆYYY\ÜØYÙHHØYÝ˜XÚ×Ý×Ü^[\Ý
^[\ÝÚY˜XÚ×ÚYY™\ÜÊCBˆYˆ›ÝYYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆY\ÜØYÙ_JKBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK›Y\ÜØYÙHŽˆ•˜XÚÈYYŸJKŒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈY˜XÚÈÝ˜XÚ×ÚYHÈ^[\ÝÜ^[\ÝÚYNˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ‘˜Z[YÈY˜XÚÈŸJKŒBƒBƒB\œ›Ý]JBˆ‹Ø\KÛ]\ÚXËÜ^[\ÝËÏ^[\ÝÚY‹Ú][\ËÏ˜XÚ×ÚYˆ‹BˆY]ÙÏVÈ‘SUH—KBˆ[™Ú[H˜\WÛ]\ÚX×Ü^[\ÝÜ™[[Ý™WÚ][WÝŒˆ‹BŠCB™Yˆ\WÛ]\ÚX×Ü^[\ÝÜ™[[Ý™WÚ][J^[\ÝÚY˜XÚ×ÚY
NƒBˆˆˆ”™[[Ý™HH˜XÚÈœ›ÛHH^[\Ý
‹X˜XÚÙY
KˆˆˆƒBˆY™\ÜÈH
™\]Y\Ý˜\™ÜË™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝY™\ÜÈÜˆ›Ý˜XÚ×ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜Y™\ÜÈ[™˜XÚ×ÚY™\]Z\™YŸJKBƒBˆžNƒBˆ™[[Ý™YY\ÜØYÙHHÜ™[[Ý™WÝ˜XÚ×Ùœ›ÛWÜ^[\Ý
^[\ÝÚY˜XÚ×ÚYY™\ÜÊCBˆYˆ›Ý™[[Ý™YƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆY\ÜØYÙ_JKBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK›Y\ÜØYÙHŽˆ•˜XÚÈ™[[Ý™YŸJKŒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈ™[[Ý™H˜XÚÈÝ˜XÚ×ÚYHœ›ÛH^[\ÝÜ^[\ÝÚYNˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ‘˜Z[YÈ™[[Ý™H˜XÚÈŸJKŒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^[\ÝÝ\]H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×Ü^[\ÝÝ\]J
NƒBˆˆˆƒBˆ‹MNˆ\]H^[\Ý
Üš]\ÈÛ‹XÚZ[ˆ˜[œØXÝ[ÛŠKƒBˆXÝ[ÛœÎˆÜ™X]KYÝ˜XÚË™[[Ý™WÝ˜XÚË™[Ü™\ƒBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆY™\ÜÈH]K™Ù]
˜Y™\ÜÈ‹ˆŠKœÝš\

CBˆXÝ[ÛˆH]K™Ù]
˜XÝ[Ûˆ‹ˆŠKœÝš\

CBƒBˆYˆ›ÝY™\ÜÈÜˆ›ÝXÝ[ÛŽƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜Y™\ÜÈ[™XÝ[Ûˆ™\]Z\™YŸJKBƒBˆžNƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBƒBˆÈXÝ[ÛŽˆÜ™X]CBˆYˆXÝ[ÛˆOH˜Ü™X]HŽƒBˆ˜[YHH]K™Ù]
›˜[YH‹ˆŠKœÝš\

CBˆYˆ›Ý˜[YNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ›˜[YH™\]Z\™Y›ÜˆÜ™X]HXÝ[ÛˆŸJKBƒBˆ^[\ÝÚYHˆœÞÚ[
[YK[YJ
J_WÞÜÙXÜ™]ËÚÙ[—Ú^

_HƒBˆÚYHˆ”VSTÕPÔ‘PUK^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBƒBˆHÃBˆ\HŽˆœ^[\ÝØÜ™X]H‹BˆšÚ[™Žˆ›]\ÚXÈ‹Bˆ™œ›ÛHŽˆY™\ÜËBˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ›Y]HŽˆÃBˆœ^[\ÝÚYŽˆ^[\ÝÚYBˆ›˜[YHŽˆ˜[YKBˆ›ÝÛ™\ˆŽˆY™\ÜËBˆš\ÚXš[]HŽˆ]K™Ù]
š\ÚXš[]H‹œš]˜]HŠKBˆCBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYKÚYŽˆÚYœ^[\ÝÚYŽˆ^[\ÝÚYJKŒBƒBˆÈXÝ[ÛŽˆYÝ˜XÚÃBˆ[YˆXÝ[ÛˆOH˜YÝ˜XÚÈŽƒBˆ^[\ÝÚYH]K™Ù]
œ^[\ÝÚY‹ˆŠKœÝš\

CBˆ˜XÚ×ÚYH]K™Ù]
˜XÚ×ÚY‹ˆŠKœÝš\

CBƒBˆYˆ›Ý^[\ÝÚYÜˆ›Ý˜XÚ×ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆœ^[\ÝÚY[™˜XÚ×ÚY™\]Z\™YŸJKBƒBˆÚYHˆ”VSTÕPQ^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBƒBˆHÃBˆ\HŽˆœ^[\ÝØYÝ˜XÚÈ‹BˆšÚ[™Žˆ›]\ÚXÈ‹Bˆ™œ›ÛHŽˆY™\ÜËBˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ›Y]HŽˆÃBˆœ^[\ÝÚYŽˆ^[\ÝÚYBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆœÜÚ][ÛˆŽˆ]K™Ù]
œÜÚ][ÛˆŠKBˆCBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYKÚYŽˆÚYJKŒBƒBˆÈXÝ[ÛŽˆ™[[Ý™WÝ˜XÚÃBˆ[YˆXÝ[ÛˆOHœ™[[Ý™WÝ˜XÚÈŽƒBˆ^[\ÝÚYH]K™Ù]
œ^[\ÝÚY‹ˆŠKœÝš\

CBˆ˜XÚ×ÚYH]K™Ù]
˜XÚ×ÚY‹ˆŠKœÝš\

CBƒBˆYˆ›Ý^[\ÝÚYÜˆ›Ý˜XÚ×ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆœ^[\ÝÚY[™˜XÚ×ÚY™\]Z\™YŸJKBƒBˆÚYHˆ”VSTÕT‘SSÕ‘K^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBƒBˆHÃBˆ\HŽˆœ^[\ÝÜ™[[Ý™WÝ˜XÚÈ‹BˆšÚ[™Žˆ›]\ÚXÈ‹Bˆ™œ›ÛHŽˆY™\ÜËBˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ›Y]HŽˆÃBˆœ^[\ÝÚYŽˆ^[\ÝÚYBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆCBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYKÚYŽˆÚYJKŒBƒBˆÈXÝ[ÛŽˆ™[Ü™\ƒBˆ[YˆXÝ[ÛˆOHœ™[Ü™\ˆŽƒBˆ^[\ÝÚYH]K™Ù]
œ^[\ÝÚY‹ˆŠKœÝš\

CBˆ˜XÚ×ÚYÈH]K™Ù]
˜XÚ×ÚYÈŠCBƒBˆYˆ›Ý^[\ÝÚYÜˆ›Ý\Ú[œÝ[˜ÙJ˜XÚ×ÚYË\Ý
NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆœ^[\ÝÚY[™˜XÚ×ÚYÈ\œ˜^H™\]Z\™YŸJKBƒBˆÚYHˆ”VSTÕT‘SÔ‘T‹^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBƒBˆHÃBˆ\HŽˆœ^[\ÝÜ™[Ü™\ˆ‹BˆšÚ[™Žˆ›]\ÚXÈ‹Bˆ™œ›ÛHŽˆY™\ÜËBˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ›Y]HŽˆÃBˆœ^[\ÝÚYŽˆ^[\ÝÚYBˆ˜XÚ×ÚYÈŽˆ˜XÚ×ÚYËBˆCBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYKÚYŽˆÚYJKŒBƒBˆÈ‹MXŽˆXÝ[ÛŽˆ˜XÚ×Ù[]H
\\ÝØ[ˆ[]H˜XÚÈYˆ›Ý[ˆ^[\ÝÊCBˆ[YˆXÝ[ÛˆOH˜XÚ×Ù[]HŽƒBˆ˜XÚ×ÚYH]K™Ù]
˜XÚ×ÚY‹ˆŠKœÝš\

CBƒBˆYˆ›Ý˜XÚ×ÚYƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜XÚ×ÚY™\]Z\™YŸJKBƒBˆÈ‹MYˆ˜[Y]H˜XÚÈØ[ˆ™H[]Y
›È^\Ë›È\ÊCBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÈH™^

›Üˆ[ˆ™YÚ\ÝžK™Ù]
˜XÚÜÈ‹×JHYˆ™Ù]
šYŠHOH˜XÚ×ÚY
K›Û™JCBƒBˆYˆ›Ý˜XÚÎƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ•PÒ×Ó“ÕÑ“ÕS‘‹Bˆ›Y\ÜØYÙHŽˆ•˜XÚÈ›Ý›Ý[™ƒBˆJKBƒBˆÈÛ›H\\ÝØ[ˆ[]HZ\ˆÝÛˆ˜XÚÃBˆYˆ˜XÚË™Ù]
˜\\ÝØY™\ÜÈŠHOHY™\ÜÎƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ•SUUÔ’V‘Q‹Bˆ›Y\ÜØYÙHŽˆ–[ÝHØ[ˆÛ›H[]H[Ý\ˆÝÛˆ˜XÚÜÈƒBˆJKÃBƒBˆÈÚXÚÈ^HÛÝ[Bˆ^WØÛÝ[H[Š™YÚ\ÝžK™Ù]
œ^\È‹ßJK™Ù]
˜XÚ×ÚY×JJCBˆYˆ^WØÛÝ[ˆƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ•PÒ×ÒT×ÔVTÈ‹Bˆ›Y\ÜØYÙHŽˆˆØ[››Ý[]H˜XÚÈÚ]Ü^WØÛÝ[H^\ËˆÛ›H˜XÚÜÈÚ]›È[™ØYÙ[Y[Ø[ˆ™H[]Yˆ‹Bˆœ^WØÛÝ[Žˆ^WØÛÝ[BˆJKBƒBˆÈÚXÚÈ\ÈÝ[Bˆ\×ÝÝ[H›Ø]
˜XÚË™Ù]
\×ÝÝ[‹
JCBˆYˆ\×ÝÝ[ˆƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ•PÒ×ÒT×ÕTÈ‹Bˆ›Y\ÜØYÙHŽˆˆØ[››Ý[]H˜XÚÈÚ]Ý\×ÝÝ[Hˆ[ˆ\Ëˆ\Y˜XÚÜÈ\™H[˜Üž\Y[™™]Z[™Y›Üˆ[ÕZ[™\ˆ™]Ø\™Ëˆ‹Bˆ\×ÝÝ[Žˆ\×ÝÝ[BˆJKBƒBˆÈÚXÚÈYˆ˜XÚÈ\È™Y™\™[˜ÙY[ˆ[žH^[\ÝÃBˆ™Y™\™[˜ÙYÜ^[\ÝÈH×CBˆ›Üˆ[ˆÚZ[ŽƒBˆYˆ›Ý\Ú[œÝ[˜ÙJXÝ
NƒBˆÛÛ[YCBƒBˆÝ\HH
™Ù]
\HŠHÜˆ™Ù]
šÚ[™ŠHÜˆˆŠK›ÝÙ\Š
CBƒBˆÈÚXÚÈ^[\ÝØYÝ˜XÚÈ˜[œØXÝ[ÛœÃBˆYˆÝ\HOHœ^[\ÝØYÝ˜XÚÈŽƒBˆY]HH™Ù]
›Y]HŠHÜˆßCBˆYˆY]K™Ù]
˜XÚ×ÚYŠHOH˜XÚ×ÚYƒBˆ^[\ÝÚYHY]K™Ù]
œ^[\ÝÚYŠCBˆÈÚXÚÈYˆ˜XÚÈØ\È]\ˆ™[[Ý™Yœ›ÛH\È^[\ÝBˆ™[[Ý™YH˜[ÙCBˆ›Üˆ]\—Ý[ˆÚZ[ŽƒBˆYˆ›Ý\Ú[œÝ[˜ÙJ]\—ÝXÝ
NƒBˆÛÛ[YCBˆ]\—Ý\HH
]\—Ý™Ù]
\HŠHÜˆ]\—Ý™Ù]
šÚ[™ŠHÜˆˆŠK›ÝÙ\Š
CBˆYˆ]\—Ý\HOHœ^[\ÝÜ™[[Ý™WÝ˜XÚÈŽƒBˆ]\—ÛY]HH]\—Ý™Ù]
›Y]HŠHÜˆßCBˆYˆ
]\—ÛY]K™Ù]
œ^[\ÝÚYŠHOH^[\ÝÚY[™Bˆ]\—ÛY]K™Ù]
˜XÚ×ÚYŠHOH˜XÚ×ÚY
NƒBˆ™[[Ý™YHYCBˆœ™XZÃBƒBˆYˆ›Ý™[[Ý™Y[™^[\ÝÚY›Ý[ˆ™Y™\™[˜ÙYÜ^[\ÝÎƒBˆ™Y™\™[˜ÙYÜ^[\ÝË˜\[™
^[\ÝÚY
CBƒBˆÈYˆ˜XÚÈ\È[ˆ^[\ÝË™]\›ˆ\œ›ÜˆÚ]\ÝBˆYˆ™Y™\™[˜ÙYÜ^[\ÝÎƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ•PÒ×ÒS—ÔVSTÕÈ‹Bˆ›Y\ÜØYÙHŽˆ•˜XÚÈ\È\ÙY[ˆ^[\ÝËˆ™[[Ý™Hœ›ÛH^[\ÝÈš\œÝˆ‹Bˆœ^[\ÝÈŽˆ™Y™\™[˜ÙYÜ^[\ÝÃBˆJKBƒBˆÈ˜XÚÈ\È›Ý™Y™\™[˜ÙY›ØÙYYÚ][][ÛƒBˆÚYHˆ•PÒËQSUK^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBƒBˆHÃBˆ\HŽˆ›]\ÚX×Ý˜XÚ×Ù[]H‹BˆšÚ[™Žˆ›]\ÚXÈ‹Bˆ™œ›ÛHŽˆY™\ÜËBˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹Bˆ›Y]HŽˆÃBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆ™[]YØžHŽˆY™\ÜËBˆCBˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYKÚYŽˆÚYJKŒBƒBˆ[ÙNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆˆ’[˜[YXÝ[ÛŽˆØXÝ[ÛŸHŸJKBƒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆ\›ÙÙÙ\‹™\œ›ÜŠˆ‘˜Z[YÈ\]H^[\ÝˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ‘˜Z[YÈ\]H^[\ÝŸJKLBƒBƒBˆÈ8¥ 8¥ 8¥ ]\ÚXÈ[[Y]žH	ˆ‘H
˜Z[‹]ËQX\›ŠHTH8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÝ[[Y]žKÜÝ]È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÛ]\ÚX×Ý[[Y]žWÜÝ]Ê
NƒBˆˆˆƒBˆÙ]]\ÚXÈ[[Y]žHÝ]\ÝXÜÈ[˜ÛY[™È™]Ø\™\ÝšX][ÛˆÛÛËƒBƒBˆ™]\›œÎƒBˆHRHÛÛ˜[[˜ÙH[™Ý]ÃBˆH™]ÛÜšÈÛÛ˜[[˜ÙH[™Ý]ÃBˆH‘H
˜Z[‹]ËQX\›ŠHÝ]ÃBˆH™XÙ[]\ÚXÈ^H™]Ø\™ÃBˆˆˆƒBˆZWÜÛÛHÙ]ØZWÜÛÛÜÝ]J
CBˆ™]ÛÜš×ÜÛÛHÙ]Û™]ÛÜš×ÜÛÛÜÝ]J
CBˆ™WÜÝ]HHÙ]Ý™WÜÝ]J
CBƒBˆÈÙ]™XÙ[]\ÚXÈ[[Y]žH˜[œØXÝ[ÛœÃBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆ™XÙ[Û]\ÚX×Ü™]Ø\™ÈHÃBˆ›Üˆ[ˆÚZ[–ËLL—CBˆYˆ™Ù]
\HŠH[ˆ
›]\ÚX×Ü^WÜ™]Ø\™‹›]\ÚX×Ý\ŠCBˆ[™™Ù]
œ™]Ø\™ÜÜ]ŠCBˆVËLŒ—HÈ\ÝŒBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœ™]Ø\™Ù\ÝšX][ÛˆŽˆÃBˆ˜\\ÝÜ\˜Ù[Žˆ[
UTÒP×Ô‘UÐT‘ÐT•TÕÔTÑS•
ˆL
KBˆ›™]ÛÜš×Ü\˜Ù[Žˆ[
UTÒP×Ô‘UÐT‘Ó‘UÓÔ’×ÔTÑS•
ˆL
KBˆ˜ZWÝ™WÜ\˜Ù[Žˆ[
UTÒP×Ô‘UÐT‘ÐRWÔTÑS•
ˆL
CBˆKBˆœÛÛÈŽˆÃBˆ˜ZWÜÛÛŽˆÃBˆ˜˜[[˜ÙHŽˆZWÜÛÛ™Ù]
˜ZWÜÛÛØ˜[[˜ÙH‹
KBˆÝ[Û]\ÚX×ØÛÛšX][ÛœÈŽˆZWÜÛÛ™Ù]
Ý[Û]\ÚX×Ý\È‹
KBˆÝ[Ù\ÝšX]YŽˆZWÜÛÛ™Ù]
Ý[ØZWÙ\ÝšX]Y‹
KBˆœ™]Ø\™×ØÛÝ[ŽˆZWÜÛÛ™Ù]
Ý[ØZWÜ™]Ø\™×ØÛÝ[‹
KBˆ›\ÝÙ\ÝšX][ÛˆŽˆZWÜÛÛ™Ù]
›\ÝÙ\ÝšX][Û—Ý[YHŠCBˆKBˆ›™]ÛÜš×ÜÛÛŽˆÃBˆ˜˜[[˜ÙHŽˆ™]ÛÜš×ÜÛÛ™Ù]
›™]ÛÜš×ÜÛÛØ˜[[˜ÙH‹
KBˆÝ[ØÛÛšX][ÛœÈŽˆ™]ÛÜš×ÜÛÛ™Ù]
Ý[Û]\ÚX×ØÛÛšX][ÛœÈ‹
KBˆÝ[Ù\ÝšX]YŽˆ™]ÛÜš×ÜÛÛ™Ù]
Ý[Ù\ÝšX]YÝ×Û›Ù\È‹
KBˆ™\ÝšX][Û—ØÛÝ[Žˆ™]ÛÜš×ÜÛÛ™Ù]
™\ÝšX][Û—ØÛÝ[‹
KBˆ›\ÝÙ\ÝšX][ÛˆŽˆ™]ÛÜš×ÜÛÛ™Ù]
›\ÝÙ\ÝšX][Û—Ý[YHŠCBˆCBˆKBˆ™HŽˆÃBˆÝ[Ý˜Z[š[™×Ù]WÜÚ[ÈŽˆ™WÜÝ]K™Ù]
Ý[Ý˜Z[š[™×Ù]WÜÚ[È‹
KBˆÝ[Ù\ÝšX]YŽˆ™WÜÝ]K™Ù]
Ý[Ý™WÙ\ÝšX]Y‹
KBˆ˜XÝ]™WÙ]šXÙ\ÈŽˆ[Š™WÜÝ]K™Ù]
™]šXÙWØÛÛšX][ÛœÈ‹ßJJKBˆ›\ÝÙ\ÝšX][ÛˆŽˆ™WÜÝ]K™Ù]
›\ÝÙ\ÝšX][Û—Ý[YHŠCBˆKBˆœ™XÙ[Ü™]Ø\™ÈŽˆ™XÙ[Û]\ÚX×Ü™]Ø\™ÃBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÝ™KÜÝ]\È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝ™WÜÝ]\Ê
NƒBˆˆˆƒBˆÙ]˜Z[‹]ËQX\›ˆÝ]\È›ÜˆH™\]Y\Ý[™ÈØ[]ƒBƒBˆ]Y\žH\˜[\ÎƒBˆHØ[]ˆØ[]Y™\ÜÈ
Ü[Û˜[ÚÝÜÈÛØ˜[Ý]ÈYˆ›Ý›ÝšYY
CBˆˆˆƒBˆØ[]H™\]Y\Ý˜\™ÜË™Ù]
Ø[]‹ˆŠKœÝš\

CBˆ™WÜÝ]HHÙ]Ý™WÜÝ]J
CBˆZWÜÛÛHÙ]ØZWÜÛÛÜÝ]J
CBƒBˆ™\ÜÛœÙHHÃBˆ›ÚÈŽˆYKBˆ˜ZWÜÛÛØ˜[[˜ÙHŽˆZWÜÛÛ™Ù]
˜ZWÜÛÛØ˜[[˜ÙH‹
KBˆÝ[Ý˜Z[š[™×Ù]WÜÚ[ÈŽˆ™WÜÝ]K™Ù]
Ý[Ý˜Z[š[™×Ù]WÜÚ[È‹
KBˆÝ[Ù\ÝšX]YŽˆ™WÜÝ]K™Ù]
Ý[Ý™WÙ\ÝšX]Y‹
KBˆ˜XÝ]™WÙ]šXÙ\ÈŽˆ[Š™WÜÝ]K™Ù]
™]šXÙWØÛÛšX][ÛœÈ‹ßJJCBˆCBƒBˆYˆØ[]ƒBˆÈš[™ÛÛšX][ÛœÈœ›ÛH]šXÙ\ÈÝÛ™YžH\ÈØ[]Bˆ]šXÙWØÛÛšX][ÛœÈH™WÜÝ]K™Ù]
™]šXÙWØÛÛšX][ÛœÈ‹ßJCBˆØ[]Ù]šXÙ\ÈHÃBˆÈ™]šXÙWÚYŽˆ]—ÚY
Š™]_CBˆ›Üˆ]—ÚY]H[ˆ]šXÙWØÛÛšX][ÛœËš][\Ê
CBˆYˆ]K™Ù]
Ø[]ŠHOHØ[]BˆCBˆ™\ÜÛœÙVÈØ[]—HHØ[]Bˆ™\ÜÛœÙVÈØ[]Ù]šXÙ\È—HHØ[]Ù]šXÙ\ÃBˆ™\ÜÛœÙVÈØ[]ÝÝ[ØÛÛšX][ÛœÈ—HHÝ[JBˆ™Ù]
Ý[ØÛÛšX][ÛœÈ‹
H›Üˆ[ˆØ[]Ù]šXÙ\ÃBˆ
CBƒBˆ™]\›ˆœÛÛšYžJ™\ÜÛœÙJKŒBƒBƒB\œ›Ý]J‹Ø\KÝ™KØÛÛšX]H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝ™WØÛÛšX]J
NƒBˆˆˆƒBˆ™XÛÜ™H‘H˜Z[š[™È]HÛÛšX][Û‹ƒBƒBˆ^[ØYƒBˆH]šXÙWÚYˆ]šXÙHY[YšY\ˆ
™\]Z\™Y
CBˆHØ[]ˆØ[]Y™\ÜÈ
™\]Z\™Y
CBˆH]WÝ\Nˆ\HÙˆ]H
]\ÚX×Ý[[Y]žKÜ×Ùš]š[™Ë\ÚX×Ý˜[Y][Û‹[ÝÜÙ[œÛÜŠCBˆH]WÜÚ[Îˆ[X™\ˆÙˆ]HÚ[È
Y˜][ˆJCBˆHÜ×Ù]NˆÔÈÛÛÜ™[˜]\ÈÛ]™ßH
Ü[Û˜[
CBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ]šXÙWÚYH
]K™Ù]
™]šXÙWÚYŠHÜˆˆŠKœÝš\

CBˆØ[]H
]K™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

CBˆ]WÝ\HH
]K™Ù]
™]WÝ\HŠHÜˆˆŠKœÝš\

HÜˆ™Ù[™\šXÈƒBˆ]WÜÚ[ÈH[
]K™Ù]
™]WÜÚ[È‹JJCBˆÜ×Ù]HH]K™Ù]
™Ü×Ù]HŠCBƒBˆYˆ›Ý]šXÙWÚYÜˆ›ÝØ[]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ™]šXÙWÚY[™Ø[]™\]Z\™YŸJKBƒBˆ™\Ý[H™XÛÜ™Ý˜Z[š[™×ØÛÛšX][ÛŠBˆ]šXÙWÚYY]šXÙWÚYBˆØ[]ØY™\ÜÏ]Ø[]Bˆ]WÝ\OY]WÝ\KBˆ]WÜÚ[ÏY]WÜÚ[ËBˆÜ×Ù]OYÜ×Ù]CBˆ
CBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ˜ÛÛšX][ÛˆŽˆ™\Ý[BˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÝ™KÙ\ÝšX]H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝ™WÙ\ÝšX]J
NƒBˆˆˆƒBˆšYÙÙ\ˆ‘H™]Ø\™\ÝšX][Ûˆ
YZ[ˆÛ›JKƒBƒBˆ^[ØYƒBˆHYZ[—ÜÙXÜ™]ˆYZ[ˆ]][XØ][ÛƒBˆHZ[—ØÛÛšX][ÛœÎˆZ[š[][HÛÛšX][ÛœÈÈ]X[YžH
Y˜][ˆL
CBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆYZ[—ÜÙXÜ™]H
]K™Ù]
˜YZ[—ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆZ[—ØÛÛšX][ÛœÈH[
]K™Ù]
›Z[—ØÛÛšX][ÛœÈ‹L
JCBƒBˆÈ˜[Y]HYZ[ˆXØÙ\ÜÃBˆ^XÝYÜÙXÜ™]HÜË™Ù][ŠQRS—ÔÑPÔ‘UŠHÜˆÜË™Ù][Š•“Ó“Ô×ÐQRS—ÔÑPÔ‘UŠCBˆYˆ›Ý^XÝYÜÙXÜ™]ÜˆYZ[—ÜÙXÜ™]OH^XÝYÜÙXÜ™]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ•[˜]]Üš^™YŸJKÃBƒBˆÚYÈH\ÝšX]WÝ™WÜ™]Ø\™ÊZ[—ØÛÛšX][ÛœÏ[Z[—ØÛÛšX][ÛœÊCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ™\ÝšX]YØÛÝ[Žˆ[ŠÚYÊKBˆÚYÈŽˆÚYÃBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÛ™]ÛÜšËÜÛÛÜÝ]\È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÛ™]ÛÜš×ÜÛÛÜÝ]\Ê
NƒBˆˆˆ‘Ù]™]ÛÜšÈÛÛÝ]\ËˆˆˆƒBˆÛÛHÙ]Û™]ÛÜš×ÜÛÛÜÝ]J
CBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÛÛŽˆÛÛBˆJKŒBƒBƒBˆÈ8¥ 8¥ 8¥ TÒPÈ	ˆ[ÕZ[™\ˆÛÛšX][Ûˆ[™Ú[È8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BƒB\œ›Ý]J‹Ø\KØ\ÚXËØÛÛšX]KØ›ØÚÈ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØ\ÚX×ØÛÛšX]WØ›ØÚÊ
NƒBˆˆˆƒBˆ™XÛÜ™TÒPÈÛÛšX][Ûˆ›ÜˆÝÜš[™ËÙ[˜Üž\[™È›ØÚÈ]KƒBƒBˆTÒPÜÈ[H™]ÛÜšÈžNƒBˆHÝÜš[™È[˜Üž\Y›ØÚÈ]CBˆHÜYY[™È\˜[œØXÝ[Ûˆ˜[Y][ÛƒBˆHÝ\Ü[™ÈÙ™›[™H˜[œØXÝ[ÛœÈ
˜Y[Ó›ÙKÜÝ\š]˜[[ÙJCBƒBˆ^[ØYƒBˆH]šXÙWÚYˆTÒPÈY[YšY\ˆ
™\]Z\™Y
CBˆHØ[]ˆÝÛ™\ˆØ[]Y™\ÜÈ
™\]Z\™Y
CBˆH›ØÚ×Ú\Úˆ\ÚÙˆ›ØÚÈ™Z[™ÈÝÜ™YBˆH›ØÚ×ÚZYÚˆ›ØÚÈZYÚBˆHØÛÝ[ˆ[X™\ˆÙˆ˜[œØXÝ[ÛœÈ[ˆ›ØÚÃBˆHÛÛšX][Û—Ý\Nˆ˜›ØÚ×ÜÝÜ˜YÙH‹›™]ÛÜš×Ü™[^H‹›Ù™›[™WÝƒBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ]šXÙWÚYH
]K™Ù]
™]šXÙWÚYŠHÜˆˆŠKœÝš\

CBˆØ[]H
]K™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

CBˆ›ØÚ×Ú\ÚH]K™Ù]
˜›ØÚ×Ú\ÚŠCBˆ›ØÚ×ÚZYÚH]K™Ù]
˜›ØÚ×ÚZYÚŠCBˆØÛÝ[H]K™Ù]
ØÛÝ[‹
CBˆÛÛšX][Û—Ý\HH]K™Ù]
˜ÛÛšX][Û—Ý\H‹˜›ØÚ×ÜÝÜ˜YÙHŠCBƒBˆYˆ›Ý]šXÙWÚYÜˆ›ÝØ[]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ™]šXÙWÚY[™Ø[]™\]Z\™YŸJKBƒBˆÈX\ÛÛšX][Ûˆ\HÈ]WÝ\CBˆ\WÛX\[™ÈHÃBˆ˜›ØÚ×ÜÝÜ˜YÙHŽˆ˜\ÚX×Ø›ØÚ×ÜÝÜ˜YÙH‹Bˆ›™]ÛÜš×Ü™[^HŽˆ˜\ÚX×Û™]ÛÜš×Ü™[^H‹Bˆ›Ù™›[™WÝŽˆ˜\ÚX×ÛÙ™›[™WÝƒBˆCBˆ]WÝ\HH\WÛX\[™Ë™Ù]
ÛÛšX][Û—Ý\K˜\ÚX×Ø›ØÚ×ÜÝÜ˜YÙHŠCBƒBˆÈØ[Ý[]HÚ[È˜\ÙYÛˆÛÛšX][ÛƒBˆÈ[Ü™H˜[œØXÝ[ÛœÈH[Ü™HÛÜšÈH[Ü™HÚ[ÃBˆ˜\ÙWÜÚ[ÈHCBˆYˆØÛÝ[ƒBˆ˜\ÙWÜÚ[È
ÏHZ[Š[
ØÛÝ[
HËÈLL
HÈ\È
ÌL›Û\ÈÚ[ÃBƒBˆ›ØÚ×Ù]HHÃBˆ˜›ØÚ×Ú\ÚŽˆ›ØÚ×Ú\ÚBˆ˜›ØÚ×ÚZYÚŽˆ›ØÚ×ÚZYÚBˆØÛÝ[ŽˆØÛÝ[Bˆ˜ÛÛšX][Û—Ý\HŽˆÛÛšX][Û—Ý\CBˆCBƒBˆ™\Ý[H™XÛÜ™Ý˜Z[š[™×ØÛÛšX][ÛŠBˆ]šXÙWÚYY]šXÙWÚYBˆØ[]ØY™\ÜÏ]Ø[]Bˆ]WÝ\OY]WÝ\KBˆ]WÜÚ[ÏX˜\ÙWÜÚ[ËBˆ›ØÚ×Ù]OX›ØÚ×Ù]CBˆ
CBƒBˆÙÙÙ\‹š[™›Êˆ–ÐTÒP×H›ØÚÈÛÛšX][ÛŽˆÙ]šXÙWÚYK\O^ØÛÛšX][Û—Ý\_KÚ[Ï^Ø˜\ÙWÜÚ[ßHŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ˜ÛÛšX][ÛˆŽˆ™\Ý[BˆœÚ[×ÙX\›™YŽˆ˜\ÙWÜÚ[ËBˆ˜ÛÛšX][Û—Ý\HŽˆÛÛšX][Û—Ý\CBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KØ\ÚXËØÛÛšX]KÛÙ™›[™H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØ\ÚX×ØÛÛšX]WÛÙ™›[™J
NƒBˆˆˆƒBˆ™XÛÜ™TÒPÈÛÛšX][Ûˆ›ÜˆÝ\Ü[™ÈÙ™›[™KÔ˜Y[Ó›ÙH˜[œØXÝ[ÛœËƒBƒBˆ\È\ÈÜš]XØ[›ÜˆÝ\š]˜[[ÙHHÚ[ˆ[\›™]\ÈÝÛ‹TÒPÜÈ[™Bˆ[ÕZ[™\œÈ[›ÜYØ]H˜[œØXÝ[ÛœÈšXH˜Y[ËÛY\Ú™]ÛÜšÚ[™ËƒBƒBˆ^[ØYƒBˆH]šXÙWÚYˆTÒPËÒ[ÕZ[™\ˆY[YšY\ˆ
™\]Z\™Y
CBˆHØ[]ˆÝÛ™\ˆØ[]Y™\ÜÈ
™\]Z\™Y
CBˆHÚ\Úˆ˜[œØXÝ[Ûˆ\Ú™Z[™È™[^YYBˆH™[^WÛY]Ùˆœ˜Y[È‹›Y\Ú‹˜›Y]ÛÝ‹›ØØ[ƒBˆHÜØÛÝ[ˆ[X™\ˆÙˆÜÈ\È™[^H™\™\Ù[ÃBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ]šXÙWÚYH
]K™Ù]
™]šXÙWÚYŠHÜˆˆŠKœÝš\

CBˆØ[]H
]K™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

CBˆÚ\ÚH]K™Ù]
Ú\ÚŠCBˆ™[^WÛY]ÙH]K™Ù]
œ™[^WÛY]Ù‹›Y\ÚŠCBˆÜØÛÝ[H[
]K™Ù]
šÜØÛÝ[‹JJCBƒBˆYˆ›Ý]šXÙWÚYÜˆ›ÝØ[]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ™]šXÙWÚY[™Ø[]™\]Z\™YŸJKBƒBˆÈÙ™›[™H™[^H\È˜[XX›HH›Û\ÈÚ[È›ÜˆÝ\š]˜[[ÙHÝ\ÜBˆÚ[ÈHˆ
ÈZ[ŠÜØÛÝ[JHÈˆ˜\ÙH
È\ÈH›Üˆ][KZÜBƒBˆ›ØÚ×Ù]HHÃBˆÚ\ÚŽˆÚ\ÚBˆœ™[^WÛY]ÙŽˆ™[^WÛY]ÙBˆšÜØÛÝ[ŽˆÜØÛÝ[Bˆ›Ù™›[™WÜ™[^HŽˆYKBˆœÝ\š]˜[Û[ÙHŽˆYCBˆCBƒBˆ™\Ý[H™XÛÜ™Ý˜Z[š[™×ØÛÛšX][ÛŠBˆ]šXÙWÚYY]šXÙWÚYBˆØ[]ØY™\ÜÏ]Ø[]Bˆ]WÝ\OH˜\ÚX×ÛÙ™›[™WÝ‹Bˆ]WÜÚ[Ï\Ú[ËBˆ›ØÚ×Ù]OX›ØÚ×Ù]CBˆ
CBƒBˆÙÙÙ\‹š[™›Êˆ–ÐTÒP×HÙ™›[™H™[^NˆÙ]šXÙWÚYKY]Ù^Ü™[^WÛY]ÙKÜÏ^ÚÜØÛÝ[KÚ[Ï^ÜÚ[ßHŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ˜ÛÛšX][ÛˆŽˆ™\Ý[BˆœÚ[×ÙX\›™YŽˆÚ[ËBˆœ™[^WÛY]ÙŽˆ™[^WÛY]ÙBˆœÝ\š]˜[Û[ÙWØÛÛšX][ÛˆŽˆYCBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÚ[ÝØÛÛšX]KÛY\Ú‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÚ[ÝØÛÛšX]WÛY\Ú

NƒBˆˆˆƒBˆ™XÛÜ™[Õ]šXÙHÛÛšX][Ûˆ\ÈY\Ú™]ÛÜšÈ™[^KƒBƒBˆ[ÕZ[™\œÈ[^[™™]ÛÜšÈÛÝ™\˜YÙH[™Ý\ÜÙ™›[™H˜[œØXÝ[ÛœËƒBƒBˆ^[ØYƒBˆH]šXÙWÚYˆ[Õ]šXÙHY[YšY\ˆ
™\]Z\™Y
CBˆHØ[]ˆÝÛ™\ˆØ[]Y™\ÜÈ
™\]Z\™Y
CBˆH™[^WÝ\NˆÚYšWÛY\Ú‹›Ü˜H‹˜›Y]ÛÝ‹œ˜Y[ÈƒBˆHXÚÙ]×Ü™[^YYˆ[X™\ˆÙˆXÚÙ]ËÛY\ÜØYÙ\È™[^YYBˆH\[YWÚÝ\œÎˆ]šXÙH\[YH[ˆÝ\œÃBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ]šXÙWÚYH
]K™Ù]
™]šXÙWÚYŠHÜˆˆŠKœÝš\

CBˆØ[]H
]K™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

CBˆ™[^WÝ\HH]K™Ù]
œ™[^WÝ\H‹ÚYšWÛY\ÚŠCBˆXÚÙ]×Ü™[^YYH[
]K™Ù]
œXÚÙ]×Ü™[^YY‹JJCBˆ\[YWÚÝ\œÈH›Ø]
]K™Ù]
\[YWÚÝ\œÈ‹
JCBƒBˆYˆ›Ý]šXÙWÚYÜˆ›ÝØ[]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ™]šXÙWÚY[™Ø[]™\]Z\™YŸJKBƒBˆÈØ[Ý[]HÚ[Îˆ˜\ÙH
ÈXÚÙ]È›Û\È
È\[YH›Û\ÃBˆÚ[ÈHCBˆÚ[È
ÏHZ[ŠXÚÙ]×Ü™[^YYËÈLJHÈ\È
ÍH›ÜˆXÚÙ]›Û[YCBˆÚ[È
ÏHZ[Š[
\[YWÚÝ\œÈËÈ
KÊHÈ\È
ÌÈ›Üˆ\[YH
\ˆ^JCBƒBˆ›ØÚ×Ù]HHÃBˆœ™[^WÝ\HŽˆ™[^WÝ\KBˆœXÚÙ]×Ü™[^YYŽˆXÚÙ]×Ü™[^YYBˆ\[YWÚÝ\œÈŽˆ\[YWÚÝ\œÃBˆCBƒBˆ™\Ý[H™XÛÜ™Ý˜Z[š[™×ØÛÛšX][ÛŠBˆ]šXÙWÚYY]šXÙWÚYBˆØ[]ØY™\ÜÏ]Ø[]Bˆ]WÝ\OHš[ÝÛY\ÚÜ™[^H‹Bˆ]WÜÚ[Ï\Ú[ËBˆ›ØÚ×Ù]OX›ØÚ×Ù]CBˆ
CBƒBˆÙÙÙ\‹š[™›Êˆ–Ò[ÕHY\Ú™[^NˆÙ]šXÙWÚYK\O^Ü™[^WÝ\_KXÚÙ]Ï^ÜXÚÙ]×Ü™[^YYKÚ[Ï^ÜÚ[ßHŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ˜ÛÛšX][ÛˆŽˆ™\Ý[BˆœÚ[×ÙX\›™YŽˆÚ[ËBˆœ™[^WÝ\HŽˆ™[^WÝ\CBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÛZ[™\‹ÜÝ]È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÛZ[™\—ÜÝ]Ê
NƒBˆˆˆƒBˆÙ]Z[™\‹Ù]šXÙHÝ]\ÝXÜÈ›Üˆ‘H™]Ø\™ËƒBƒBˆ]Y\žH\˜[\ÎƒBˆHØ[]ˆš[\ˆžHØ[]Y™\ÜÈ
Ü[Û˜[
CBˆH]šXÙWÚYˆš[\ˆžHÜXÚYšXÈ]šXÙH
Ü[Û˜[
CBˆˆˆƒBˆØ[]H™\]Y\Ý˜\™ÜË™Ù]
Ø[]‹ˆŠKœÝš\

HÜˆ›Û™CBˆ]šXÙWÚYH™\]Y\Ý˜\™ÜË™Ù]
™]šXÙWÚY‹ˆŠKœÝš\

HÜˆ›Û™CBƒBˆ™WÜÝ]HHÙ]Ý™WÜÝ]J
CBˆ]šXÙWØÛÛšX][ÛœÈH™WÜÝ]K™Ù]
™]šXÙWØÛÛšX][ÛœÈ‹ßJCBƒBˆÈš[\ˆ]šXÙ\ÃBˆ]šXÙ\ÈH×CBˆ›Üˆ]—ÚY]H[ˆ]šXÙWØÛÛšX][ÛœËš][\Ê
NƒBˆYˆØ[][™]K™Ù]
Ø[]ŠHOHØ[]ƒBˆÛÛ[YCBˆYˆ]šXÙWÚY[™]—ÚYOH]šXÙWÚYƒBˆÛÛ[YCBƒBˆ]šXÙ\Ë˜\[™
ÃBˆ™]šXÙWÚYŽˆ]—ÚYBˆØ[]Žˆ]K™Ù]
Ø[]ŠKBˆÝ[ØÛÛšX][ÛœÈŽˆ]K™Ù]
Ý[ØÛÛšX][ÛœÈ‹
KBˆ™]WÝ\\ÈŽˆ]K™Ù]
™]WÝ\\È‹ßJKBˆ™š\œÝØÛÛšX][ÛˆŽˆ]K™Ù]
™š\œÝØÛÛšX][ÛˆŠKBˆ›\ÝØÛÛšX][ÛˆŽˆ]K™Ù]
›\ÝØÛÛšX][ÛˆŠCBˆJCBƒBˆÈÛÜžHÛÛšX][ÛœÃBˆ]šXÙ\ËœÛÜ
Ù^O[[X™HˆÈÝ[ØÛÛšX][ÛœÈ—K™]™\œÙOUYJCBƒBˆÈØ[Ý[]HÝ[ÈžH\CBˆÝ[×ØžWÝ\HHßCBˆ›Üˆ]ˆ[ˆ]šXÙ\ÎƒBˆ›Üˆ\KÛÝ[[ˆ]‹™Ù]
™]WÝ\\È‹ßJKš][\Ê
NƒBˆYˆ\H›Ý[ˆÝ[×ØžWÝ\NƒBˆÝ[×ØžWÝ\VÙ\WHHBˆÝ[×ØžWÝ\VÙ\WH
ÏHÛÝ[BƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ™]šXÙ\ÈŽˆ]šXÙ\ÖÎŒLKÈ[Z]ÈÜLBˆÝ[Ù]šXÙ\ÈŽˆ[Š]šXÙ\ÊKBˆÝ[×ØžWÝ\HŽˆÝ[×ØžWÝ\KBˆ˜ZWÜÛÛØ˜[[˜ÙHŽˆÙ]ØZWÜÛÛÜÝ]J
K™Ù]
˜ZWÜÛÛØ˜[[˜ÙH‹
CBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËØ]]×Ü™]Ø\™‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ]\ÚX×Ø]]×Ü™]Ø\™

NƒBˆˆˆƒBˆ]Ø\™]]ÛX]XÈ]\ÚXÈ\Ý[š[™È™]Ø\™Ú]ÌLÌLÜ]ƒBƒBˆØ[YÚ[ˆH\Ý[™\ˆÛÛ\]\ÈH˜XÚÈÜˆ™XXÚ\ÈH™]Ø\™™\ÚÛƒBƒBˆSTÔ•S•ˆ‘H
˜Z[‹]ËQX\›ŠH™]Ø\™ÈÚ]ÔÈ›Û\È\™HÓ“H]˜Z[X›H›ÜŽƒBˆH[™›ÚY]]È]šXÙ\ÃBˆH\HØ\”^H]šXÙ\ÃBˆH™X[][YHš\È
[KQÔÈÜÛÙš[™È˜[Y][ÛŠCBƒBˆ^[ØYƒBˆH˜XÚ×ÚYˆ˜XÚÈ™Z[™È^YY
™\]Z\™Y
CBˆH\Ý[™\—ØY™\ÜÎˆ\Ý[™\‰ÜÈØ[]
™\]Z\™Y
CBˆH\˜][Û—ÜÙXÛÛ™ÎˆÝÈÛ™È^H\Ý[™Y
™\]Z\™YZ[ˆÌÊCBˆHÜ×Û]Ü×Û™ÎˆÔÈÛÛÜ™[˜]\È
™\]Z\™\ÈØ\ˆ]›Ü›H›Üˆ‘JCBˆHÜ×ÜÜYYˆÝ\œ™[ÜYY[ˆÛKÚ
[È˜[Y]H™X[š\
CBˆH]šXÙWÚYˆ]šXÙHY[YšY\ˆ
™\]Z\™Y›Üˆ‘JCBˆH]›Ü›Nˆ˜[™›ÚYØ]]ÈˆÜˆ˜Ø\œ^Hˆ
™\]Z\™Y›Üˆ‘JCBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ˜XÚ×ÚYH
]K™Ù]
˜XÚ×ÚYŠHÜˆˆŠKœÝš\

CBˆ\Ý[™\—ØY™\ÜÈH
]K™Ù]
›\Ý[™\—ØY™\ÜÈŠHÜˆˆŠKœÝš\

CBˆ\˜][Û—ÜÙXÛÛ™ÈH[
]K™Ù]
™\˜][Û—ÜÙXÛÛ™È‹
JCBˆÜ×Û]H]K™Ù]
™Ü×Û]ŠCBˆÜ×Û™ÈH]K™Ù]
™Ü×Û™ÈŠCBˆÜ×ÜÜYYH]K™Ù]
™Ü×ÜÜYYŠHÈÜYY[ˆÛKÚBˆ]šXÙWÚYH]K™Ù]
™]šXÙWÚYŠCBˆ]›Ü›HH]K™Ù]
œ]›Ü›HŠHÈ˜[™›ÚYØ]]ÈˆÜˆ˜Ø\œ^HƒBƒBˆYˆ›Ý˜XÚ×ÚYÜˆ›Ý\Ý[™\—ØY™\ÜÎƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜XÚ×ÚY[™\Ý[™\—ØY™\ÜÈ™\]Z\™YŸJKBƒBˆÈZ[š[][HÌÙXÛÛ™È\Ý[š[™È›Üˆ™]Ø\™BˆYˆ\˜][Û—ÜÙXÛÛ™ÈÌƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ“Z[š[][HÌÙXÛÛ™È\Ý[š[™È™\]Z\™Y›Üˆ™]Ø\™‹Bˆ™\˜][Û—ÜÙXÛÛ™ÈŽˆ\˜][Û—ÜÙXÛÛ™ÃBˆJKBƒBˆÈÙ]˜XÚÈ[™›ÃBˆ™YÚ\ÝžHHØYÛ]\ÚX×Ü™YÚ\ÝžJ
CBˆ˜XÚÈH™^

›Üˆ[ˆ™YÚ\ÝžVÈ˜XÚÜÈ—HYˆÈšY—HOH˜XÚ×ÚY
K›Û™JCBˆYˆ›Ý˜XÚÎƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ•˜XÚÈ›Ý›Ý[™ŸJKBƒBˆ\\ÝØY™\ÜÈH˜XÚÖÈ˜\\ÝØY™\ÜÈ—CBƒBˆÈØ[Ý[]H™]Ø\™˜\ÙYÛˆ\Ý[š[™È[YCBˆÈ˜\ÙH˜]NˆŒHˆ\ˆÌÙXÛÛ™È
Ø\Y]˜XÚÈ\˜][ÛˆÜˆHZ[œÊCBˆTÑWÔ‘UÐT‘ÔT—ÌÌÈHŒCBˆPVÔ‘UÐT‘ÑTUSÓˆHÌÈHZ[]\ÃBˆY™™XÝ]™WÙ\˜][ÛˆHZ[Š\˜][Û—ÜÙXÛÛ™ËPVÔ‘UÐT‘ÑTUSÓŠCBˆ˜\ÙWÜ™]Ø\™H›Ý[™

Y™™XÝ]™WÙ\˜][ÛˆÈÌ
H
ˆTÑWÔ‘UÐT‘ÔT—ÌÌËŠCBƒBˆÈ‘HÔÈ›Û\Îˆ
ÍL	HÓ“H›Üˆ™\šYšYY[™›ÚY]]ÈÈØ\”^H™X[][YHš\ÃBˆÜ×Ù]HH›Û™CBˆ™WÙ[YÚX›HH˜[ÙCBˆ™WÝ˜[Y][Û—Ü™\Ý[H›Û™CBƒBˆYˆÜ×Û]\È›Ý›Û™H[™Ü×Û™È\È›Ý›Û™NƒBˆÈZ[]šXÙH[™›È›Üˆ˜[Y][ÛƒBˆ]šXÙWÚ[™›ÈHÃBˆ™]šXÙWÚYŽˆ]šXÙWÚYBˆœ]›Ü›HŽˆ]›Ü›KBˆØ[]ØY™\ÜÈŽˆ\Ý[™\—ØY™\ÜËBˆ™]šXÙWÝ\HŽˆ]›Ü›CBˆCBƒBˆÈZ[ÔÈ]CBˆÜ×Ù]WÜ˜]ÈHÃBˆ›]ŽˆÜ×Û]Bˆ›™ÈŽˆÜ×Û™ËBˆœÜYYŽˆÜ×ÜÜYYBˆCBƒBˆÈ˜[Y]H‘H[YÚXš[]H
Ø\ˆ]›Ü›H
È[K\ÜÛÙš[™ÊCBˆ™WÙ[YÚX›K™WÜ™X\ÛÛ‹™WÙ]Z[ÈH˜[Y]WÝ™WÙ[YÚXš[]J]šXÙWÚ[™›ËÜ×Ù]WÜ˜]ÊCBƒBˆ™WÝ˜[Y][Û—Ü™\Ý[HÃBˆ™[YÚX›HŽˆ™WÙ[YÚX›KBˆœ™X\ÛÛˆŽˆ™WÜ™X\ÛÛ‹Bˆ™]Z[ÈŽˆ™WÙ]Z[ÃBˆCBƒBˆYˆ™WÙ[YÚX›NƒBˆÈ™\šYšYY™X[š\šXH[™›ÚY]]ÈÈØ\”^HH\HÔÈ›Û\ÃBˆ˜\ÙWÜ™]Ø\™H›Ý[™
˜\ÙWÜ™]Ø\™
ˆKKŠCBˆÜ×Ù]HHÈ›]ŽˆÜ×Û]›™ÈŽˆÜ×Û™ËœÜYYŽˆÜ×ÜÜYY™\šYšYYŽˆY_CBˆÙÙÙ\‹š[™›Êˆ–Õ‘WH™\šYšYYš\ˆÛ\Ý[™\—ØY™\ÜßHÛˆÜ]›Ü›_K™]Ø\™^Ø˜\ÙWÜ™]Ø\™HŠCBˆ[ÙNƒBˆÈÔÈ›ÝšYY]›Ý[YÚX›H›Üˆ‘H
›ÝØ\ˆ]›Ü›HÜˆÜÜÚX›HÜÛÙš[™ÊCBˆÈÝ[™XÛÜ™ÔÈ]›È›Û\ÃBˆÜ×Ù]HHÈ›]ŽˆÜ×Û]›™ÈŽˆÜ×Û™ËœÜYYŽˆÜ×ÜÜYY™\šYšYYŽˆ˜[Ù_CBˆÙÙÙ\‹Ø\›š[™Êˆ–Õ‘WH[™[YÚX›NˆÛ\Ý[™\—ØY™\ÜßK™X\ÛÛ^Ý™WÜ™X\ÛÛŸK]Z[Ï^Ý™WÙ]Z[ßHŠCBƒBˆÈZ[™]Ø\™œ›ÛHÞ\Ý[H
\ÈÜ™X]\È™]Èˆ›Üˆ]\ÚXÈXÛÜÞ\Ý[JCBˆÈ\È\È[™›][Û˜\žH]ÛÛ›ÛYH]\ÚXÈ™]Ø\™ÈÛÛYHœ›ÛHCBˆÈ]\ÚXÈXÛÜÞ\Ý[H[ØØ][Ûˆ[ˆÚÙ[›ÛZXÜÃBˆ™\Ý[H\ÝšX]WÛ]\ÚX×Ü™]Ø\™
BˆÝ[Ø[[Ý[X˜\ÙWÜ™]Ø\™Bˆ\\ÝØY™\ÜÏX\\ÝØY™\ÜËBˆ\Ý[™\—ØY™\ÜÏ[\Ý[™\—ØY™\ÜËBˆ˜XÚ×ÚY]˜XÚ×ÚYBˆ˜XÚ×Ý]O]˜XÚË™Ù]
]HŠKBˆÜ×Ù]OYÜ×Ù]KBˆ\˜][Û—ÜÙXÛÛ™ÏY\˜][Û—ÜÙXÛÛ™ËBˆ]šXÙWÚYY]šXÙWÚYBˆ
CBƒBˆYˆ™\Ý[™Ù]
›ÚÈŠNƒBˆÈ˜XÚÈH]\ÚXÈ^H[ˆ]X˜\ÙCBˆÝ˜XÚ×Û]\ÚX×Ü^JBˆ˜XÚ×ÚY]˜XÚ×ÚYBˆØ[]ØY™\ÜÏ[\Ý[™\—ØY™\ÜËBˆ\\ÝØY™\ÜÏX\\ÝØY™\ÜËBˆ\˜][Û—ÜÙXÛÛ™ÏY\˜][Û—ÜÙXÛÛ™ËBˆÜ×Û]YÜ×Û]BˆÜ×Û™ÏYÜ×Û™ËBˆ\Ø[[Ý[X˜\ÙWÜ™]Ø\™Bˆ
CBƒBˆÈ\]H^HÛÝ[[ˆ™YÚ\ÝžCBˆYˆ˜XÚ×ÚY›Ý[ˆ™YÚ\ÝžVÈœ^\È—NƒBˆ™YÚ\ÝžVÈœ^\È—VÝ˜XÚ×ÚYHH×CBˆ™YÚ\ÝžVÈœ^\È—VÝ˜XÚ×ÚYK˜\[™
ÃBˆ›\Ý[™\ˆŽˆ\Ý[™\—ØY™\ÜËBˆ[Y\Ý[\Žˆ[YK[YJ
KBˆ™]][YHŽˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆ™\˜][ÛˆŽˆ\˜][Û—ÜÙXÛÛ™ËBˆœ™]Ø\™Žˆ˜\ÙWÜ™]Ø\™Bˆ™Ü×Ü™XÛÜ™YŽˆ›ÛÛ
Ü×Ù]JCBˆJCBˆØ]™WÛ]\ÚX×Ü™YÚ\ÝžJ™YÚ\ÝžJCBƒBˆ™\ÜÛœÙHHÃBˆ›ÚÈŽˆYKBˆÚYŽˆ™\Ý[™Ù]
ÚYŠKBˆœ™]Ø\™Žˆ˜\ÙWÜ™]Ø\™BˆœÜ]ÈŽˆ™\Ý[™Ù]
œÜ]ÈŠKBˆ™Ü×Ø›Û\×Ø\YYŽˆ™WÙ[YÚX›KBˆ™WØÛÛšX][ÛˆŽˆ™\Ý[™Ù]
™WÜ™XÛÜ™Y‹˜[ÙJH[™™WÙ[YÚX›KBˆ™WÝ˜[Y][ÛˆŽˆ™WÝ˜[Y][Û—Ü™\Ý[BˆCBƒBˆÈY[[Y\ÜØYÙHYˆÔÈ›ÝšYY]‘H›Ý[YÚX›CBˆYˆÜ×Ù]H[™›Ý™WÙ[YÚX›NƒBˆ™\ÜÛœÙVÈ™WÛ›ÝH—HH‘ÔÈ™XÛÜ™Y]‘H›Û\È›Ý\YYˆ‘H™\]Z\™\È[™›ÚY]]ÈÜˆ\HØ\”^HÚ]™X[][YHš\™\šYšXØ][Û‹ˆƒBƒBˆ™]\›ˆœÛÛšYžJ™\ÜÛœÙJKŒBˆ[ÙNƒBˆ™]\›ˆœÛÛšYžJ™\Ý[
KBƒBƒB\œ›Ý]J‹Ø\KÛ]\ÚXËÜ^\ËÚ\ÝÜžH‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÛ]\ÚX×Ü^\×Ú\ÝÜžJ
NƒBˆˆˆƒBˆÙ]]\ÚXÈ^H\ÝÜžHÚ]ÔÈ[[Y]žH]KƒBƒBˆ]Y\žH\˜[\ÎƒBˆHØ[]ˆš[\ˆžH\Ý[™\ˆØ[]
Ü[Û˜[
CBˆH\\Ýˆš[\ˆžH\\ÝY™\ÜÈ
Ü[Û˜[
CBˆH˜XÚ×ÚYˆš[\ˆžH˜XÚÈ
Ü[Û˜[
CBˆH[Z]ˆX^™\Ý[È
Y˜][L
CBˆˆˆƒBˆØ[]H™\]Y\Ý˜\™ÜË™Ù]
Ø[]‹ˆŠKœÝš\

HÜˆ›Û™CBˆ\\ÝH™\]Y\Ý˜\™ÜË™Ù]
˜\\Ý‹ˆŠKœÝš\

HÜˆ›Û™CBˆ˜XÚ×ÚYH™\]Y\Ý˜\™ÜË™Ù]
˜XÚ×ÚY‹ˆŠKœÝš\

HÜˆ›Û™CBˆ[Z]HZ[Š[
™\]Y\Ý˜\™ÜË™Ù]
›[Z]‹L
JKŒ
CBƒBˆ^\ÈHÙÙ]Û]\ÚX×Ü^\ÊBˆØ[]ØY™\ÜÏ]Ø[]Bˆ˜XÚ×ÚY]˜XÚ×ÚYBˆ\\ÝØY™\ÜÏX\\ÝBˆ[Z][[Z]Bˆ
CBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœ^\ÈŽˆ^\ËBˆ˜ÛÝ[Žˆ[Š^\ÊKBˆ™š[\œÈŽˆÃBˆØ[]ŽˆØ[]Bˆ˜\\ÝŽˆ\\ÝBˆ˜XÚ×ÚYŽˆ˜XÚ×ÚYBˆCBˆJKŒBƒBƒBˆÈ8¥ 8¥ 8¥ ÚÙ[ˆ^Ü™\‹‘•	ˆÛÝ™\›˜[˜ÙHYÙ\È8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BƒB\œ›Ý]J‹Ù^Ü™\ˆŠCB™Yˆ^Ü™\—ÜYÙJ
NƒBˆˆˆ”™[™\ˆHÚÙ[ˆ^Ü™\ˆYÙHˆˆƒBˆ™]\›ˆ™[™\—Ý[\]J™^Ü™\‹š[ŠCBƒBƒB\œ›Ý]J‹Û™ŠCB™Yˆ™ÜYÙJ
NƒBˆˆˆ”™[™\ˆH‘•X\šÙ]XÙHYÙHˆˆƒBˆ™]\›ˆ™[™\—Ý[\]J›™š[ŠCBƒBƒB\œ›Ý]J‹ÙÛÝ™\›˜[˜ÙHŠCB™YˆÛÝ™\›˜[˜ÙWÜYÙJ
NƒBˆˆˆ”™[™\ˆHÛÝ™\›˜[˜ÙKÑSÈYÙHˆˆƒBˆ™]\›ˆ™[™\—Ý[\]J™ÛÝ™\›˜[˜ÙKš[ŠCBƒBƒBˆÈ8¥ 8¥ 8¥ ‘•TH8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BƒB“‘•Ô‘QÒTÕ–WÑ’SHHÜËœ]š›Ú[ŠUWÑT‹›™Ü™YÚ\ÝžKšœÛÛˆŠCBƒB™YˆØYÛ™Ü™YÚ\ÝžJ
NƒBˆ™]\›ˆØYÚœÛÛŠ‘•Ô‘QÒTÕ–WÑ’SKÈ›™ÈŽˆ×K˜ÛÛXÝ[ÛœÈŽˆß_JCBƒB™YˆØ]™WÛ™Ü™YÚ\ÝžJ™YÚ\ÝžJNƒBˆØ]™WÚœÛÛŠ‘•Ô‘QÒTÕ–WÑ’SK™YÚ\ÝžJCBƒBƒB\œ›Ý]J‹Ø\KÝŒKÛ™È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝŒWÛ™Ê
NƒBˆˆˆ‘Ù][‘•ÈˆˆƒBˆYˆ‘PQÓÓ“H[™›ÝPTÕT—ÒS•T“SÕT“œÝ\ÝÚ]
š‹ËÛØØ[ÜÝŠNƒBˆžNƒBˆ™\ÜÛœÙHH™\]Y\ÝË™Ù]
ˆžÓPTÕT—ÒS•T“SÕT“KØ\KÝŒKÛ™È‹[Y[Ý]LŠCBˆYˆ™\ÜÛœÙK›ÚÎƒBˆ]HH™\ÜÛœÙKšœÛÛŠ
CBˆ™ÈH]K™Ù]
›™È‹×JCBˆ›Üˆ™[ˆ™ÎƒBˆ™Èš[XYÙWÝ\›—HH›Ü›X[^™WÛYYXWÝ\›
™™Ù]
š[XYÙWÝ\›ŠHÜˆ™™Ù]
š[XYÙHŠJCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹›™ÈŽˆ™ßJKŒBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆÙÙÙ\‹Ø\›š[™Ê–Ó‘•H˜Z[YÈ™]Úœ›ÛHX\Ý\Žˆ	\È‹^ÊCBƒBˆ™YÚ\ÝžHHØYÛ™Ü™YÚ\ÝžJ
CBˆ™ÈH™YÚ\ÝžK™Ù]
›™È‹×JCBˆ›Üˆ™[ˆ™ÎƒBˆ™Èš[XYÙWÝ\›—HH›Ü›X[^™WÛYYXWÝ\›
™™Ù]
š[XYÙWÝ\›ŠHÜˆ™™Ù]
š[XYÙHŠJCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹›™ÈŽˆ™ßJKŒBƒBƒB“‘•ÓRS•Ñ‘QHH›Ø]
ÜÝš\Ù[—Ü][Ý\ÊÜË™Ù][Š“‘•ÓRS•Ñ‘QH‹ŒKŒŠJJHÈHˆZ[™YCBƒBƒB\œ›Ý]J‹Ø\KÝŒKÛ™ËÛZ[‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÛ™×ÛZ[

NƒBˆˆˆ“Z[H™]È‘•Ú]™]ÛÜšÈ™YK]]˜[Y][Û‹[™ÚZ[ˆ™XÛÜ™[™ËˆˆˆƒBˆ˜[YHH™\]Y\Ý™›Ü›K™Ù]
›˜[YH‹ˆŠKœÝš\

CBˆ\ØÜš\[ÛˆH™\]Y\Ý™›Ü›K™Ù]
™\ØÜš\[Ûˆ‹ˆŠKœÝš\

CBˆØ]YÛÜžHH™\]Y\Ý™›Ü›K™Ù]
˜Ø]YÛÜžH‹˜\ŠCBˆšXÙHH›Ø]
™\]Y\Ý™›Ü›K™Ù]
œšXÙH‹
JCBˆ›ÞX[Y\ÈH[
™\]Y\Ý™›Ü›K™Ù]
œ›ÞX[Y\È‹L
JCBˆÜ™X]ÜˆH™\]Y\Ý™›Ü›K™Ù]
˜Ü™X]Üˆ‹ˆŠKœÝš\

CBˆ]]ÜÙXÜ™]H™\]Y\Ý™›Ü›K™Ù]
˜]]ÜÙXÜ™]‹ˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH™\]Y\Ý™›Ü›K™Ù]
œ\ÜÜ˜\ÙH‹ˆŠKœÝš\

CBƒBˆYˆ›Ý˜[YHÜˆ›ÝÜ™X]ÜŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“˜[YH[™Ü™X]Üˆ™\]Z\™YŸJKBƒBˆÈKKH]]˜[Y][ÛˆKKCBˆÚËË\œ›Ü—ÚÙ^HH˜[Y]WÙY™™XÝ]™WØ]]
Ü™X]Ü‹]]ÜÙXÜ™]\ÜÜ˜\ÙJCBˆYˆ›ÝÚÎƒBˆ\œ›Ü—Û\ÙÜÈHÃBˆ››×ÙY™™XÝ]™WÜYÙHŽˆ“›ÈY™™XÝ]™HYÙHXØÙ\ÜÈ‹Bˆ›Z\ÜÚ[™×Ø]]ÜÙXÜ™]Žˆ]]ÙXÜ™]™\]Z\™Y‹Bˆ›Z\ÜÚ[™×ÜYÙHŽˆ•Ø[]\È›ÝYÙY‹BˆœÙ[™Û›ÝÙ[˜X›YŽˆ”Ù[™›Ý[˜X›Y›Üˆ\ÈØ[]‹Bˆœ\ÜÜ˜\ÙWÜ™\]Z\™YŽˆ”\ÜÜ˜\ÙH™\]Z\™Y‹Bˆš[˜[YØ]]Žˆ’[˜[Y]]‹BˆCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ\œ›Ü—Û\ÙÜË™Ù]
\œ›Ü—ÚÙ^K]]˜Z[YŠ_JKÃBƒBˆÈKKHÚXÚÈˆ˜[[˜ÙH›ÜˆZ[™YHKKCBˆZ[Ù™YHH‘•ÓRS•Ñ‘QCBˆYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆ\Ù\—Ø˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
Ü™X]Ü‹Œ
JCBˆYˆ\Ù\—Ø˜[[˜ÙHZ[Ù™YNƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆ™\œ›Üˆ‹Bˆ›Y\ÜØYÙHŽˆˆ’[œÝY™šXÚY[‹ˆZ[™YNˆÛZ[Ù™Y_H‹˜[[˜ÙNˆÝ\Ù\—Ø˜[[˜ÙN‹™ŸHˆƒBˆJKƒBƒBˆÈ[™H[XYÙH\ØYBˆ[XYÙWÝ\›H›Û™CBˆœ›ÛH™ÛZ[ØÛÜ™H[\ÜÙ[™\˜]WÛ™ÚY\ÈÙÙ[—Û™ÚYBˆ™ÚYHÙÙ[—Û™ÚY

CBˆYˆš[XYÙHˆ[ˆ™\]Y\Ý™š[\ÎƒBˆš[HH™\]Y\Ý™š[\ÖÈš[XYÙH—CBˆYˆš[H[™š[K™š[[˜[YNƒBˆ^Hš[K™š[[˜[YKœœÜ]
‹ˆ‹JVËLWK›ÝÙ\Š
CBˆYˆ^[ˆ
œ™È‹šœÈ‹šœYÈ‹™ÚYˆ‹ÙXœŠNƒBˆš[[˜[YHHˆžÛ™ÚYKžÙ^HƒBˆ\ØYÙ\ˆH‘•ÒSPQÑT×ÑTƒBˆÜË›XZÙY\œÊ\ØYÙ\‹^\ÝÛÚÏUYJCBˆš[KœØ]™JÜËœ]š›Ú[Š\ØYÙ\‹š[[˜[YJJCBˆ[XYÙWÝ\›Hˆ‹ÛYYXKÛ™Ú[XYÙ\ËÞÙš[[˜[Y_HƒBƒBˆÈKKHYXÝZ[™YHœ›ÛHÜ™X]ÜˆKKCBˆYÙ\–ØÜ™X]Ü—HH›Ý[™
\Ù\—Ø˜[[˜ÙHHZ[Ù™YKŠCBˆÈ™YH\È\›™Y
Ù[È™]ÛÜšÊCBˆ™]ÛÜš×ÝØ[]HÜË™Ù][Š“‘UÓÔ’×Ñ‘QWÕÐSU‹•—Ó‘UÓÔ’×Ñ‘QT×ÌHŠCBˆ™]ÛÜš×Ø˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
™]ÛÜš×ÝØ[]Œ
JCBˆYÙ\–Û™]ÛÜš×ÝØ[]HH›Ý[™
™]ÛÜš×Ø˜[[˜ÙH
ÈZ[Ù™YKŠCBˆØ]™WÚœÛÛŠQÑT—Ñ’SKYÙ\ŠCBƒBˆÈÜ™X]H‘•šXHØ[›ÛšXØ[Z[Bˆœ›ÛH™ÛZ[ØÛÜ™H[\ÜØ[›ÛšXØ[ÛZ[Û™\ÈØØ[›ÛšXØ[ÛZ[BˆÛZ[Ü™\Ý[HØØ[›ÛšXØ[ÛZ[
Bˆ˜[YO[˜[YK\ØÜš\[ÛY\ØÜš\[Û‹Ø]YÛÜžOXØ]YÛÜžKBˆšXÙO\šXÙK›ÞX[Y\Ï\›ÞX[Y\ËÜ™X]ÜXÜ™X]Ü‹Bˆ[XYÙWÝ\›Z[XYÙWÝ\››Ü—ÜØ[OUYKZ[Ù™YO[Z[Ù™YKBˆ™ÚY[™ÚYBˆØYÛ™Ü™YÚ\ÝžWÙ›[ØYÛ™Ü™YÚ\ÝžKBˆØ]™WÛ™Ü™YÚ\ÝžWÙ›\Ø]™WÛ™Ü™YÚ\ÝžKBˆØYØÚZ[—Ù›[[X™NˆØYÚœÛÛŠÒRS—Ñ’SK×JKBˆØ]™WØÚZ[—Ù›[[X™HÎˆØ]™WÚœÛÛŠÒRS—Ñ’SKÊKBˆ\]WÛ\ÝØ›ØÚ×Ù›]\]WÛ\ÝØ›ØÚËBˆ™]ÛÜš×ÝØ[][™]ÛÜš×ÝØ[]Bˆ
CBˆ™HÛZ[Ü™\Ý[ÉÛ™	×CBƒBˆÙÙÙ\‹š[™›Êˆ“‘•Z[ˆØÜ™X]ÜŸH8¡¤ˆÛ™ÚYH	ÞÛ˜[Y_IÈ™YNˆÛZ[Ù™Y_HˆŠCBƒBˆ™Èš[XYÙWÝ\›—HH›Ü›X[^™WÛYYXWÝ\›
™™Ù]
š[XYÙWÝ\›ŠHÜˆ™™Ù]
š[XYÙHŠJCBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ›™Žˆ™Bˆ›Z[Ù™YHŽˆZ[Ù™YKBˆ›™]×Ø˜[[˜ÙHŽˆYÙ\‹™Ù]
Ü™X]Ü‹Œ
KBˆJKŒCBƒBƒB\œ›Ý]J‹Ø\KÛ™ËØ^H‹Y]ÙÏVÈ”ÔÕ—JCB\œ›Ý]J‹Ø\KÝŒKÛ™ËØ^H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÛ™×Ø^J
NƒBˆˆˆ^H[ˆ‘•Ú]ˆ^[Y[ÚZ[ˆ™XÛÜ™[™Ë[™›ÞX[Y\ËˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ™ÚYH]K™Ù]
›™ÚY‹ˆŠKœÝš\

CBˆ^Y\ˆH
]K™Ù]
˜^Y\—ÝˆŠHÜˆ]K™Ù]
˜^Y\ˆŠHÜˆˆŠKœÝš\

CBˆÜ™Y[X[ÛÛÚÝ\ØY™\ÜÈH
]K™Ù]
˜Ü™Y[X[ÛÛÚÝ\ØY™\ÜÈŠHÜˆ^Y\ŠKœÝš\

CBˆ]]ÜÙXÜ™]H]K™Ù]
˜]]ÜÙXÜ™]‹ˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH]K™Ù]
œ\ÜÜ˜\ÙH‹ˆŠKœÝš\

CBˆÚYÛ™YÝH]K™Ù]
œÚYÛ™YÝŠHYˆ\Ú[œÝ[˜ÙJ]K™Ù]
œÚYÛ™YÝŠKXÝ
H[ÙH›Û™CBƒBˆYˆ›Ý™ÚYÜˆ›Ý^Y\ŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“Z\ÜÚ[™È™\]Z\™YšY[ÈŸJKBƒBˆYˆÚYÛ™YÝƒBˆÚYÛ™YÝHXÝ
ÚYÛ™YÝ
CBˆYˆ]K™Ù]
œX›X×ÚÙ^HŠH[™›ÝÚYÛ™YÝ™Ù]
œX›XÒÙ^HŠNƒBˆÚYÛ™YÝÈœX›XÒÙ^H—HH]K™Ù]
œX›X×ÚÙ^HŠCBˆYˆ]K™Ù]
œÚYÛ˜]\™HŠH[™›ÝÚYÛ™YÝ™Ù]
œÚYÛ˜]\™HŠNƒBˆÚYÛ™YÝÈœÚYÛ˜]\™H—HH]K™Ù]
œÚYÛ˜]\™HŠCBˆžNƒBˆ[\ÜØ[]ÝŒWÜ›ÙXÝ[Û—Ùš[˜[\ÈØ[]ÝŒWÜ›ÙBˆ˜[YÜÚYËÚY×Ù\œ›ÜˆHØ[]ÝŒWÜ›Ù™\šYžWÜÚYÛ™YÝ˜[œØXÝ[Û—ØÛÜ™JÚYÛ™YÝ
CBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆ˜[YÜÚYËÚY×Ù\œ›ÜˆH˜[ÙKÝŠ^ÊCBˆYˆ›Ý˜[YÜÚYÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[YÚYÛ˜]\™H‹™\œ›ÜˆŽˆÚY×Ù\œ›ÜŸJKBƒBˆÈKKH]]˜[Y][ÛˆKKCBˆÚËË\œ›Ü—ÚÙ^HH˜[Y]WÙY™™XÝ]™WØ]]
Ü™Y[X[ÛÛÚÝ\ØY™\ÜË]]ÜÙXÜ™]\ÜÜ˜\ÙJCBˆYˆ›ÝÚÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[Y]]‹™\œ›ÜˆŽˆ\œ›Ü—ÚÙ^_JKÃBƒBˆ™YÚ\ÝžHHØYÛ™Ü™YÚ\ÝžJ
CBˆ™H™^

ˆ›Üˆˆ[ˆ™YÚ\ÝžVÈ›™È—HYˆ–ÈšY—HOH™ÚY
K›Û™JCBƒBˆYˆ›Ý™ƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“‘•›Ý›Ý[™ŸJKBƒBˆYˆ›Ý™™Ù]
™›Ü—ÜØ[HŠNƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“‘•›Ý›ÜˆØ[HŸJKBƒBˆYˆ™È›ÝÛ™\ˆ—HOH^Y\ŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ–[ÝH[™XYHÝÛˆ\È‘•ŸJKBƒBˆšXÙHH›Ø]
™™Ù]
œšXÙH‹
JCBˆYˆšXÙHHƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“‘•\È›ÈšXÙHÙ]ŸJKBƒBˆÈKKHÚXÚÈ^Y\ˆ˜[[˜ÙHKKCBˆYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆ^Y\—Ø˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
^Y\‹Œ
JCBˆYˆ^Y\—Ø˜[[˜ÙHšXÙNƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆ™\œ›Üˆ‹Bˆ›Y\ÜØYÙHŽˆˆ’[œÝY™šXÚY[‹ˆšXÙNˆÜšXÙ_H‹˜[[˜ÙNˆØ^Y\—Ø˜[[˜ÙN‹™ŸHˆƒBˆJKƒBƒBˆÈKKHØ[Ý[]H›ÞX[Y\ÈKKCBˆ›ÞX[WÜÝHZ[ŠLX^
[
™™Ù]
œ›ÞX[Y\È‹L
JJJHÈLŒBˆ›ÞX[WØ[[Ý[H›Ý[™
šXÙH
ˆ›ÞX[WÜÝŠCBˆÙ[\—Ø[[Ý[H›Ý[™
šXÙHH›ÞX[WØ[[Ý[ŠCBˆÛÛÝÛ™\ˆH™È›ÝÛ™\ˆ—CBˆÜ™X]Ü—ØYˆH™™Ù]
˜Ü™X]Üˆ‹ÛÛÝÛ™\ŠCBƒBˆÈKKH˜[œÙ™\ˆˆKKCBˆYÙ\–Ø^Y\—HH›Ý[™
^Y\—Ø˜[[˜ÙHHšXÙKŠCBˆÈÙ[\ˆÙ]ÈšXÙHZ[\È›ÞX[Y\ÃBˆÙ[\—Ø˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
ÛÛÝÛ™\‹Œ
JCBˆYÙ\–ÛÛÛÝÛ™\—HH›Ý[™
Ù[\—Ø˜[[˜ÙH
ÈÙ[\—Ø[[Ý[ŠCBˆÈÜ™X]ÜˆÙ]È›ÞX[Y\È
YˆY™™\™[œ›ÛHÙ[\ŠCBˆYˆÜ™X]Ü—ØYˆOHÛÛÝÛ™\ˆ[™›ÞX[WØ[[Ý[ˆƒBˆÜ™X]Ü—Ø˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
Ü™X]Ü—ØY‹Œ
JCBˆYÙ\–ØÜ™X]Ü—ØY—HH›Ý[™
Ü™X]Ü—Ø˜[[˜ÙH
È›ÞX[WØ[[Ý[ŠCBˆ[Yˆ›ÞX[WØ[[Ý[ˆƒBˆÈÜ™X]Üˆ\ÈÙ[\‹^HÙ]H[[[Ý[BˆYÙ\–ÛÛÛÝÛ™\—HH›Ý[™
›Ø]
YÙ\‹™Ù]
ÛÛÝÛ™\‹Œ
JH
È›ÞX[WØ[[Ý[ŠCBˆØ]™WÚœÛÛŠQÑT—Ñ’SKYÙ\ŠCBƒBˆÈKKH˜[œÙ™\ˆÝÛ™\œÚ\KKCBˆ™È›ÝÛ™\ˆ—HH^Y\ƒBˆ™È™›Ü—ÜØ[H—HH˜[ÙCBˆØ]™WÛ™Ü™YÚ\ÝžJ™YÚ\ÝžJCBƒBˆÈKKH™XÛÜ™ÛˆÚZ[ˆKKCBˆ[Y\Ý[\H[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆHÃBˆ\HŽˆ›™Ø^H‹Bˆ˜Ø]YÛÜžHŽˆ›™Ø^H‹Bˆ™œ›ÛHŽˆ^Y\‹BˆÈŽˆÛÛÝÛ™\‹Bˆ˜[[Ý[ŽˆšXÙKBˆ™™YHŽˆŒBˆœÞ[X›ÛŽˆ•ˆ‹BˆÚÙ[—ÜÞ[X›ÛŽˆ•ˆ‹Bˆ˜\ÜÙ]ÜÞ[X›ÛŽˆ•ˆ‹Bˆ›™ÚYŽˆ™ÚYBˆ›™Û˜[YHŽˆ™™Ù]
›˜[YH‹ˆŠKBˆœ›ÞX[WØ[[Ý[Žˆ›ÞX[WØ[[Ý[Bˆœ›ÞX[WÝÈŽˆÜ™X]Ü—ØY‹Bˆ[Y\Ý[\Žˆ[Y\Ý[\BˆœÝ]\ÈŽˆ˜ÛÛ™š\›YY‹BˆCBˆÚZ[‹˜\[™

CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆ\]WÛ\ÝØ›ØÚÊ\×Ø›ØÚÏQ˜[ÙJCBƒBˆÙÙÙ\‹š[™›Êˆ“‘•^NˆØ^Y\ŸH8¡¤ˆÛÛÛÝÛ™\ŸHÜšXÙ_Hˆ›Üˆ	ÞÛ™™Ù]
	Û˜[YIÊ_IÈ›ÞX[NˆÜ›ÞX[WØ[[Ý[Hˆ8¡¤ˆØÜ™X]Ü—ØYŸHŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ›Y\ÜØYÙHŽˆˆ“‘•\˜Ú\ÙY›ÜˆÜšXÙ_Hˆ‹Bˆ›™Žˆ™BˆœšXÙHŽˆšXÙKBˆœ›ÞX[HŽˆ›ÞX[WØ[[Ý[Bˆ›™]×Ø˜[[˜ÙHŽˆYÙ\‹™Ù]
^Y\‹Œ
KBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÛ™Ø\›ˆ‹Y]ÙÏVÈ”ÔÕ—JCB\œ›Ý]J‹Ø\KÝŒKÛ™Ø\›ˆ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÛ™Ø\›Š
NƒBˆˆˆƒBˆ\›ˆ[ˆ‘•
X\šÈ\È\›™Y[™™[[Ý™Hœ›ÛHX\šÙ]XÙJKƒBƒBˆ™\]Y\Ý›ÙNƒBˆÃBˆ›™ÚYŽˆ“‘•‹‹ˆ‹Bˆ›ÝÛ™\ˆŽˆ•‹‹‹ˆ‹Bˆ˜]]ÜÙXÜ™]Žˆ‹‹‹ˆƒBˆCBƒBˆY™™XÝƒBˆHX\šÈ\›™Y]YCBˆH™[[Ý™Hœ›ÛHX\šÙ]XÙH
›Ü—ÜØ[OY˜[ÙJCBˆHÜš]H]™[Ú[™[™Ø\›ˆÈ\ÝÜžCBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ™ÚYH]K™Ù]
›™ÚY‹ˆŠKœÝš\

CBˆÝÛ™\ˆH]K™Ù]
›ÝÛ™\ˆ‹ˆŠKœÝš\

CBˆ]]ÜÙXÜ™]H]K™Ù]
˜]]ÜÙXÜ™]‹ˆŠKœÝš\

CBƒBˆYˆ›Ý™ÚYÜˆ›ÝÝÛ™\ŽƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“Z\ÜÚ[™È™ÚYÜˆÝÛ™\ˆŸJKBƒBˆÈ˜[Y]HÝÛ™\ˆY™\ÜÃBˆYˆ›Ý˜[Y]WÝ—ØY™\ÜÊÝÛ™\ŠNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ’[˜[YÝÛ™\ˆY™\ÜÈŸJKBƒBˆÈ]][XØ]HÝÛ™\ˆ
˜\ÚXÈÚXÚÈÚ]]]ÜÙXÜ™]
CBˆYˆ›Ý]]ÜÙXÜ™]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜]]ÜÙXÜ™]™\]Z\™YŸJKBƒBˆÈØY‘•™YÚ\ÝžCBˆ™YÚ\ÝžHHØYÛ™Ü™YÚ\ÝžJ
CBˆ™H™^

ˆ›Üˆˆ[ˆ™YÚ\ÝžVÈ›™È—HYˆ–ÈšY—HOH™ÚY
K›Û™JCBƒBˆYˆ›Ý™ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“‘•›Ý›Ý[™ŸJKBƒBˆÈ™\šYžHÝÛ™\œÚ\BˆYˆ™™Ù]
›ÝÛ™\ˆŠHOHÝÛ™\ŽƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ–[ÝHÈ›ÝÝÛˆ\È‘•ŸJKÃBƒBˆÈÚXÚÈYˆ[™XYH\›™YBˆYˆ™™Ù]
˜\›™YŠNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“‘•[™XYH\›™YŸJKBƒBˆÈX\šÈ‘•\È\›™Y[™™[[Ý™Hœ›ÛHX\šÙ]XÙCBˆ™È˜\›™Y—HHYCBˆ™È™›Ü—ÜØ[H—HH˜[ÙCBˆ™È˜\›™YØ]—HH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆ™È˜\›™YØžH—HHÝÛ™\ƒBƒBˆÈØ]™H\]Y™YÚ\ÝžCBˆØ]™WÛ™Ü™YÚ\ÝžJ™YÚ\ÝžJCBƒBˆÈÜš]H\›ˆ]™[È\ÝÜžH
›Üˆ™YY
CBˆžNƒBˆ\›—Ù]™[HÃBˆÚYŽˆˆ“‘••T“žÚ[
[YK[YJ
H
ˆL
_H‹Bˆ\HŽˆ›™Ø\›ˆ‹BˆšÚ[™Žˆ›™Ø\›ˆ‹Bˆ™œ›ÛHŽˆÝÛ™\‹BˆÈŽˆ•T“—ÐQ‘TÔËBˆ›™ÚYŽˆ™ÚYBˆ›™Û˜[YHŽˆ™™Ù]
›˜[YH‹ˆŠKBˆ[Y\Ý[\Žˆ[YK[YJ
KBˆ››ÝHŽˆˆ“‘•\›™YˆÛ™™Ù]
	Û˜[YIË™ÚY
_HƒBˆCBƒBˆÈ[™^H]™[Yˆˆ\È]˜Z[X›CBˆYˆTÑWÔÔSUWÓQÑTŽƒBˆÚ[™^Ø›ØÚ×Ù]™[
Bˆ]™[Ý\OH›™Ø\›ˆ‹Bˆ]™[ÚYX\›—Ù]™[ÈÚY—KBˆZYÚLÈ›Ý›ØÚØÚZ[‹]™\šYšYYBˆ[Y\Ý[\X\›—Ù]™[È[Y\Ý[\—KBˆœ›ÛWØY™\ÜÏ[ÝÛ™\‹Bˆ×ØY™\ÜÏP•T“—ÐQ‘TÔËBˆ[[Ý[LBˆ\ÜÙ]ÜÞ[X›ÛH“‘•‹BˆY]Y]O^È›™ÚYŽˆ™ÚY›™Û˜[YHŽˆ™™Ù]
›˜[YH‹ˆŠ_CBˆ
CBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹Ø\›š[™Êˆ‘˜Z[YÈ[™^‘•\›ˆ]™[ˆÙ_HŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ›Y\ÜØYÙHŽˆˆ“‘•Û™™Ù]
	Û˜[YIË™ÚY
_H\È™Y[ˆ\›™Y‹Bˆ›™ŽˆÃBˆšYŽˆ™ÈšY—KBˆ›˜[YHŽˆ™™Ù]
›˜[YHŠKBˆ˜\›™YŽˆYKBˆ˜\›™YØ]Žˆ™™Ù]
˜\›™YØ]ŠKBˆ˜\›™YØžHŽˆÝÛ™\ƒBˆCBˆJKŒBƒBƒBˆÈ8¥ 8¥ 8¥ ÛÝ™\›˜[˜ÙHTH8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BƒB‘ÓÕ‘T“SÑWÑ’SHHÜËœ]š›Ú[ŠUWÑT‹™ÛÝ™\›˜[˜ÙKšœÛÛˆŠCBƒB™YˆØYÙÛÝ™\›˜[˜ÙJ
NƒBˆ™]\›ˆØYÚœÛÛŠÓÕ‘T“SÑWÑ’SKÈœ›ÜÜØ[ÈŽˆ×K›Ý\ÈŽˆß_JCBƒB™YˆØ]™WÙÛÝ™\›˜[˜ÙJÛÝŠNƒBˆØ]™WÚœÛÛŠÓÕ‘T“SÑWÑ’SKÛÝŠCBƒBƒB\œ›Ý]J‹Ø\KÝŒKÙÛÝ™\›˜[˜ÙKÜ›ÜÜØ[È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝŒWÙÛÝ™\›˜[˜ÙWÜ›ÜÜØ[Ê
NƒBˆˆˆ‘Ù][ÛÝ™\›˜[˜ÙH›ÜÜØ[ÈˆˆƒBˆÛÝˆHØYÙÛÝ™\›˜[˜ÙJ
CBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹œ›ÜÜØ[ÈŽˆÛÝ‹™Ù]
œ›ÜÜØ[È‹×J_JKŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÙÛÝ™\›˜[˜ÙKÜ›ÜÜØ[È‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÙÛÝ™\›˜[˜ÙWØÜ™X]WÜ›ÜÜØ[

NƒBˆˆˆÜ™X]HH™]ÈÛÝ™\›˜[˜ÙH›ÜÜØ[ˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ]HH]K™Ù]
]H‹ˆŠKœÝš\

CBˆ\ØÜš\[ÛˆH]K™Ù]
™\ØÜš\[Ûˆ‹ˆŠKœÝš\

CBˆØ]YÛÜžHH]K™Ù]
˜Ø]YÛÜžH‹›Ý\ˆŠCBˆ\˜][Û—Ù^\ÈH[
]K™Ù]
™\˜][Û—Ù^\È‹ÊJCBˆÜ™X]ÜˆH]K™Ù]
˜Ü™X]Üˆ‹ˆŠKœÝš\

CBƒBˆYˆ›Ý]HÜˆ›Ý\ØÜš\[ÛˆÜˆ›ÝÜ™X]ÜŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“Z\ÜÚ[™È™\]Z\™YšY[ÈŸJKBƒBˆ›ÜÜØ[HÃBˆšYŽˆˆ”“ÔÚ[
[YK[YJ
H
ˆL
_H‹Bˆ]HŽˆ]KBˆ™\ØÜš\[ÛˆŽˆ\ØÜš\[Û‹Bˆ˜Ø]YÛÜžHŽˆØ]YÛÜžKBˆœÝ]\ÈŽˆ˜XÝ]™H‹Bˆ›Ý\×Ù›ÜˆŽˆBˆ›Ý\×ØYØZ[œÝŽˆBˆ˜Ü™X]ÜˆŽˆÜ™X]Ü‹Bˆ˜Ü™X]YØ]Žˆ[YKœÝ™[YJ‰VKI[KIY‹[YK™Û][YJ
JKBˆ™[™×Ø]Žˆ[YKœÝ™[YJ‰VKI[KIY‹[YK™Û][YJ[YK[YJ
H
È\˜][Û—Ù^\È
ˆ
JCBˆCBƒBˆÛÝˆHØYÙÛÝ™\›˜[˜ÙJ
CBˆÛÝ–Èœ›ÜÜØ[È—K˜\[™
›ÜÜØ[
CBˆØ]™WÙÛÝ™\›˜[˜ÙJÛÝŠCBƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹œ›ÜÜØ[Žˆ›ÜÜØ[JKŒCBƒBƒB\œ›Ý]J‹Ø\KÝŒKÙÛÝ™\›˜[˜ÙKÝ›ÝH‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÙÛÝ™\›˜[˜ÙWÝ›ÝJ
NƒBˆˆˆƒBˆ›ÝHÛˆH›ÜÜØ[Ú]ˆ\›ˆ[™Ü\˜]Üˆ][Ü[H[™›Ü˜Ù[Y[ƒBˆ’VÎˆ™X[ÛÝ™\›˜[˜ÙH›Ý[™È
\›ˆ
È][Ü[H
ÈÛ‹XÚZ[ŠCBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ›ÜÜØ[ÚYH]K™Ù]
œ›ÜÜØ[ÚY‹ˆŠKœÝš\

CBˆ›Ý\ˆH]K™Ù]
›Ý\ˆ‹ˆŠKœÝš\

CBˆ›ÝHH]K™Ù]
›ÝH‹ˆŠKœÝš\

HÈ™›Üˆ‹˜YØZ[œÝ‹˜XœÝZ[ˆƒBˆ]]ÜÙXÜ™]H]K™Ù]
˜]]ÜÙXÜ™]‹ˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH]K™Ù]
œ\ÜÜ˜\ÙH‹ˆŠKœÝš\

CBƒBˆYˆ›Ý›ÜÜØ[ÚYÜˆ›Ý›Ý\ˆÜˆ›ÝH›Ý[ˆ
™›Üˆ‹˜YØZ[œÝ‹˜XœÝZ[ˆŠNƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[Y›ÝH]HŸJKBƒBˆÈ’SÔ’UHŽˆ]][XØ]H›Ý\ˆ
ÙÈ™Z™XÝ[Ûˆ™X\ÛÛŠCBˆÚËË\œ›Ü—ÚÙ^HH˜[Y]WÙY™™XÝ]™WØ]]
›Ý\‹]]ÜÙXÜ™]\ÜÜ˜\ÙJCBˆYˆ›ÝÚÎƒBˆYˆ\œ›Ü—ÚÙ^HOH››×ÙY™™XÝ]™WÜYÙHŽƒBˆ\›ÙÙÙ\‹Ø\›š[™Êˆ•›ÝH™Z™XÝYˆ]]Ù˜Z[Y
›×ÙY™™XÝ]™WÜYÙJH›ÜÜØ[^Ü›ÜÜØ[ÚYH›Ý\^Ý›Ý\ŸHŠCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ•›Ý\ˆ\È›ÈY™™XÝ]™HYÙHXØÙ\ÜÈ‹œ™X\ÛÛˆŽˆ˜]]Ù˜Z[YŸJKÃBˆYˆ\œ›Ü—ÚÙ^HOH›Z\ÜÚ[™×Ø]]ÜÙXÜ™]ŽƒBˆ\›ÙÙÙ\‹Ø\›š[™Êˆ•›ÝH™Z™XÝYˆ]]Ù˜Z[Y
Z\ÜÚ[™×Ø]]ÜÙXÜ™]
H›ÜÜØ[^Ü›ÜÜØ[ÚYH›Ý\^Ý›Ý\ŸHŠCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ˜]]ÜÙXÜ™]™\]Z\™Y›Üˆ›Ý[™È‹œ™X\ÛÛˆŽˆ˜]]Ù˜Z[YŸJKBˆYˆ\œ›Ü—ÚÙ^HOH›Z\ÜÚ[™×ÜYÙHŽƒBˆ\›ÙÙÙ\‹Ø\›š[™Êˆ•›ÝH™Z™XÝYˆ]]Ù˜Z[Y
›ÝÜYÙY
H›ÜÜØ[^Ü›ÜÜØ[ÚYH›Ý\^Ý›Ý\ŸHŠCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ•›Ý\ˆ›ÝYÙY‹œ™X\ÛÛˆŽˆ˜]]Ù˜Z[YŸJKBˆYˆ\œ›Ü—ÚÙ^HOHœÙ[™Û›ÝÙ[˜X›YŽƒBˆ\›ÙÙÙ\‹Ø\›š[™Êˆ•›ÝH™Z™XÝYˆ]]Ù˜Z[Y
Ù[™Û›ÝÙ[˜X›Y
H›ÜÜØ[^Ü›ÜÜØ[ÚYH›Ý\^Ý›Ý\ŸHŠCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ•›Ý\ˆÙ[™›Ý[˜X›Y‹œ™X\ÛÛˆŽˆ˜]]Ù˜Z[YŸJKBˆYˆ\œ›Ü—ÚÙ^HOHœ\ÜÜ˜\ÙWÜ™\]Z\™YŽƒBˆ\›ÙÙÙ\‹Ø\›š[™Êˆ•›ÝH™Z™XÝYˆ]]Ù˜Z[Y
\ÜÜ˜\ÙWÜ™\]Z\™Y
H›ÜÜØ[^Ü›ÜÜØ[ÚYH›Ý\^Ý›Ý\ŸHŠCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ”\ÜÜ˜\ÙH™\]Z\™Y‹œ™X\ÛÛˆŽˆ˜]]Ù˜Z[YŸJKBˆYˆ\œ›Ü—ÚÙ^HOHš[˜[YØ]]ŽƒBˆ\›ÙÙÙ\‹Ø\›š[™Êˆ•›ÝH™Z™XÝYˆ]]Ù˜Z[Y
[˜[YØ]]
H›ÜÜØ[^Ü›ÜÜØ[ÚYH›Ý\^Ý›Ý\ŸHŠCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[Y]]‹œ™X\ÛÛˆŽˆ˜]]Ù˜Z[YŸJKÃBƒBˆÈØYÛÝ™\›˜[˜ÙCBˆÛÝˆHØYÙÛÝ™\›˜[˜ÙJ
CBˆ›ÜÜØ[H™^

›Üˆ[ˆÛÝ–Èœ›ÜÜØ[È—HYˆÈšY—HOH›ÜÜØ[ÚY
K›Û™JCBƒBˆYˆ›Ý›ÜÜØ[ƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ”›ÜÜØ[›Ý›Ý[™ŸJKBƒBˆYˆ›ÜÜØ[™Ù]
œÝ]\ÈŠH›Ý[ˆÈ“ÔSˆ‹”USÔ•SWÔS‘S‘È‹›Û™K˜XÝ]™H—NƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆˆ”›ÜÜØ[\ÈÜ›ÜÜØ[™Ù]
	ÜÝ]\ÉË	ØÛÜÙY	Ê_HŸJKBƒBˆÈ’SÔ’UHŽˆÚXÚÈYˆ[™XYH›ÝY
ÙÈ™Z™XÝ[Ûˆ™X\ÛÛŠCBˆ›ÝWÚÙ^HHˆžÜ›ÜÜØ[ÚYNžÝ›Ý\ŸHƒBˆYˆ›ÝWÚÙ^H[ˆÛÝ‹™Ù]
›Ý\È‹ßJNƒBˆ\›ÙÙÙ\‹Ø\›š[™Êˆ•›ÝH™Z™XÝYˆ[™XYWÝ›ÝY›ÜÜØ[^Ü›ÜÜØ[ÚYH›Ý\^Ý›Ý\ŸHŠCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ[™XYH›ÝYÛˆ\È›ÜÜØ[‹œ™X\ÛÛˆŽˆ˜[™XYWÝ›ÝYŸJKBƒBˆÈ’VÌÎˆˆ•T“ˆTˆ“ÕCBˆÈ]\›Z[™HYˆ›Ý\ˆ\ÈÜ\˜]ÜƒBˆÔTUÔ”ÈHÜË™Ù][Š‘ÓÕ‘T“SÑWÓÔTUÔ”È‹ˆŠKœÜ]
‹ŠCBˆYˆ›ÝÔTUÔ”ÈÜˆÔTUÔ”ÈOHÈˆ—NƒBˆÈ\™ÛÙY˜[˜XÚÈ›Üˆ]ƒBˆÔTUÔ”ÈHÈ•—ÓÔTUÔ—ÌH‹•—ÓÔTUÔ—Ìˆ‹•—ÓÔTUÔ—ÌÈ—CBƒBˆ\×ÛÜ\˜]ÜˆH›Ý\ˆ[ˆÔTUÔ”ÃBˆ\›—Ø[[Ý[HŒHYˆ\×ÛÜ\˜]Üˆ[ÙHŒHÈYÚ\ˆ\›ˆ›ÜˆÜ\˜]ÜœÃBƒBˆÈ’SÔ’UHŽˆÚXÚÈ›Ý\ˆ\È[›ÝYÚ˜[[˜ÙH
ÙÈ™Z™XÝ[Ûˆ™X\ÛÛŠCBˆYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆ›Ý\—Ø˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
›Ý\‹Œ
JCBˆYˆ›Ý\—Ø˜[[˜ÙH\›—Ø[[Ý[ƒBˆ\›ÙÙÙ\‹Ø\›š[™Êˆ•›ÝH™Z™XÝYˆ[œÝY™šXÚY[Ø˜[[˜ÙH›ÜÜØ[^Ü›ÜÜØ[ÚYH›Ý\^Ý›Ý\ŸH˜[[˜ÙO^Ý›Ý\—Ø˜[[˜Ù_H™YY^Ø\›—Ø[[Ý[HŠCBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆˆ’[œÝY™šXÚY[˜[[˜ÙKˆ™YYØ\›—Ø[[Ý[HˆÈ›ÝH‹œ™X\ÛÛˆŽˆš[œÝY™šXÚY[Ø˜[[˜ÙHŸJKBƒBˆÈ\›ˆƒBˆYÙ\–Ý›Ý\—HH›Ý[™
›Ý\—Ø˜[[˜ÙHH\›—Ø[[Ý[ŠCBˆØ]™WÚœÛÛŠQÑT—Ñ’SKYÙ\ŠCBƒBˆÈÜš]HÓÕ—Õ“ÕH˜[œØXÝ[ÛˆÛ‹XÚZ[ƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆ›ÝWÝHÃBˆÚYŽˆˆ‘ÓÕ—Õ“ÕWÞÜ›ÜÜØ[ÚYWÞÚ[
[YK[YJ
J_WÞÜÙXÜ™]ËÚÙ[—Ú^

_H‹Bˆ\HŽˆ‘ÓÕ—Õ“ÕH‹Bˆœ›ÜÜØ[ÚYŽˆ›ÜÜØ[ÚYBˆ›Ý\ˆŽˆ›Ý\‹Bˆ›ÝHŽˆ›ÝKBˆš\×ÛÜ\˜]ÜˆŽˆ\×ÛÜ\˜]Ü‹Bˆ˜\›—Ø[[Ý[Žˆ\›—Ø[[Ý[Bˆ[Y\Ý[\Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆ˜›ØÚÈŽˆ[ŠÚZ[ŠH
ÈCBˆCBˆÚZ[‹˜\[™
›ÝWÝ
CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBƒBˆÈ™XÛÜ™›ÝH[ˆÛÝ™\›˜[˜ÙCBˆYˆ›Ý\Èˆ›Ý[ˆÛÝŽƒBˆÛÝ–È›Ý\È—HHßCBˆÛÝ–È›Ý\È—VÝ›ÝWÚÙ^WHHÃBˆ›ÝHŽˆ›ÝKBˆ›Ý\ˆŽˆ›Ý\‹Bˆš\×ÛÜ\˜]ÜˆŽˆ\×ÛÜ\˜]Ü‹Bˆ˜\›—Ø[[Ý[Žˆ\›—Ø[[Ý[Bˆ[Y\Ý[\Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆÚYŽˆ›ÝWÝÈÚY—CBˆCBƒBˆÈ\]H›ÜÜØ[ÛÝ[ÃBˆYˆ›ÝHOH™›ÜˆŽƒBˆ›ÜÜØ[È›Ý\×Ù›Üˆ—HH›ÜÜØ[™Ù]
›Ý\×Ù›Üˆ‹
H
ÈCBˆ[Yˆ›ÝHOH˜YØZ[œÝŽƒBˆ›ÜÜØ[È›Ý\×ØYØZ[œÝ—HH›ÜÜØ[™Ù]
›Ý\×ØYØZ[œÝ‹
H
ÈCBˆ[ÙNˆÈXœÝZ[ƒBˆ›ÜÜØ[È›Ý\×ØXœÝZ[ˆ—HH›ÜÜØ[™Ù]
›Ý\×ØXœÝZ[ˆ‹
H
ÈCBƒBˆÈ˜XÚÈÜ\˜]Üˆ›Ý\ÃBˆYˆ›Ü\˜]Ü—Ý›Ý\Èˆ›Ý[ˆ›ÜÜØ[ƒBˆ›ÜÜØ[È›Ü\˜]Ü—Ý›Ý\È—HH×CBˆYˆ\×ÛÜ\˜]Üˆ[™›ÝHOH˜XœÝZ[ˆŽƒBˆ›ÜÜØ[È›Ü\˜]Ü—Ý›Ý\È—K˜\[™
È›Ý\ˆŽˆ›Ý\‹›ÝHŽˆ›ÝK[Y\Ý[\Žˆ›ÝWÝÈ[Y\Ý[\—_JCBƒBˆÈ’VÌŽˆÚXÚÈÜ\˜]Üˆ][Ü[CBˆRS—ÓÔTUÔ—Õ“ÕTÈH[
ÜÝš\Ù[—Ü][Ý\ÊÜË™Ù][Š“RS—ÓÔTUÔ—Õ“ÕTÈ‹ŒÈŠJJCBˆÜ\˜]Ü—ØÛÝ[H[Š›ÜÜØ[™Ù]
›Ü\˜]Ü—Ý›Ý\È‹×JJCBƒBˆÈ\]H›ÜÜØ[Ý]\ÃBˆYˆ›ÜÜØ[™Ù]
œÝ]\ÈŠH[ˆÓ›Û™K˜XÝ]™H—NƒBˆ›ÜÜØ[ÈœÝ]\È—HH“ÔSˆƒBƒBˆYˆÜ\˜]Ü—ØÛÝ[HRS—ÓÔTUÔ—Õ“ÕTÎƒBˆ›ÜÜØ[ÈœÝ]\È—HH”USÔ•SWÔ‘PPÒQƒBˆ\›ÙÙÙ\‹š[™›Êˆ”USÔ•SH‘PPÒQˆ›ÜÜØ[Ü›ÜÜØ[ÚYH\ÈÛÜ\˜]Ü—ØÛÝ[HÜ\˜]Üˆ›Ý\ÈŠCBˆ[YˆÜ\˜]Ü—ØÛÝ[ˆƒBˆ›ÜÜØ[ÈœÝ]\È—HH”USÔ•SWÔS‘S‘ÈƒBƒBˆÈ™XÛÜ™Ý[ˆ\›™Y›Üˆ\È›ÜÜØ[Bˆ›ÜÜØ[ÈÝ[Ø\›™Y—HH›ÜÜØ[™Ù]
Ý[Ø\›™Y‹Œ
H
È\›—Ø[[Ý[BƒBˆØ]™WÙÛÝ™\›˜[˜ÙJÛÝŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆ›Y\ÜØYÙHŽˆ•›ÝH™XÛÜ™Y‹Bˆ˜\›™YÝˆŽˆ\›—Ø[[Ý[BˆÚYŽˆ›ÝWÝÈÚY—KBˆœ›ÜÜØ[ÜÝ]\ÈŽˆ›ÜÜØ[ÈœÝ]\È—KBˆ›Ü\˜]Ü—Ý›Ý\ÈŽˆÜ\˜]Ü—ØÛÝ[Bˆœ][Ü[WÜ™\]Z\™YŽˆRS—ÓÔTUÔ—Õ“ÕTÃBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KÝŒKÙÛÝ™\›˜[˜ÙKÙš[˜[^™H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÙÛÝ™\›˜[˜ÙWÙš[˜[^™J
NƒBˆˆˆƒBˆš[˜[^™HH›ÜÜØ[Y\ˆ][Ü[H™XXÚY[™›Ý[™ÈÚ[™ÝÈÛÜÙYƒBˆ’VÍˆÛ‹XÚZ[ˆš[˜[^˜][ÛˆÚ]ÓÕ—Ñ’SSV‘H˜[œØXÝ[Û‹ƒBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆ›ÜÜØ[ÚYH]K™Ù]
œ›ÜÜØ[ÚY‹ˆŠKœÝš\

CBˆÜ\˜]ÜˆH]K™Ù]
›Ü\˜]Üˆ‹ˆŠKœÝš\

CBˆ]]ÜÙXÜ™]H]K™Ù]
˜]]ÜÙXÜ™]‹ˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH]K™Ù]
œ\ÜÜ˜\ÙH‹ˆŠKœÝš\

CBƒBˆYˆ›Ý›ÜÜØ[ÚYÜˆ›ÝÜ\˜]ÜŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆœ›ÜÜØ[ÚY[™Ü\˜]Üˆ™\]Z\™YŸJKBƒBˆÈ]][XØ]HÜ\˜]ÜƒBˆÚËË\œ›Ü—ÚÙ^HH˜[Y]WÙY™™XÝ]™WØ]]
Ü\˜]Ü‹]]ÜÙXÜ™]\ÜÜ˜\ÙJCBˆYˆ›ÝÚÎƒBˆYˆ\œ›Ü—ÚÙ^HOH››×ÙY™™XÝ]™WÜYÙHŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“Ü\˜]Üˆ\È›ÈY™™XÝ]™HYÙHXØÙ\ÜÈŸJKÃBˆYˆ\œ›Ü—ÚÙ^HOH›Z\ÜÚ[™×Ø]]ÜÙXÜ™]ŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“Z\ÜÚ[™È]]ÜÙXÜ™]ŸJKBˆYˆ\œ›Ü—ÚÙ^HOH›Z\ÜÚ[™×ÜYÙHŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“Ü\˜]Üˆ›ÝYÙYŸJKBˆYˆ\œ›Ü—ÚÙ^HOHœÙ[™Û›ÝÙ[˜X›YŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“Ü\˜]ÜˆÙ[™›Ý[˜X›YŸJKBˆYˆ\œ›Ü—ÚÙ^HOHœ\ÜÜ˜\ÙWÜ™\]Z\™YŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ”\ÜÜ˜\ÙH™\]Z\™YŸJKBˆYˆ\œ›Ü—ÚÙ^HOHš[˜[YØ]]ŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ’[˜[Y]]ŸJKÃBƒBˆÈ™\šYžHÜ\˜]ÜˆÝ]\ÃBˆÔTUÔ”ÈHÜË™Ù][Š‘ÓÕ‘T“SÑWÓÔTUÔ”È‹ˆŠKœÜ]
‹ŠCBˆYˆ›ÝÔTUÔ”ÈÜˆÔTUÔ”ÈOHÈˆ—NƒBˆÔTUÔ”ÈHÈ•—ÓÔTUÔ—ÌH‹•—ÓÔTUÔ—Ìˆ‹•—ÓÔTUÔ—ÌÈ—CBˆYˆÜ\˜]Üˆ›Ý[ˆÔTUÔ”ÎƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ“›Ý[ˆÜ\˜]ÜˆŸJKÃBƒBˆÈØYÛÝ™\›˜[˜ÙCBˆÛÝˆHØYÙÛÝ™\›˜[˜ÙJ
CBˆ›ÜÜØ[H™^

›Üˆ[ˆÛÝ–Èœ›ÜÜØ[È—HYˆÈšY—HOH›ÜÜØ[ÚY
K›Û™JCBƒBˆYˆ›Ý›ÜÜØ[ƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ”›ÜÜØ[›Ý›Ý[™ŸJKBƒBˆÈÚXÚÈYˆ][Ü[H™XXÚYBˆRS—ÓÔTUÔ—Õ“ÕTÈH[
ÜÝš\Ù[—Ü][Ý\ÊÜË™Ù][Š“RS—ÓÔTUÔ—Õ“ÕTÈ‹ŒÈŠJJCBˆÜ\˜]Ü—ØÛÝ[H[Š›ÜÜØ[™Ù]
›Ü\˜]Ü—Ý›Ý\È‹×JJCBƒBˆYˆÜ\˜]Ü—ØÛÝ[RS—ÓÔTUÔ—Õ“ÕTÎƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆ™\œ›Üˆ‹Bˆ›Y\ÜØYÙHŽˆˆ”][Ü[H›Ý™XXÚYˆ™YYÓRS—ÓÔTUÔ—Õ“ÕTßHÜ\˜]ÜœË]™HÛÜ\˜]Ü—ØÛÝ[HƒBˆJKBƒBˆYˆ›ÜÜØ[™Ù]
œÝ]\ÈŠHOH‘’SSV‘QŽƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ[™XYHš[˜[^™YŸJKBƒBˆÈ]\›Z[™H™\Ý[Bˆ›Ý\×Ù›ÜˆH›ÜÜØ[™Ù]
›Ý\×Ù›Üˆ‹
CBˆ›Ý\×ØYØZ[œÝH›ÜÜØ[™Ù]
›Ý\×ØYØZ[œÝ‹
CBˆ™\Ý[HPÐÑTQˆYˆ›Ý\×Ù›Üˆˆ›Ý\×ØYØZ[œÝ[ÙH”‘R‘PÕQƒBƒBˆÈ’VÍˆÜš]HÓÕ—Ñ’SSV‘H˜[œØXÝ[ÛˆÛ‹XÚZ[ƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆš[˜[^™WÝHÃBˆÚYŽˆˆ‘ÓÕ—Ñ’SSV‘WÞÜ›ÜÜØ[ÚYWÞÚ[
[YK[YJ
J_H‹Bˆ\HŽˆ‘ÓÕ—Ñ’SSV‘H‹Bˆœ›ÜÜØ[ÚYŽˆ›ÜÜØ[ÚYBˆœ™\Ý[Žˆ™\Ý[Bˆ›Ý\×Ù›ÜˆŽˆ›Ý\×Ù›Ü‹Bˆ›Ý\×ØYØZ[œÝŽˆ›Ý\×ØYØZ[œÝBˆ›Ý\×ØXœÝZ[ˆŽˆ›ÜÜØ[™Ù]
›Ý\×ØXœÝZ[ˆ‹
KBˆ›Ü\˜]Ü—Ý›Ý\ÈŽˆÜ\˜]Ü—ØÛÝ[BˆÝ[Ø\›™YŽˆ›ÜÜØ[™Ù]
Ý[Ø\›™Y‹Œ
KBˆ™š[˜[^™YØžHŽˆÜ\˜]Ü‹Bˆ[Y\Ý[\Žˆ[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JKBˆ˜›ØÚÈŽˆ[ŠÚZ[ŠH
ÈCBˆCBˆÚZ[‹˜\[™
š[˜[^™WÝ
CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBƒBˆÈ\]H›ÜÜØ[Bˆ›ÜÜØ[ÈœÝ]\È—HH‘’SSV‘QƒBˆ›ÜÜØ[Èœ™\Ý[—HH™\Ý[Bˆ›ÜÜØ[È™š[˜[^™YØ]—HHš[˜[^™WÝÈ[Y\Ý[\—CBˆ›ÜÜØ[È™š[˜[^™YØžH—HHÜ\˜]ÜƒBˆ›ÜÜØ[È™š[˜[^™WÝÚY—HHš[˜[^™WÝÈÚY—CBƒBˆØ]™WÙÛÝ™\›˜[˜ÙJÛÝŠCBƒBˆ\›ÙÙÙ\‹š[™›Êˆ‘’SSV‘Qˆ›ÜÜØ[Ü›ÜÜØ[ÚYH™\Ý[^Ü™\Ý[K›Ý\Ï^Ý›Ý\×Ù›ÜŸNžÝ›Ý\×ØYØZ[œÝHŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹Bˆœ™\Ý[Žˆ™\Ý[Bˆœ›ÜÜØ[ÜÝ]\ÈŽˆ‘’SSV‘Q‹BˆÚYŽˆš[˜[^™WÝÈÚY—KBˆ›Ý\×Ù›ÜˆŽˆ›Ý\×Ù›Ü‹Bˆ›Ý\×ØYØZ[œÝŽˆ›Ý\×ØYØZ[œÝBˆÝ[Ø\›™YŽˆ›ÜÜØ[™Ù]
Ý[Ø\›™Y‹Œ
CBˆJKŒBƒBƒBˆÈ8¥ 8¥ 8¥ URPHYšXÙHØÚ[XH	ˆ[™Ù\Ý[Ûˆ8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BƒB\œ›Ý]J‹ÜØÚ[X\ËÜ]ZXKXYšXÙKœØÚ[XKšœÛÛˆŠCB™YˆÙ\™WÜ]ZXWÜØÚ[XJ
NƒBˆˆˆ”Ù\™HURPHYšXÙH”ÓÓˆØÚ[XHˆˆƒBˆØÚ[XWÜ]HÜËœ]š›Ú[ŠÜËœ]™\›˜[YJ×Ùš[W×ÊKœØÚ[X\È‹œ]ZXKXYšXÙKœØÚ[XKšœÛÛˆŠCBˆYˆ›ÝÜËœ]™^\ÝÊØÚ[XWÜ]
NƒBˆ™]\›ˆœÛÛšYžJÈœÝ]\ÈŽˆ™\œ›Üˆ‹›Y\ÜØYÙHŽˆ”ØÚ[XHš[H›Ý›Ý[™ŸJKBˆ™]\›ˆÙ[™Ùš[JØÚ[XWÜ]Z[Y]\OH˜\XØ][Û‹ÜØÚ[XJÚœÛÛˆŠCBƒBƒB\œ›Ý]J‹Ø\KÙÛÝ™\›˜[˜ÙKÜ]ZXKØYšXÙH‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÜ]ZXWØYšXÙJ
NƒBˆˆˆƒBˆ[™Ù\ÝURPHRH›ÙH]Y]YšXÙKƒBˆ˜[Y]\ÈYØZ[œÝ]ZXKXYšXÙKœØÚ[XKšœÛÛˆ[™ÝÜ™\È\ÈÜXÚX[ÛÝ™\›˜[˜ÙHÜÝƒBˆ™]\›œÎˆÈœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹œÜÝÚYŽˆ‹‹‹ˆ‹\›Žˆ‹‹‹ˆŸCBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBƒBˆÈ˜\ÚXÈ˜[Y][ÛˆHÚXÚÈ™\]Z\™YšY[È\ˆØÚ[XCBˆ™\]Z\™YHÈœØÚ[XWÝ™\œÚ[Ûˆ‹[Y\Ý[\‹˜]Y]Üˆ‹œ™\È‹˜ÛÛ[Z]‹Bˆ]H‹œÙ]™\š]H‹œš[Üš]Y\È‹›Ü[ÛœÈ‹œ]ÚÜ[ˆ—CBˆZ\ÜÚ[™ÈHÙˆ›Üˆˆ[ˆ™\]Z\™YYˆˆ›Ý[ˆ]WCBˆYˆZ\ÜÚ[™ÎƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆ™\œ›Üˆ‹Bˆ›Y\ÜØYÙHŽˆˆ“Z\ÜÚ[™È™\]Z\™YšY[ÎˆÉË	Ëš›Ú[ŠZ\ÜÚ[™Ê_HƒBˆJKBƒBˆÈ˜[Y]HØÚ[XWÝ™\œÚ[ÛƒBˆYˆ]K™Ù]
œØÚ[XWÝ™\œÚ[ÛˆŠHOH”URPHYšXÙHŒKŒŒŽƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆ™\œ›Üˆ‹Bˆ›Y\ÜØYÙHŽˆ’[˜[YØÚ[XWÝ™\œÚ[Û‹ˆ^XÝY	ÔURPHYšXÙHŒKŒŒ	ÈƒBˆJKBƒBˆÈ˜[Y]HÙ]™\š]CBˆ˜[YÜÙ]™\š]Y\ÈHÈ“ÐÒÑTˆ‹“PR“Ôˆ‹“RS“Ôˆ‹’S‘“È—CBˆYˆ]K™Ù]
œÙ]™\š]HŠH›Ý[ˆ˜[YÜÙ]™\š]Y\ÎƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆ™\œ›Üˆ‹Bˆ›Y\ÜØYÙHŽˆˆ’[˜[YÙ]™\š]Kˆ]\Ý™HÛ™HÙŽˆÉË	Ëš›Ú[Š˜[YÜÙ]™\š]Y\Ê_HƒBˆJKBƒBˆÈ˜[Y]Hš[Üš]Y\È\œ˜^CBˆš[Üš]Y\ÈH]K™Ù]
œš[Üš]Y\È‹×JCBˆYˆ›Ý\Ú[œÝ[˜ÙJš[Üš]Y\Ë\Ý
HÜˆ[Šš[Üš]Y\ÊHHÜˆ[Šš[Üš]Y\ÊHˆŒƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆ™\œ›Üˆ‹Bˆ›Y\ÜØYÙHŽˆœš[Üš]Y\È]\Ý™H[ˆ\œ˜^HÚ]KLŒ][\ÈƒBˆJKBƒBˆÈ˜[Y]HÜ[ÛœÈ\œ˜^CBˆÜ[ÛœÈH]K™Ù]
›Ü[ÛœÈ‹×JCBˆYˆ›Ý\Ú[œÝ[˜ÙJÜ[ÛœË\Ý
HÜˆ[ŠÜ[ÛœÊHHÜˆ[ŠÜ[ÛœÊHˆNƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆ™\œ›Üˆ‹Bˆ›Y\ÜØYÙHŽˆ›Ü[ÛœÈ]\Ý™H[ˆ\œ˜^HÚ]KMH][\ÈƒBˆJKBƒBˆÈÜ™X]HÛÝ™\›˜[˜ÙHÜÝBˆÜÝÚYHˆ”URP^Ú[
[YK[YJ
H
ˆL
_HƒBƒBˆÈZ[ÛÝ™\›˜[˜ÙH›ÜÜØ[œ›ÛHURPHYšXÙCBˆ›ÜÜØ[HÃBˆšYŽˆÜÝÚYBˆ\HŽˆ”URPWÐQ’PÑH‹ÈÜXÚX[\H›Üˆ™[™\š[™ÃBˆ]HŽˆ]K™Ù]
]HŠKBˆ™\ØÜš\[ÛˆŽˆˆ]Y]žHÙ]K™Ù]
	Ø]Y]Ü‰Ê_HHÙ]™\š]NˆÙ]K™Ù]
	ÜÙ]™\š]IÊ_H‹Bˆ˜Ø]YÛÜžHŽˆœ›ÝØÛÛ‹ÈURPHYšXÙH\È[Ø^\È›ÝØÛÛ\™[]YBˆœÝ]\ÈŽˆ˜XÝ]™HˆYˆ]K™Ù]
œ™\]Z\™\×Ø\›Ý˜[‹YJH[ÙHš[™›È‹Bˆ›Ý\×Ù›ÜˆŽˆBˆ›Ý\×ØYØZ[œÝŽˆBˆ˜Ü™X]ÜˆŽˆ]K™Ù]
˜]Y]Üˆ‹”URPHRH›ÙHŠKBˆ˜Ü™X]YØ]Žˆ[YKœÝ™[YJ‰VKI[KIY‹[YK™Û][YJ
JKBˆ™[™×Ø]Žˆ[YKœÝ™[YJ‰VKI[KIY‹[YK™Û][YJ[YK[YJ
H
ÈÈ
ˆ
JKÈÈ^\ÃBˆÈÝÜ™H[URPH]CBˆœ]ZXWÙ]HŽˆ]CBˆCBƒBˆÈØ]™HÈÛÝ™\›˜[˜ÙCBˆÛÝˆHØYÙÛÝ™\›˜[˜ÙJ
CBˆÛÝ–Èœ›ÜÜØ[È—K˜\[™
›ÜÜØ[
CBˆØ]™WÙÛÝ™\›˜[˜ÙJÛÝŠCBƒBˆÈÙ[™\˜]HT“BˆÛÝ™\›˜[˜ÙWÝ\›H]K™Ù]
™ÛÝ™\›˜[˜ÙWÝ\›ŠHÜˆšÎ‹ËÝ˜ÚZ[‹\œ˜Z[Ø^K˜\ÙÛÝ™\›˜[˜ÙHƒBƒBˆ™]\›ˆœÛÛšYžJÃBˆœÝ]\ÈŽˆœÝXØÙ\ÜÈ‹BˆœÜÝÚYŽˆÜÝÚYBˆ\›ŽˆÛÝ™\›˜[˜ÙWÝ\›Bˆ›Y\ÜØYÙHŽˆ”URPHYšXÙHÜÝYÈÛÝ™\›˜[˜ÙHÝXØÙ\ÜÙ[HƒBˆJKŒCBƒBƒBˆÈ8¥ 8¥ 8¥ \ÙHˆ[ÕRHÛÛ	ˆÛÝ™\›˜[˜ÙHT\È8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BƒB\œ›Ý]J‹Ø\KÚ[ÝÝ[[Y]žH‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÚ[ÝÝ[[Y]žJ
NƒBˆˆˆƒBˆÝX›Z][Õ[[Y]žH]H›ÜˆÔÈZ[š[™È™]Ø\™ËƒBƒBˆ\Ù\œÈX\›ˆˆ›ÜˆÛÛšX][™È›Ý]H]H]˜Z[œÈH]]Ü[ÝƒBˆ™]Ø\™›Ü›][NˆŒHˆ\ˆLÔÈØ[\\È
›Ý]HÚ[ÊKƒBƒBˆ^XÝY”ÓÓŽƒBˆÃBˆ˜Y™\ÜÈŽˆ•‹‹‹ˆ‹Bˆ™]šXÙWÚYŽˆ›Ü[Û˜[Ù]šXÙWÚY[YšY\ˆ‹Bˆœ›Ý]WÚ\ÚŽˆš\ÚÛÙ—ÙÜ×Ü]‹BˆœØ[\\ÈŽˆ[‹È[X™\ˆÙˆÔÈ]HÚ[ÃBˆ›]\ÚX×ÜÙ\ÜÚ[ÛˆŽˆ‹‹‹ˆ‹ÈÜ[Û˜[ˆ[šÙY]\ÚXÈÙ\ÜÚ[Ûˆ›Üˆš\Bˆ˜]]ÜÙXÜ™]Žˆ‹‹‹ˆˆÈÜ[Û˜[ˆ›Üˆ]][XØ][ÛƒBˆCBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆY™\ÜÈH
]K™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

CBˆ]šXÙWÚYH
]K™Ù]
™]šXÙWÚYŠHÜˆˆŠKœÝš\

CBˆ›Ý]WÚ\ÚH
]K™Ù]
œ›Ý]WÚ\ÚŠHÜˆˆŠKœÝš\

CBˆØ[\\ÈH[
]K™Ù]
œØ[\\È‹
JCBˆ]\ÚX×ÜÙ\ÜÚ[ÛˆH
]K™Ù]
›]\ÚX×ÜÙ\ÜÚ[ÛˆŠHÜˆˆŠKœÝš\

CBƒBˆYˆ›ÝY™\ÜÈÜˆ›Ý›Ý]WÚ\ÚÜˆØ[\\ÈHƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“Z\ÜÚ[™È™\]Z\™YšY[ÎˆY™\ÜË›Ý]WÚ\ÚØ[\\ÈŸJKBƒBˆÈ™\šYžHY™\ÜÈ^\ÝÈ[ˆYÙ\ˆÜˆYÙ\ÃBˆYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆYÙ\ÈHØYÚœÛÛŠQÑWÐÒRS‹×JCBƒBˆY™\Ü×Ù^\ÝÈHY™\ÜÈ[ˆYÙ\ˆÜˆ[žJ™Ù]
—ØY™\ÜÈŠHOHY™\ÜÈ›Üˆ[ˆYÙ\ÊCBˆYˆ›ÝY™\Ü×Ù^\ÝÎƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆY™\ÜÈ›Ý›Ý[™[ˆÞ\Ý[HŸJKBƒBˆÈØ[Ý[]HÔÈZ[š[™È™]Ø\™ˆŒHˆ\ˆLØ[\\È
Z[ˆLØ[\\ÊCBˆÈ\È[˜Ù[]š^™\È\Ù\œÈÈÛÛšX]H›Ý]H]H›Üˆ]]Ü[Ý˜Z[š[™ÃBˆÔ×Ô‘UÐT‘ÔT—ÌLÔÐSTTÈHŒCBˆ™]Ø\™ÝˆH›Ý[™

Ø[\\ÈËÈL
H
ˆÔ×Ô‘UÐT‘ÔT—ÌLÔÐSTTËŠHYˆØ[\\ÈHL[ÙHŒBƒBˆÈÜ™X]H[Õ[[Y]žH˜[œØXÝ[ÛƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBˆÈH[YKœÝ™[YJ‰VKI[KIY	R‰SN‰TÈUÈ‹[YK™Û][YJ
JCBˆÚYHˆ’SÕUSSK^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBƒBˆHÃBˆ\HŽˆš[ÝÝ[[Y]žH‹Bˆ˜Y™\ÜÈŽˆY™\ÜËBˆ™]šXÙWÚYŽˆ]šXÙWÚYBˆœ›Ý]WÚ\ÚŽˆ›Ý]WÚ\ÚBˆœØ[\\ÈŽˆØ[\\ËBˆ›]\ÚX×ÜÙ\ÜÚ[ÛˆŽˆ]\ÚX×ÜÙ\ÜÚ[ÛˆYˆ]\ÚX×ÜÙ\ÜÚ[Ûˆ[ÙH›Û™KBˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆœÝ]\ÈŽˆ˜ÛÛ™š\›YYƒBˆCBˆÚZ[‹˜\[™

CBƒBˆÈYˆ™]Ø\™X\›™YÜ™Y]ˆ[™ÙÈZ[š[™È˜[œØXÝ[ÛƒBˆYˆ™]Ø\™ÝˆˆƒBˆÈÜ™Y]ˆÈ\Ù\ˆ
œ›ÛHRHÛÛ
CBˆZWØ˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
RWÕÐSUÐQ‘TÔËŒ
JCBˆYˆZWØ˜[[˜ÙHH™]Ø\™ÝŽƒBˆYÙ\–ÐRWÕÐSUÐQ‘TÔ×HH›Ý[™
ZWØ˜[[˜ÙHH™]Ø\™Ý‹ŠCBˆYÙ\–ØY™\Ü×HH›Ý[™
›Ø]
YÙ\‹™Ù]
Y™\ÜËŒ
JH
È™]Ø\™Ý‹ŠCBƒBˆÈÙÈÔÈZ[š[™È™]Ø\™˜[œØXÝ[ÛƒBˆ™]Ø\™ÝHÃBˆ\HŽˆ™Ü×ÛZ[š[™È‹Bˆ™œ›ÛHŽˆRWÕÐSUÐQ‘TÔËBˆÈŽˆY™\ÜËBˆ˜[[Ý[Žˆ™]Ø\™Ý‹BˆœØ[\\ÈŽˆØ[\\ËBˆœ›Ý]WÚ\ÚŽˆ›Ý]WÚ\ÚBˆ›]\ÚX×ÜÙ\ÜÚ[ÛˆŽˆ]\ÚX×ÜÙ\ÜÚ[ÛˆYˆ]\ÚX×ÜÙ\ÜÚ[Ûˆ[ÙH›Û™KBˆ[Y\Ý[\ŽˆËBˆÚYŽˆˆ‘ÔËSRS‘K^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_H‹Bˆ››ÝHŽˆˆ‘ÔÈ›Ý]HÛÛšX][ÛŽˆÜØ[\\ßHØ[\\È8¡¤ˆ]]Ü[Ý˜Z[š[™ÈƒBˆCBˆÚZ[‹˜\[™
™]Ø\™Ý
CBˆÈœ™]Ø\™Ýˆ—HH™]Ø\™ÝƒBˆÈœ™]Ø\™ÝÚY—HH™]Ø\™ÝÈÚY—CBƒBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆØ]™WÚœÛÛŠQÑT—Ñ’SKYÙ\ŠCBƒBˆÙÙÙ\‹š[™›Êˆ¼'äãHÔÈZ[š[™ÎˆØY™\ÜßHHÜØ[\\ßHØ[\\È8¡¤ˆÜ™]Ø\™ÝŸHˆ
›Ý]NˆÜ›Ý]WÚ\ÚÎŒM—_K‹‹ŠHŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆÚYŽˆÚYBˆœØ[\\ÈŽˆØ[\\ËBˆœ™]Ø\™ÝˆŽˆ™]Ø\™Ý‹Bˆ›Y\ÜØYÙHŽˆˆ•[[Y]žH™XÛÜ™YˆÜØ[\\ßHØ[\\Èˆ
È
ˆ‹X\›™YÜ™]Ø\™ÝŸHˆˆYˆ™]Ø\™Ýˆˆ[ÙHˆŠCBˆJKŒCBƒBƒB\œ›Ý]J‹Ø\KØZWÜÛÛÜÝ]\È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØZWÜÛÛÜÝ]\Ê
NƒBˆˆˆƒBˆÙ]Ý\œ™[RHÛÛÝ]\ËƒBˆ™]\›œÎƒBˆÃBˆ˜ZWÜÛÛØ˜[[˜ÙHŽˆ›Ø]‹BˆÝ[Û]\ÚX×Ý\ÈŽˆ›Ø]‹BˆÝ[ØZWÙ\ÝšX]YŽˆ›Ø]‹Bˆ›\ÝÙ\ÝšX][Û—Ý[YHŽˆ\ÛÎŒOˆ‹BˆÝ[Û]\ÚX×Ý\×ØÛÝ[Žˆ[‹BˆÝ[ØZWÜ™]Ø\™×ØÛÝ[Žˆ[ƒBˆCBˆˆˆƒBˆÛÛHÙ]ØZWÜÛÛÜÝ]J
CBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÛÛŽˆÛÛBˆJKŒBƒBƒBˆÈ8¥ 8¥ 8¥ ‘T’Q–RQS•QÔUSÓˆS‘ÒS•È8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BˆÈ\ÙH[™Ú[È[ÝÈH^\›˜[™\šYžRQÙ\šXÙH
›Û›ÜË]™\šYžZY\œ˜Z[Ø^K˜\
CBˆÈÈ[\˜XÝÚ]H›Û›ÜÈ›ØÚØÚZ[ˆ›ÜŽƒBˆÈH\ÚÝX›Z\ÜÚ[Ûˆ[™™\šYšXØ][Ûˆ
ØÝ[Y[[YÜš]JCBˆÈHØ[]]][XØ][ÛƒBˆÈH™]Ø\™È\ÝšX][Ûˆ˜\ÙYÛˆ™\šYšXØ][ÛˆXÝ]š]CBƒB•‘T’Q–RQÐSÕÑQÓÔ’QÒS”ÈHÃBˆšÎ‹ËÝ›Û›ÜË]™\šYžZY™\˜Ù[˜\‹BˆšÎ‹ËÝ›Û›ÜË]™\šYžZY\œ˜Z[Ø^K˜\‹Bˆš‹ËÛØØ[ÜÝŒÌ‹Bˆš‹ËÛØØ[ÜÝŽ‹B—CBƒBƒB™YˆÝ™\šYžWÝ™\šYžZYÛÜšYÚ[Š
NƒBˆˆˆÚXÚÈYˆ™\]Y\ÝÛÛY\Èœ›ÛH[ÝÙY™\šYžRQÜšYÚ[œÈÜˆ\È˜[YYZ[ˆÙXÜ™]ˆˆˆƒBˆÜšYÚ[ˆH™\]Y\ÝšXY\œË™Ù]
“ÜšYÚ[ˆ‹ˆŠCBˆYZ[—ÜÙXÜ™]H™\]Y\ÝšXY\œË™Ù]
–PYZ[‹TÙXÜ™]‹ˆŠHÜˆ™\]Y\Ý˜\™ÜË™Ù]
˜YZ[—ÜÙXÜ™]‹ˆŠCBƒBˆYˆYZ[—ÜÙXÜ™][™YZ[—ÜÙXÜ™]OHQRS—ÔÑPÔ‘UƒBˆ™]\›ˆYCBˆYˆÜšYÚ[ˆ[ˆ‘T’Q–RQÐSÕÑQÓÔ’QÒS”ÎƒBˆ™]\›ˆYCBˆÈ[ÛÈ[ÝÈYˆ™Y™\™\ˆX]Ú\ÃBˆ™Y™\™\ˆH™\]Y\ÝšXY\œË™Ù]
”™Y™\™\ˆ‹ˆŠCBˆ›Üˆ[ÝÙY[ˆ‘T’Q–RQÐSÕÑQÓÔ’QÒS”ÎƒBˆYˆ™Y™\™\‹œÝ\ÝÚ]
[ÝÙY
NƒBˆ™]\›ˆYCBˆ™]\›ˆ˜[ÙCBƒBƒB\œ›Ý]J‹Ø\KØÚZ[‹Ú\ÚÜÝX›Z]‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØÚZ[—Ú\ÚÜÝX›Z]

NƒBˆˆˆƒBˆÝX›Z]HØÝ[Y[\ÚÈH›ØÚØÚZ[ˆ›Üˆ[[]]X›H™\šYšXØ][Û‹ƒBˆ\ÙYžH™\šYžRQÈ[˜ÚÜˆØÝ[Y[\Ú\ÈÛ‹XÚZ[‹ƒBƒBˆ™\]Y\ÝƒBˆÃBˆš\ÚŽˆœÚLM—Ú\ÚÛÙ—ÙØÝ[Y[‹Bˆš\ÚÝ\HŽˆ™ØÝ[Y[Y[]_ÚYÛ˜]\™_ÞXÈ‹BˆØ[]Žˆ•‹‹‹ˆ‹ÈÝÛ™\ˆØ[]Bˆ›Y]Y]HŽˆÃBˆ™ØÝ[Y[Ý\HŽˆœ\ÜÜÜYXÙ[œÙ_‹‹ˆ‹Bˆ™\šYšXØ][Û—ÚYŽˆ]ZY‹Bˆ‹‹ƒBˆCBˆCBƒBˆ™\ÜÛœÙNƒBˆÃBˆ›ÚÈŽˆYKBˆÚYŽˆ•‘T’Q–KK‹‹ˆ‹Bˆ˜›ØÚ×ÚZYÚŽˆLŒÍKBˆ[Y\Ý[\ŽˆŒŒK‹‹ˆƒBˆCBˆˆˆƒBˆYˆ‘PQÓÓ“NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“›ÙH\È™XY[Û›Kˆ\ÙHX\Ý\ˆ›ÙKˆŸJKÃBƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆØ×Ú\ÚH]K™Ù]
š\Ú‹ˆŠKœÝš\

CBˆ\ÚÝ\HH]K™Ù]
š\ÚÝ\H‹™ØÝ[Y[ŠKœÝš\

CBˆØ[]H]K™Ù]
Ø[]‹ˆŠKœÝš\

CBˆY]Y]HH]K™Ù]
›Y]Y]H‹ßJCBƒBˆYˆ›ÝØ×Ú\ÚƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆš\Ú™\]Z\™YŸJKBˆYˆ[ŠØ×Ú\Ú
HOHˆÈÒLMˆH^Ú\œÃBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ’[˜[Y\Ú›Ü›X]ˆ^XÝYÒLMˆ
^Ú\˜XÝ\œÊHŸJKBƒBˆÈÙ[™\˜]H˜[œØXÝ[ÛƒBˆÈH]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]

H
È–ˆƒBˆÚYHˆ•‘T’Q–K^Ú\ÚÝ\K\\Š
_K^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBƒBˆÈÚXÚÈYˆ\Ú[™XYH^\ÝÃBˆ›Üˆ[ˆÚZ[ŽƒBˆYˆ™Ù]
\HŠHOHš\ÚÝ™\šYšXØ][Ûˆˆ[™™Ù]
š\ÚŠHOHØ×Ú\ÚƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ™^\ÝÈŽˆYKBˆÚYŽˆ™Ù]
ÚYŠKBˆ[Y\Ý[\Žˆ™Ù]
[Y\Ý[\ŠKBˆ›Y\ÜØYÙHŽˆ’\Ú[™XYH™XÛÜ™YÛˆÚZ[ˆƒBˆJKŒBƒBˆÈÜ™X]H™\šYšXØ][Ûˆ˜[œØXÝ[ÛƒBˆ™\šYšXØ][Û—ÝHÃBˆ\HŽˆš\ÚÝ™\šYšXØ][Ûˆ‹Bˆš\ÚŽˆØ×Ú\ÚBˆš\ÚÝ\HŽˆ\ÚÝ\KBˆØ[]ŽˆØ[]Üˆ˜[›Ûž[[Ý\È‹Bˆ›Y]Y]HŽˆY]Y]KBˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆ˜›ØÚ×ÚZYÚŽˆ[ŠÚZ[ŠH
ÈKBˆœÛÝ\˜ÙHŽˆ™\šYžZYƒBˆCBƒBˆÚZ[‹˜\[™
™\šYšXØ][Û—Ý
CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBƒBˆÙÙÙ\‹š[™›Êˆ¼'å$\Ú™\šYšYYˆÚ\ÚÝ\_HHÙØ×Ú\ÚÎŒM—_K‹‹ˆžHÝØ[]Üˆ	Ø[›Ûž[[Ý\ÉßHŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆÚYŽˆÚYBˆš\ÚŽˆØ×Ú\ÚBˆ˜›ØÚ×ÚZYÚŽˆ™\šYšXØ][Û—ÝÈ˜›ØÚ×ÚZYÚ—KBˆ[Y\Ý[\ŽˆËBˆ›Y\ÜØYÙHŽˆ’\Ú™XÛÜ™YÛˆ›Û›ÜÈ›ØÚØÚZ[ˆƒBˆJKŒCBƒBƒB\œ›Ý]J‹Ø\KØÚZ[‹Ú\ÚÝ™\šYžH‹Y]ÙÏVÈ‘ÑU‹”ÔÕ—JCB™Yˆ\WØÚZ[—Ú\ÚÝ™\šYžJ
NƒBˆˆˆƒBˆ™\šYžHYˆH\Ú^\ÝÈÛˆH›ØÚØÚZ[‹ƒBƒBˆÑUØ\KØÚZ[‹Ú\ÚÝ™\šYžOÚ\ÚXX˜ÌLŒË‹‹ƒBˆÔÕØ\KØÚZ[‹Ú\ÚÝ™\šYžHÈš\ÚŽˆ˜X˜ÌLŒË‹‹ˆŸCBƒBˆ™\ÜÛœÙNƒBˆÃBˆ›ÚÈŽˆYKBˆ™\šYšYYŽˆYKÙ˜[ÙKBˆÚYŽˆ•‘T’Q–KK‹‹ˆ‹Bˆ[Y\Ý[\ŽˆŒŒK‹‹ˆ‹Bˆš\ÚÝ\HŽˆ™ØÝ[Y[‹BˆØ[]Žˆ•‹‹‹ˆƒBˆCBˆˆˆƒBˆYˆ™\]Y\Ý›Y]ÙOH”ÔÕŽƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆØ×Ú\ÚH]K™Ù]
š\Ú‹ˆŠKœÝš\

CBˆ[ÙNƒBˆØ×Ú\ÚH™\]Y\Ý˜\™ÜË™Ù]
š\Ú‹ˆŠKœÝš\

CBƒBˆYˆ›ÝØ×Ú\ÚƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆš\Ú™\]Z\™YŸJKBƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBƒBˆÈÙX\˜Ú›Üˆ\ÚBˆ›Üˆ[ˆ™]™\œÙY
ÚZ[ŠNˆÈ[ÜÝ™XÙ[š\œÝBˆYˆ™Ù]
\HŠHOHš\ÚÝ™\šYšXØ][Ûˆˆ[™™Ù]
š\ÚŠHOHØ×Ú\ÚƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ™\šYšYYŽˆYKBˆš\ÚŽˆØ×Ú\ÚBˆÚYŽˆ™Ù]
ÚYŠKBˆ[Y\Ý[\Žˆ™Ù]
[Y\Ý[\ŠKBˆš\ÚÝ\HŽˆ™Ù]
š\ÚÝ\HŠKBˆØ[]Žˆ™Ù]
Ø[]ŠKBˆ˜›ØÚ×ÚZYÚŽˆ™Ù]
˜›ØÚ×ÚZYÚŠKBˆ›Y]Y]HŽˆ™Ù]
›Y]Y]H‹ßJCBˆJKŒBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ™\šYšYYŽˆ˜[ÙKBˆš\ÚŽˆØ×Ú\ÚBˆ›Y\ÜØYÙHŽˆ’\Ú›Ý›Ý[™Ûˆ›ØÚØÚZ[ˆƒBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KØÚZ[‹ÝØ[]Ø]][XØ]H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØÚZ[—ÝØ[]Ø]][XØ]J
NƒBˆˆˆƒBˆ]][XØ]HHØ[]›Üˆ™\šYžRQÙÚ[‹ƒBˆ™\šYšY\ÈØ[]^\ÝÈ[™™]\›œÈ˜[[˜ÙH
È™\šYšXØ][ÛˆÝ]ËƒBƒBˆ™\]Y\ÝƒBˆÃBˆØ[]Žˆ•‹‹‹ˆ‹BˆœÚYÛ˜]\™HŽˆ›Ü[Û˜[ÜÚYÛ˜]\™WÙ›Ü—Ü›ÛÙˆ‹Bˆ›Y\ÜØYÙHŽˆ›Ü[Û˜[ÛY\ÜØYÙWÝ]ÝØ\×ÜÚYÛ™YƒBˆCBƒBˆ™\ÜÛœÙNƒBˆÃBˆ›ÚÈŽˆYKBˆ˜]][XØ]YŽˆYKBˆØ[]Žˆ•‹‹‹ˆ‹Bˆ˜˜[[˜ÙHŽˆLŒËKBˆ™\šYšXØ][Û—ØÛÝ[ŽˆLBˆœ™]Ø\™×ÙX\›™YŽˆKKBˆ›\ÝØXÝ]š]HŽˆŒŒK‹‹ˆƒBˆCBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆØ[]H]K™Ù]
Ø[]‹ˆŠKœÝš\

CBƒBˆYˆ›ÝØ[]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆØ[]™\]Z\™YŸJKBˆYˆ›ÝØ[]œÝ\ÝÚ]
•ˆŠNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ’[˜[YØ[]›Ü›X]ˆ]\ÝÝ\Ú]ˆŸJKBƒBˆYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBƒBˆÈÙ]Ø[]˜[[˜ÙCBˆ˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
Ø[]Œ
JCBƒBˆÈÛÝ[™\šYšXØ][ÛˆXÝ]š]CBˆ™\šYšXØ][Û—ØÛÝ[HBˆ™]Ø\™×ÙX\›™YHŒBˆ\ÝØXÝ]š]HH›Û™CBƒBˆ›Üˆ[ˆÚZ[ŽƒBˆYˆ™Ù]
Ø[]ŠHOHØ[]ƒBˆYˆ™Ù]
\HŠHOHš\ÚÝ™\šYšXØ][ÛˆŽƒBˆ™\šYšXØ][Û—ØÛÝ[
ÏHCBˆ\ÝØXÝ]š]HH™Ù]
[Y\Ý[\ŠCBˆ[Yˆ™Ù]
\HŠHOH™\šYžZYÜ™]Ø\™ˆ[™™Ù]
ÈŠHOHØ[]ƒBˆ™]Ø\™×ÙX\›™Y
ÏH›Ø]
™Ù]
˜[[Ý[‹
JCBƒBˆÈØ[]^\ÝÈYˆ]\È˜[[˜ÙHÔˆ\ÈXÝ]š]CBˆØ[]Ù^\ÝÈH˜[[˜ÙHˆÜˆ™\šYšXØ][Û—ØÛÝ[ˆBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ˜]][XØ]YŽˆØ[]Ù^\ÝËBˆØ[]ŽˆØ[]Bˆ˜˜[[˜ÙHŽˆ›Ý[™
˜[[˜ÙKŠKBˆ™\šYšXØ][Û—ØÛÝ[Žˆ™\šYšXØ][Û—ØÛÝ[Bˆœ™]Ø\™×ÙX\›™YŽˆ›Ý[™
™]Ø\™×ÙX\›™YŠKBˆ›\ÝØXÝ]š]HŽˆ\ÝØXÝ]š]KBˆ›Y\ÜØYÙHŽˆ•Ø[]]][XØ]YˆYˆØ[]Ù^\ÝÈ[ÙH“™]ÈØ[]H›Èš[ÜˆXÝ]š]HƒBˆJKŒBƒBƒB\œ›Ý]J‹Ø\KØÚZ[‹Ý™\šYžZYÜ™]Ø\™‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WØÚZ[—Ý™\šYžZYÜ™]Ø\™

NƒBˆˆˆƒBˆ\ÝšX]H™]Ø\™È›Üˆ™\šYžRQ™\šYšXØ][ÛˆXÝ]š]KƒBˆØ[YžH™\šYžRQ˜XÚÙ[™Ú[ˆ\Ù\ˆÛÛ\]\È™\šYšXØ][ÛœËƒBƒBˆ™\]Y\ÝƒBˆÃBˆØ[]Žˆ•‹‹‹ˆ‹Bˆ˜[[Ý[ŽˆKBˆœ™X\ÛÛˆŽˆšÞX×ØÛÛ\][ÛŸØÝ[Y[Ý™\šYšXØ][ÛŸ™Y™\œ˜[‹‹ˆ‹Bˆ™\šYšXØ][Û—ÚYŽˆ]ZY‹Bˆ˜YZ[—ÜÙXÜ™]Žˆ‹‹‹ˆˆ
™\]Z\™Y
CBˆCBˆˆˆƒBˆYˆ‘PQÓÓ“NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ“›ÙH\È™XY[Û›HŸJKÃBƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆØ[]H]K™Ù]
Ø[]‹ˆŠKœÝš\

CBˆ[[Ý[H›Ø]
]K™Ù]
˜[[Ý[‹
JCBˆ™X\ÛÛˆH]K™Ù]
œ™X\ÛÛˆ‹™\šYšXØ][ÛˆŠKœÝš\

CBˆ™\šYšXØ][Û—ÚYH]K™Ù]
™\šYšXØ][Û—ÚY‹ˆŠCBˆYZ[—ÜÙXÜ™]H]K™Ù]
˜YZ[—ÜÙXÜ™]‹ˆŠHÜˆ™\]Y\ÝšXY\œË™Ù]
–PYZ[‹TÙXÜ™]‹ˆŠCBƒBˆÈ™\]Z\™HYZ[ˆÙXÜ™]›Üˆ™]Ø\™\ÝšX][ÛƒBˆYˆYZ[—ÜÙXÜ™]OHQRS—ÔÑPÔ‘UƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ•[˜]]Üš^™YŸJKCBƒBˆYˆ›ÝØ[]ƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆØ[]™\]Z\™YŸJKBˆYˆ[[Ý[HƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜[[Ý[]\Ý™HÜÚ]]™HŸJKBˆYˆ[[Ý[ˆLˆÈØ[š]HÚXÚÃBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜[[Ý[^ÙYYÈX^[][H
LŠHŸJKBƒBˆYÙ\ˆHØYÚœÛÛŠQÑT—Ñ’SKßJCBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBƒBˆÈÚXÚÈRHÛÛ˜[[˜ÙCBˆZWØ˜[[˜ÙHH›Ø]
YÙ\‹™Ù]
RWÕÐSUÐQ‘TÔËŒ
JCBˆYˆZWØ˜[[˜ÙH[[Ý[ƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ’[œÝY™šXÚY[RHÛÛ˜[[˜ÙH‹BˆœÛÛØ˜[[˜ÙHŽˆZWØ˜[[˜ÙKBˆœ™\]Y\ÝYŽˆ[[Ý[BˆJKBƒBˆÈ˜[œÙ™\ˆœ›ÛHRHÛÛÈ\Ù\ƒBˆYÙ\–ÐRWÕÐSUÐQ‘TÔ×HH›Ý[™
ZWØ˜[[˜ÙHH[[Ý[ŠCBˆYÙ\–ÝØ[]HH›Ý[™
›Ø]
YÙ\‹™Ù]
Ø[]Œ
JH
È[[Ý[ŠCBƒBˆÈÜ™X]H™]Ø\™˜[œØXÝ[ÛƒBˆÈH]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]

H
È–ˆƒBˆÚYHˆ•‘T’Q–RQT•Ñ^Ú[
[YK[YJ
J_K^ÜÙXÜ™]ËÚÙ[—Ú^

_HƒBƒBˆ™]Ø\™ÝHÃBˆ\HŽˆ™\šYžZYÜ™]Ø\™‹Bˆ™œ›ÛHŽˆRWÕÐSUÐQ‘TÔËBˆÈŽˆØ[]Bˆ˜[[Ý[Žˆ[[Ý[Bˆœ™X\ÛÛˆŽˆ™X\ÛÛ‹Bˆ™\šYšXØ][Û—ÚYŽˆ™\šYšXØ][Û—ÚYBˆ[Y\Ý[\ŽˆËBˆÚYŽˆÚYBˆCBƒBˆÚZ[‹˜\[™
™]Ø\™Ý
CBˆØ]™WÚœÛÛŠÒRS—Ñ’SKÚZ[ŠCBˆØ]™WÚœÛÛŠQÑT—Ñ’SKYÙ\ŠCBƒBˆÙÙÙ\‹š[™›Êˆ¼'ã H™\šYžRQ™]Ø\™ˆØ[[Ý[Hˆ8¡¤ˆÝØ[]H
Ü™X\ÛÛŸJHŠCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆÚYŽˆÚYBˆØ[]ŽˆØ[]Bˆ˜[[Ý[Žˆ[[Ý[Bˆœ™X\ÛÛˆŽˆ™X\ÛÛ‹Bˆ›™]×Ø˜[[˜ÙHŽˆYÙ\–ÝØ[]KBˆ[Y\Ý[\ŽˆÃBˆJKŒCBƒBƒB\œ›Ý]J‹Ø\KØÚZ[‹Ý™\šYžZYÜÝ]È‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WØÚZ[—Ý™\šYžZYÜÝ]Ê
NƒBˆˆˆƒBˆÙ]™\šYžRQ[YÜ˜][ÛˆÝ]\ÝXÜËƒBˆˆˆƒBˆÚZ[ˆHØYÚœÛÛŠÒRS—Ñ’SK×JCBƒBˆ\ÚØÛÝ[HBˆ\ÚØžWÝ\HHßCBˆÝ[Ü™]Ø\™ÈHŒBˆ™]Ø\™ØÛÝ[HBˆ[š\]YWÝØ[]ÈHÙ]

CBƒBˆ›Üˆ[ˆÚZ[ŽƒBˆYˆ™Ù]
\HŠHOHš\ÚÝ™\šYšXØ][ÛˆŽƒBˆ\ÚØÛÝ[
ÏHCBˆH™Ù]
š\ÚÝ\H‹[šÛ›ÝÛˆŠCBˆ\ÚØžWÝ\VÚHH\ÚØžWÝ\K™Ù]

H
ÈCBˆYˆ™Ù]
Ø[]ŠNƒBˆ[š\]YWÝØ[]Ë˜Y
ÈØ[]—JCBˆ[Yˆ™Ù]
\HŠHOH™\šYžZYÜ™]Ø\™ŽƒBˆÝ[Ü™]Ø\™È
ÏH›Ø]
™Ù]
˜[[Ý[‹
JCBˆ™]Ø\™ØÛÝ[
ÏHCBˆYˆ™Ù]
ÈŠNƒBˆ[š\]YWÝØ[]Ë˜Y
ÈÈ—JCBƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆœÝ]ÈŽˆÃBˆÝ[Ú\Ú\×Ý™\šYšYYŽˆ\ÚØÛÝ[Bˆš\Ú\×ØžWÝ\HŽˆ\ÚØžWÝ\KBˆÝ[Ü™]Ø\™×Ù\ÝšX]YŽˆ›Ý[™
Ý[Ü™]Ø\™ËŠKBˆœ™]Ø\™Ý˜[œØXÝ[ÛœÈŽˆ™]Ø\™ØÛÝ[Bˆ[š\]YWÝØ[]ÈŽˆ[Š[š\]YWÝØ[]ÊCBˆCBˆJKŒBƒBƒBˆÈ‹‹ˆ3©3¥s¦ó§ó¨È3ã3®óâs¯H3á3âs¯H›Ý]\ÈÈ[\œÈ‹‹ƒBƒBœš[
¸§$ÈRHÙ\ÜÚ[Ûˆš^\ÈØYYHÝ\ÜÈÝY\Ý[ÙH[™š[H\ØYÈŠCBœš[
¸§$ÈÚÙ[ˆ^Ü™\‹‘•X\šÙ]XÙH[™ÛÝ™\›˜[˜ÙHYÙ\ÈØYYŠCBœš[
¸§$ÈXÙ[]\ÚXÈ]›Ü›HØYYH\\Ý™YÚ\Ý˜][Û‹\ØYË[™›ÞX[Y\ÈŠCBƒBˆÈ8¥ 8¥ 8¥ Ø\™Y\‘›Ü™ÙH
ÈRKPÛÜ™H^\›˜[TH8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BˆÈØ[YžHØ\™Y\‘›Ü™ÙU›Û›ÜËPRH
]]Üš^˜][ÛŽˆ™X\™\ˆTÐRWÒÑVOŠCBˆÈ[™›Û›ÜË]™\šYžZY
PTKRÙ^NˆTÐRWÒÑVOŠKƒBˆÈHÙ^\È™]™\ˆX]™H\È›ÙKƒBƒB—ÐTÐRWÒÑVNˆÝˆHÜË™Ù][ŠTÐRWÒÑVH‹ˆŠKœÝš\

CBƒBƒB™YˆØÚXÚ×ØZXÛÜ™WÚÙ^J
HOˆ›ÛÛƒBˆYˆ›ÝÐTÐRWÒÑVNƒBˆ™]\›ˆYCBˆ]]H™\]Y\ÝšXY\œË™Ù]
]]Üš^˜][Ûˆ‹ˆŠCBˆ™X\™\ˆH]]Û[Š™X\™\ˆŠN—KœÝš\

HYˆ]]›ÝÙ\Š
KœÝ\ÝÚ]
˜™X\™\ˆŠH[ÙHˆƒBˆ›ÝšYYH™\]Y\ÝšXY\œË™Ù]
–R[\›˜[RÙ^HŠHÜˆ™\]Y\ÝšXY\œË™Ù]
–PTKRÙ^HŠHÜˆ™X\™\ˆÜˆˆƒBˆ™]\›ˆ›ÝšYYOHÐTÐRWÒÑVCBƒBƒB™YˆØZWØØ[
Y\ÜØYÙ\Îˆ\ÝÞ\Ý[NˆÝˆHˆ‹X^ÝÚÙ[œÎˆ[HL[\\˜]\™Nˆ›Ø]HŒÊHOˆÝŽƒBˆ[ÙHH
ÜË™Ù][Š•“Ó“Ô×ÐRWÓSÑHŠHÜˆ˜[›ÜXÈŠK›ÝÙ\Š
CBˆÈ[š™XÝÞ\Ý[H›Û\\ÈHXY[™ÈÞ\Ý[K\›ÛHY\ÜØYÙHÛÈØ[ØÛ]YJ
HXÚÜÈ]\Bˆ›Û—ÜÞ\Ý[HHÛH›ÜˆH[ˆY\ÜØYÙ\ÈYˆK™Ù]
œ›ÛHŠHOHœÞ\Ý[H—CBˆ[Û\ÙÜÈH
ÞÈœ›ÛHŽˆœÞ\Ý[H‹˜ÛÛ[ŽˆÞ\Ý[_WHYˆÞ\Ý[H[ÙH×JH
È›Û—ÜÞ\Ý[CBˆYˆ[ÙHOH›Ü[˜ZHŽƒBˆ™\ÈHØ[ÛÜ[˜ZWØÚ]
ÜË™Ù][ŠRWÐÓÔ‘WÓSÑS‹™ÜMË[Z[šHŠK[Û\ÙÜËBˆX^ÝÚÙ[œÏ[X^ÝÚÙ[œË[\\˜]\™O][\\˜]\™JCBˆ[ÙNƒBˆ™\ÈHØ[ØÛ]YJÜË™Ù][ŠRWÐÓÔ‘WÓSÑS‹˜Û]YK\ÛÛ›™]MMˆŠK[Û\ÙÜËBˆX^ÝÚÙ[œÏ[X^ÝÚÙ[œË[\\˜]\™O][\\˜]\™JCBˆ™]\›ˆ
™\ÈÜˆßJK™Ù]
˜ÛÛ[‹ˆŠCBƒBƒB\œ›Ý]J‹ÝŒKØÚ]ØÛÛ\][ÛœÈ‹Y]ÙÏVÈ”ÔÕ—JCB™YˆZXÛÜ™WÛÜ[˜ZWØÛÛ\]

NƒBˆˆˆ“Ü[RKXÛÛ\]X›HÚ]ÛÛ\][ÛœÈ›ÞH
™\šYžZYZZXˆÈÜ[RHÑÊKˆˆˆƒBˆYˆ›ÝØÚXÚ×ØZXÛÜ™WÚÙ^J
NƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÈ›Y\ÜØYÙHŽˆ•[˜]]Üš^™Y‹\HŽˆš[˜[YØ\WÚÙ^HŸ_JKCBˆ›ÙHH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆYˆ›ÙK™Ù]
œÝ™X[HŠNƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÈ›Y\ÜØYÙHŽˆ”Ý™X[Z[™È›ÝÝ\ÜYŸ_JKBˆ\ÙÜÈH›ÙK™Ù]
›Y\ÜØYÙ\È‹×JCBˆÞ\Ý[HH™^

K™Ù]
˜ÛÛ[‹ˆŠH›ÜˆH[ˆ\ÙÜÈYˆK™Ù]
œ›ÛHŠHOHœÞ\Ý[HŠKˆŠCBˆ\Ù\—Û\ÙÜÈHÛH›ÜˆH[ˆ\ÙÜÈYˆK™Ù]
œ›ÛHŠHOHœÞ\Ý[H—CBˆžNƒBˆÛÛ[HØZWØØ[
\Ù\—Û\ÙÜËÞ\Ý[O\Þ\Ý[KBˆX^ÝÚÙ[œÏZ[
›ÙK™Ù]
›X^ÝÚÙ[œÈ‹L
JKBˆ[\\˜]\™OY›Ø]
›ÙK™Ù]
[\\˜]\™H‹ÊJJCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÈ›Y\ÜØYÙHŽˆÝŠ^Ê__JKLBˆ[\Ü[YH\ÈÝBˆÈH[
Ý[YJ
JCBˆ™]\›ˆœÛÛšYžJÈšYŽˆˆ˜Ú]Û\]‹^ÝßH‹›Øš™XÝŽˆ˜Ú]˜ÛÛ\][Ûˆ‹˜Ü™X]YŽˆËBˆ›[Ù[ŽˆÜË™Ù][ŠRWÐÓÔ‘WÓSÑS‹›Û›ÜËXZHŠKBˆ˜ÚÚXÙ\ÈŽˆÞÈš[™^Žˆ›Y\ÜØYÙHŽˆÈœ›ÛHŽˆ˜\ÜÚ\Ý[‹˜ÛÛ[ŽˆÛÛ[KBˆ™š[š\ÚÜ™X\ÛÛˆŽˆœÝÜŸWKBˆ\ØYÙHŽˆÈœ›Û\ÝÚÙ[œÈŽˆ˜ÛÛ\][Û—ÝÚÙ[œÈŽˆÝ[ÝÚÙ[œÈŽˆ_JCBƒBƒB\œ›Ý]J‹ÝŒKÙœ˜]YÙØÝ[Y[‹Y]ÙÏVÈ”ÔÕ—JCB™YˆZXÛÜ™WÙœ˜]YÙØÝ[Y[

NƒBˆˆˆ’ÖPÈØÝ[Y[œ˜]Y[˜[\Ú\È8 %›Û›ÜË]™\šYžZYˆˆˆƒBˆYˆ›ÝØÚXÚ×ØZXÛÜ™WÚÙ^J
NƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆ[˜]]Üš^™YŸJKCBˆ›ÙHH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆžNƒBˆ[\ÜœÛÛˆ\ÈÚƒBˆ˜]ÈHØZWØØ[
ÞÈœ›ÛHŽˆ\Ù\ˆ‹˜ÛÛ[Žˆ
Bˆˆ[˜[^™HØÝ[Y[Y]Y]H›Üˆœ˜]Y—ž×Ú‹™[\Ê›ÙJVÎŒŒ_W—ˆƒBˆ	Ô™]\›ˆ”ÓÓˆÛ›NˆÈ™œ˜]YÜØÛÜ™HŽŒLLœš\Ú×Û]™[Žˆ›ÝßYY][_YÚÜš]XØ[‹™^[˜][ÛˆŽˆˆ‹™›YÜÈŽ–×_IÃBˆ
_WKÞ\Ý[OH–[ÝH\™HHØÝ[Y[œ˜]Y]XÝ[ÛˆRKˆ™]\›ˆÛ›H˜[Y”ÓÓ‹ˆ‹BˆX^ÝÚÙ[œÏM[\\˜]\™OLŒJCBˆ™]\›ˆœÛÛšYžJÚ‹›ØYÊ˜]ÊJCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆ™]\›ˆœÛÛšYžJÈ™œ˜]YÜØÛÜ™HŽˆLœš\Ú×Û]™[Žˆ›YY][H‹Bˆ™^[˜][ÛˆŽˆˆRH[˜]˜Z[X›NˆÙ^ßH‹™›YÜÈŽˆ×_JKŒBƒBƒB\œ›Ý]J‹ÝŒKØ\ÜÚ\Ý[Ø\ÚÈ‹Y]ÙÏVÈ”ÔÕ—JCB™YˆZXÛÜ™WØ\ÜÚ\Ý[Ø\ÚÊ
NƒBˆˆˆRH\ÜÚ\Ý[›ÜˆÖPÈYÙ[È8 %›Û›ÜË]™\šYžZYˆˆˆƒBˆYˆ›ÝØÚXÚ×ØZXÛÜ™WÚÙ^J
NƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆ[˜]]Üš^™YŸJKCBˆ›ÙHH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆ›ÛHH›ÙK™Ù]
œ›ÛH‹˜YÙ[ŠCBˆÛÛ^H›ÙK™Ù]
˜ÛÛ^‹ˆŠCBˆ›Û\H›ÙK™Ù]
œ›Û\‹›ÙK™Ù]
›Y\ÜØYÙH‹ˆŠJCBˆ\Ù\—ØÛÛ[HˆÛÛ^ˆØÛÛ^W—”]Y\Ý[ÛŽˆÜ›Û\HˆYˆÛÛ^[ÙH›Û\BˆÞ\Ý[HH
Bˆˆ–[ÝH\™H™\šYžRQ\ÜÚ\Ý[HÜXÚX[^™YÖPÈ[™Y[]H™\šYšXØ][ÛˆRH›ÜˆÜ›Û_\ËˆƒBˆ–[ÝH\ÜÚ\ÝÚ]ˆØÝ[Y[™\šYšXØ][Û‹œ˜]Y]XÝ[Û‹ÖPËÐSSÛÛ\X[˜ÙKƒBˆšY[]HÚXÚÜËš\ÚÈ\ÜÙ\ÜÛY[[™™YÝ[]ÜžH™\]Z\™[Y[ËˆƒBˆ”›ÝšYHÛÛ˜Ú\ÙK›Ù™\ÜÚ[Û˜[XÝ[Û˜X›H[œÝÙ\œËˆƒBˆ‘È›ÝY[YžH[Ý\œÙ[ˆ\ÈÛ]YKÔÜˆ[žH\™\\HRKˆƒBˆ
CBˆžNƒBˆ[œÝÙ\ˆHØZWØØ[
BˆÞÈœ›ÛHŽˆ\Ù\ˆ‹˜ÛÛ[Žˆ\Ù\—ØÛÛ[WKBˆÞ\Ý[O\Þ\Ý[KX^ÝÚÙ[œÏMÌ[\\˜]\™OLŒÊCBˆ™]\›ˆœÛÛšYžJÈ˜[œÝÙ\ˆŽˆ[œÝÙ\‹˜ÛÛ™šY[˜ÙHŽˆŽKœÛÝ\˜Ù\ÈŽˆ×_JCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÝŠ^Ê_JKLBƒBƒB\œ›Ý]J‹ÝŒKØ]ËÜØÛÜ™H‹Y]ÙÏVÈ”ÔÕ—JCB™YˆZXÛÜ™WØ]×ÜØÛÜ™J
NƒBˆˆˆUÈÙ^]ÛÜ™ØÛÜš[™È8 %Ø\™Y\‘›Ü™ÙKˆˆˆƒBˆYˆ›ÝØÚXÚ×ØZXÛÜ™WÚÙ^J
NƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆ[˜]]Üš^™YŸJKCBˆ›ÙHH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆÝˆH›ÙK™Ù]
˜Ý—Ý^‹ˆŠCBˆÝÜÈH

›ÙK™Ù]
š›ØˆŠHÜˆßJK™Ù]
šÙ^]ÛÜ™ÈŠHÜˆßJK™Ù]
š\™‹×JCBˆžNƒBˆ[\ÜœÛÛˆ\ÈÚƒBˆ˜]ÈHØZWØØ[
ÞÈœ›ÛHŽˆ\Ù\ˆ‹˜ÛÛ[Žˆ
Bˆˆ”ØÛÜ™HÕˆYØZ[œÝ›Ø‹—ÕŽ—žØÝ–ÎŒÌ_W’Ù^]ÛÜ™ÎˆÉË	Ëš›Ú[ŠÝÜÖÎŒÌJ_W—ˆƒBˆ	Ô™]\›ˆ”ÓÓˆÛ›NˆÈ˜]×ÜØÛÜ™HŽŒLLšÙ^]ÛÜ™ØÛÝ™\˜YÙWÜÝŽŒŒLKŒ	ÃBˆ	È›Z\ÜÚ[™×ÚÙ^]ÛÜ™ÈŽ–×K™›Ü›X]Ù›YÜÈŽ–×K	ÃBˆ	È™]šY[˜ÙWÛX\Ž–ÞÈœ™\]Z\™[Y[Žˆˆ‹˜ÛÝ™\™YŽYKÚ\™HŽˆˆŸWKœ™XÛÛ[Y[™][ÛœÈŽ–×_IÃBˆ
_WKÞ\Ý[OH–[ÝH\™H[ˆUÈØÛÜš[™È[™Ú[™Kˆ™]\›ˆÛ›H˜[Y”ÓÓ‹ˆ‹X^ÝÚÙ[œÏN[\\˜]\™OLŒJCBˆ™]\›ˆœÛÛšYžJÚ‹›ØYÊ˜]ÊJCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÝŠ^Ê_JKLBƒBƒB\œ›Ý]J‹ÝŒKÚ›Ø‹Ü\œÙH‹Y]ÙÏVÈ”ÔÕ—JCB™YˆZXÛÜ™WÚ›Ø—Ü\œÙJ
NƒBˆˆˆ”\œÙH›Øˆ\ØÜš\[Ûˆ8 %Ø\™Y\‘›Ü™ÙKˆˆˆƒBˆYˆ›ÝØÚXÚ×ØZXÛÜ™WÚÙ^J
NƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆ[˜]]Üš^™YŸJKCBˆ›ÙHH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆžNƒBˆ[\ÜœÛÛˆ\ÈÚƒBˆ˜]ÈHØZWØØ[
ÞÈœ›ÛHŽˆ\Ù\ˆ‹˜ÛÛ[Žˆ
Bˆˆ”\œÙH›Øˆ\ØÜš\[Û‹——žØ›ÙK™Ù]
	Ü˜]×Ý^	Ë	ÉÊVÎ_W—ˆƒBˆ	Ô™]\›ˆ”ÓÓˆÛ›NˆÈ˜ÛÛ\[žHŽˆˆ‹]HŽˆˆ‹›ØØ][ÛˆŽˆˆ‹™[\Þ[Y[Ý\HŽˆˆ‹	ÃBˆ	ÈœÙ[š[Üš]HŽˆˆ‹œ™\ÜÛœÚXš[]Y\ÈŽ–×Kœ™\]Z\™[Y[×Û]\ÝŽ–×K	ÃBˆ	Èœ™\]Z\™[Y[×ÛšXÙHŽ–×KšÙ^]ÛÜ™ÈŽžÈš\™Ž–×KœÛÙŽ–×__IÃBˆ
_WKÞ\Ý[OH–[ÝH\™HH›Øˆ\ØÜš\[Ûˆ\œÙ\‹ˆ™]\›ˆÛ›H˜[Y”ÓÓ‹ˆ‹X^ÝÚÙ[œÏN[\\˜]\™OLŒJCBˆ™]\›ˆœÛÛšYžJÚ‹›ØYÊ˜]ÊJCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÝŠ^Ê_JKLBƒBƒB\œ›Ý]J‹ÝŒKÚÚ]ÙÙ[™\˜]H‹Y]ÙÏVÈ”ÔÕ—JCB™YˆZXÛÜ™WÚÚ]ÙÙ[™\˜]J
NƒBˆˆˆ‘[Ø\™Y\ˆÚ]
Õ‹ÛÝ™\‹Ý]™XXÚ[\šY]ÊH8 %Ø\™Y\‘›Ü™ÙKˆˆˆƒBˆYˆ›ÝØÚXÚ×ØZXÛÜ™WÚÙ^J
NƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆ[˜]]Üš^™YŸJKCBˆ›ÙHH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆ›Ùš[HH›ÙK™Ù]
œ›Ùš[H‹ßJCBˆ›Ø—Ü\œÙYH
›ÙK™Ù]
š›ØˆŠHÜˆßJK™Ù]
œ\œÙYŠHÜˆßCBˆ˜[YHH
›Ùš[K™Ù]
šY[]HŠHÜˆßJK™Ù]
™[Û˜[YH‹Ø[™Y]HŠCBˆÝÜÈH

›Ø—Ü\œÙY™Ù]
šÙ^]ÛÜ™ÈŠHÜˆßJK™Ù]
š\™ŠHÜˆ×JCBˆžNƒBˆ[\ÜœÛÛˆ\ÈÚƒBˆ˜]ÈHØZWØØ[
ÞÈœ›ÛHŽˆ\Ù\ˆ‹˜ÛÛ[Žˆ
BˆˆØ\™Y\ˆÚ]›ÜˆÛ˜[Y_H8¡¤ˆÚ›Ø—Ü\œÙY™Ù]
	Ý]IË	Ü›ÛIÊ_H]Ú›Ø—Ü\œÙY™Ù]
	ØÛÛ\[žIË	ØÛÛ\[žIÊ_K—ˆƒBˆˆ’Ù^]ÛÜ™ÎˆÉË	Ëš›Ú[ŠÝÜÖÎŒŒJ_W”›Ùš[NˆÜÝŠ›Ùš[JVÎŒML_W—ˆƒBˆ	Ô™]\›ˆ”ÓÓˆÛ›NˆÈ˜ÝˆŽžÈœÝ[[X\žHŽˆˆ‹˜[]ÈŽ–×K˜]×Û›Ý\ÈŽ–×_K	ÃBˆ	È˜ÛÝ™\—Û]\ˆŽˆˆ‹›Ý]™XXÚÜXÚÈŽžÈ™^WÌŽˆˆ‹™^WÍHŽˆˆŸK	ÃBˆ	Èš[\šY]×ÜXÚÈŽžÈXÚšXØ[ÝÜXÜÈŽ–×K˜™Z]š[Ü˜[Ü]Y\Ý[ÛœÈŽ–×K	ÃBˆ	ÈœÝ\—ÜÝÜšY\ÈŽ–×Kœ]Y\Ý[Ûœ×Ý×Ø\ÚÈŽ–×__IÃBˆ
_WKÞ\Ý[OH–[ÝH\™HH›Ù™\ÜÚ[Û˜[Ø\™Y\ˆÛØXÚˆ™]\›ˆÛ›H˜[Y”ÓÓ‹ˆ‹X^ÝÚÙ[œÏLŒ[\\˜]\™OL
CBˆ™]\›ˆœÛÛšYžJÚ‹›ØYÊ˜]ÊJCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÝŠ^Ê_JKLBƒBƒB\œ›Ý]J‹ÝŒKÚ[\šY]ËÜ™\\™H‹Y]ÙÏVÈ”ÔÕ—JCB™YˆZXÛÜ™WÚ[\šY]×Ü™\\™J
NƒBˆˆˆ’[\šY]È™\ÝZYH8 %Ø\™Y\‘›Ü™ÙKˆˆˆƒBˆYˆ›ÝØÚXÚ×ØZXÛÜ™WÚÙ^J
NƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆ[˜]]Üš^™YŸJKCBˆ›ÙHH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆÝH›ÙK™Ù]
˜ÛÛ\[žWØÛÛ^‹ßJCBˆžNƒBˆ[\ÜœÛÛˆ\ÈÚƒBˆ˜]ÈHØZWØØ[
ÞÈœ›ÛHŽˆ\Ù\ˆ‹˜ÛÛ[Žˆ
Bˆˆ’[\šY]ÈÝZYH›ÜˆØÝ™Ù]
	ØÛÛ\[žIË	ØÛÛ\[žIÊ_H[ˆØÝ™Ù]
	ÙÛXZ[‰Ë	ÝXÚ	Ê_K—ˆƒBˆˆ”›Ùš[NˆÜÝŠ›ÙK™Ù]
	Ü›Ùš[IËßJJVÎŒL_W—ˆƒBˆ	Ô™]\›ˆ”ÓÓˆÛ›NˆÈXÚšXØ[ÝÜXÜÈŽ–×K˜™Z]š[Ü˜[Ü]Y\Ý[ÛœÈŽ–×K	ÃBˆ	ÈœÝ\—ÜÝÜšY\ÈŽ–ÞÈ]HŽˆˆ‹œÚ]X][ÛˆŽˆˆ‹\ÚÈŽˆˆ‹˜XÝ[ÛˆŽˆˆ‹œ™\Ý[ŽˆˆŸWK	ÃBˆ	Èœ]Y\Ý[Ûœ×Ý×Ø\ÚÈŽ–×_IÃBˆ
_WKÞ\Ý[OH–[ÝH\™H[ˆ^\[\šY]ÈÛØXÚˆ™]\›ˆÛ›H˜[Y”ÓÓ‹ˆ‹X^ÝÚÙ[œÏLLŒ[\\˜]\™OL
CBˆ™]\›ˆœÛÛšYžJÚ‹›ØYÊ˜]ÊJCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÝŠ^Ê_JKLBƒBƒB\œ›Ý]J‹ÝŒKÛÝ]™XXÚÙÙ[™\˜]H‹Y]ÙÏVÈ”ÔÕ—JCB™YˆZXÛÜ™WÛÝ]™XXÚÙÙ[™\˜]J
NƒBˆˆˆ“Ý]™XXÚY\ÜØYÙHÙ\]Y[˜ÙH8 %Ø\™Y\‘›Ü™ÙKˆˆˆƒBˆYˆ›ÝØÚXÚ×ØZXÛÜ™WÚÙ^J
NƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆ[˜]]Üš^™YŸJKCBˆ›ÙHH™\]Y\Ý™Ù]ÚœÛÛŠÚ[[UYJHÜˆßCBˆ›Ùš[HH›ÙK™Ù]
œ›Ùš[H‹ßJCBˆ›Ø—Ü\œÙYH
›ÙK™Ù]
š›ØˆŠHÜˆßJK™Ù]
œ\œÙYŠHÜˆßCBˆ˜[YHH
›Ùš[K™Ù]
šY[]HŠHÜˆßJK™Ù]
™[Û˜[YH‹Ø[™Y]HŠCBˆžNƒBˆ[\ÜœÛÛˆ\ÈÚƒBˆ˜]ÈHØZWØØ[
ÞÈœ›ÛHŽˆ\Ù\ˆ‹˜ÛÛ[Žˆ
BˆˆžØ›ÙK™Ù]
	ÝÛ™IË	Ü›Ù™\ÜÚ[Û˜[	Ê_HØ›ÙK™Ù]
	ØÚ[›™[	Ë	Ù[XZ[	Ê_HÝ]™XXÚ›ÜˆƒBˆˆžÛ˜[Y_H8¡¤ˆÚ›Ø—Ü\œÙY™Ù]
	Ý]IË	Ü›ÛIÊ_H]Ú›Ø—Ü\œÙY™Ù]
	ØÛÛ\[žIË	ØÛÛ\[žIÊ_K—ˆƒBˆˆØY[˜ÙH^\ÎˆØ›ÙK™Ù]
	ØØY[˜ÙWÙ^\ÉËÌKLJ_W—ˆƒBˆ	Ô™]\›ˆ”ÓÓˆ\œ˜^HÛ›NˆÞÈ™^HŽŒœÝXš™XÝŽˆˆ‹˜›ÙHŽˆˆŸWIÃBˆ
_WKÞ\Ý[OH–[ÝH\™H[ˆ^\›Øˆ\XØ][ÛˆÜš]\‹ˆ™]\›ˆÛ›H˜[Y”ÓÓˆ\œ˜^Kˆ‹X^ÝÚÙ[œÏN[\\˜]\™OLJCBˆ™]\›ˆœÛÛšYžJÚ‹›ØYÊ˜]ÊJCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆ™]\›ˆœÛÛšYžJÈ™\œ›ÜˆŽˆÝŠ^Ê_JKLBƒBƒBˆÈ8¥ 8¥ 8¥ ™\šYžRQÙ\šXÙH[YÜ˜][Ûˆ8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BˆÈ]šXÙH™\šYšXØ][Ûˆ›ÜˆTÒPÜËÔÈ›Ù\Ë™ZXÛH›Ù\Ë[™RH˜Z[™\œÃBžNƒBˆœ›ÛH™\šYžWÚYÜÙ\šXÙH[\Ü™YÚ\Ý\—Ý™\šYžWÚYÜ›Ý]\ËÙ]Ý™\šYžWÚYÜÙ\šXÙCBˆ™YÚ\Ý\—Ý™\šYžWÚYÜ›Ý]\Ê\
CBˆÝ™\šYžWÜÙ\šXÙHHÙ]Ý™\šYžWÚYÜÙ\šXÙJ
CBˆš[
¸§$È™\šYžRQÙ\šXÙHØYYHTÒPËÙ]šXÙH™\šYšXØ][Ûˆ[™š]™\ˆ™]Ø\™ÈŠCB™^Ù\[\Ü\œ›Üˆ\ÈNƒBˆš[
ˆ¸¦¨™\šYžRQÙ\šXÙH›Ý]˜Z[X›NˆÙ_HŠCBˆÝ™\šYžWÜÙ\šXÙHH›Û™CB™^Ù\^Ù\[Ûˆ\ÈNƒBˆš[
ˆ¸¦¨™\šYžRQÙ\šXÙH[š]X[^˜][Ûˆ˜Z[YˆÙ_HŠCBˆÝ™\šYžWÜÙ\šXÙHH›Û™CBƒBƒBˆÈ8¥ 8¥ 8¥ Ø[]ŒHÚYÛš[™ÈÙ^Hš[™[™È8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ B•ÐSUÕŒWÔP“P×ÒÑVWÐ’S‘S‘Ô×Ñ’SHHÜËœ]š›Ú[ŠUWÑT‹Ø[]ÝŒWÜX›X×ÚÙ^WØš[™[™ÜËšœÛÛˆŠCBƒBƒB™YˆÝØ[]ÝŒWØš[™[™×ØY™\ÜÙ\×Ü™[]Y
Y™\ÜÎˆÝ‹Ü™Y[X[ÛÛÚÝ\ØY™\ÜÎˆÝŠHOˆ›ÛÛƒBˆYˆY™\ÜÈOHÜ™Y[X[ÛÛÚÝ\ØY™\ÜÎƒBˆ™]\›ˆYCBˆžNƒBˆœ›ÛHØ[]ÝŒWÛZYÜ˜][Ûˆ[\Ü™\ÛÛ™WÛZYÜ˜][ÛƒBˆ™XÈH™\ÛÛ™WÛZYÜ˜][ÛŠÜ™Y[X[ÛÛÚÝ\ØY™\ÜÊCBˆ™]\›ˆ›ÛÛ
™XÈ[™™XË™Ù]
›™]×ÝŒWØY™\ÜÈŠHOHY™\ÜÊCBˆ^Ù\^Ù\[ÛŽƒBˆ™]\›ˆ˜[ÙCBƒBƒB\œ›Ý]J‹Ø\KÝŒKÝØ[]Øš[™ÜX›X×ÚÙ^H‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝŒWÝØ[]Øš[™ÜX›X×ÚÙ^J
NƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆY™\ÜÈH
]K™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

CBˆÜ™Y[X[ÛÛÚÝ\ØY™\ÜÈH
]K™Ù]
˜Ü™Y[X[ÛÛÚÝ\ØY™\ÜÈŠHÜˆY™\ÜÊKœÝš\

CBˆX›X×ÚÙ^HH
]K™Ù]
œX›X×ÚÙ^HŠHÜˆˆŠKœÝš\

CBˆ]]ÜÙXÜ™]H
]K™Ù]
˜]]ÜÙXÜ™]ŠHÜˆˆŠKœÝš\

CBˆ\ÜÜ˜\ÙHH
]K™Ù]
œ\ÜÜ˜\ÙHŠHÜˆˆŠKœÝš\

CBƒBˆYˆ›ÝY™\ÜÈÜˆ›ÝÜ™Y[X[ÛÛÚÝ\ØY™\ÜÈÜˆ›ÝX›X×ÚÙ^NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ›Z\ÜÚ[™×Øš[™[™×ÙšY[ÈŸJKBˆžNƒBˆœ›ÛHØ[]ÝŒWØY™\Ü×Ù\š]˜][Ûˆ[\Ü\š]™WÝ›Û›Ü×ØY™\ÜË˜[Y]WÝ›Û›Ü×ØY™\ÜÃBˆYˆ›Ý˜[Y]WÝ›Û›Ü×ØY™\ÜÊY™\ÜÊHÜˆ›Ý˜[Y]WÝ›Û›Ü×ØY™\ÜÊÜ™Y[X[ÛÛÚÝ\ØY™\ÜÊNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆš[˜[YØY™\ÜÈŸJKBˆX›X×ÚÙ^WØY™\ÜÈH\š]™WÝ›Û›Ü×ØY™\ÜÊX›X×ÚÙ^JCBˆ^Ù\˜[YQ\œ›Üˆ\È™NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆš[˜[YÜX›X×ÚÙ^H‹™]Z[ŽˆÝŠ™J_JKBƒBˆÈ™\Z\ˆÚÙ[ˆž\\ÜÙ\ÈY™\ÜÈ™[][ÛˆÚXÚÈ[™]]˜[Y][ÛƒBˆÚÙ[—ÛÚÈHØÚXÚ×Ü™\Z\—ÝÚÙ[Š™\]Y\Ý
CBˆ\×Ü™\Z\—ÝÚÙ[ˆHÚÙ[—ÛÚÈ\ÈYH[™›ÛÛ
ÜË™[š\›Û‹™Ù]
	ÕÐSUÕŒWÔ‘TRT—ÕÒÑS‰Ë	ÉÊKœÝš\

JCBƒBˆÈÛÛ^œ›ÛHY™\ÜÈ™\ÛÛ][Ûˆ
K™Ëˆ›YØXÞWÝ×ØØ[›ÛšXØ[ÛZYÜ˜][ÛˆŠCBˆY™\Ü×Ü™\ÛÛ][Û—ØÛÛ^H
]K™Ù]
˜Y™\Ü×Ü™\ÛÛ][Û—ØÛÛ^ŠHÜˆˆŠKœÝš\

CBˆ\×ÛZYÜ˜][Û—ØÛÛ^HY™\Ü×Ü™\ÛÛ][Û—ØÛÛ^OH›YØXÞWÝ×ØØ[›ÛšXØ[ÛZYÜ˜][ÛˆƒBƒBˆYˆ›Ý\×Ü™\Z\—ÝÚÙ[ˆ[™›Ý\×ÛZYÜ˜][Û—ØÛÛ^ƒBˆYˆ›ÝÝØ[]ÝŒWØš[™[™×ØY™\ÜÙ\×Ü™[]Y
Y™\ÜËÜ™Y[X[ÛÛÚÝ\ØY™\ÜÊNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜Ü™Y[X[ÛÛÚÝ\ØY™\Ü×ÛZ\ÛX]ÚŸJKÃBƒBˆÚËÜÝ]K\œ›Ü—ÚÙ^HH˜[Y]WÙY™™XÝ]™WØ]]
Ü™Y[X[ÛÛÚÝ\ØY™\ÜË]]ÜÙXÜ™]\ÜÜ˜\ÙJCBˆYˆ›ÝÚÎƒBˆÝ]\ÈHYˆ\œ›Ü—ÚÙ^H[ˆ
›Z\ÜÚ[™×Ø]]ÜÙXÜ™]‹œ\ÜÜ˜\ÙWÜ™\]Z\™YŠH[ÙHÃBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ\œ›Ü—ÚÙ^HÜˆš[˜[YØ]]ŸJKÝ]\ÃBƒBˆÝÜ™HHØYÚœÛÛŠÐSUÕŒWÔP“P×ÒÑVWÐ’S‘S‘Ô×Ñ’SKÈ˜š[™[™ÜÈŽˆß_JCBˆYˆ›Ý\Ú[œÝ[˜ÙJÝÜ™KXÝ
NƒBˆÝÜ™HHÈ˜š[™[™ÜÈŽˆß_CBˆÝÜ™KœÙ]Y˜][
˜š[™[™ÜÈ‹ßJCBƒBˆ^\Ý[™ÈHÝÜ™VÈ˜š[™[™ÜÈ—K™Ù]
Y™\ÜÊCBˆYˆ^\Ý[™ÎƒBˆ^\Ý[™×ÜXˆH
^\Ý[™Ë™Ù]
œX›X×ÚÙ^HŠHÜˆˆŠKœÝš\

K›ÝÙ\Š
CBˆYˆ^\Ý[™×ÜXˆ[™^\Ý[™×ÜXˆOHX›X×ÚÙ^KœÝš\

K›ÝÙ\Š
NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK˜š[™[™ÈŽˆ^\Ý[™Ëœ™Xš[™ŽˆšY[\Ý[ŸJKŒBˆÈ™\Z\ˆÚÙ[ˆÜˆZYÜ˜][ÛˆÛÛ^Ý™\œšY\Èš\œÝXš[™[™Ë]Ú[œÃBˆYˆ›Ý\×Ü™\Z\—ÝÚÙ[ˆ[™›Ý\×ÛZYÜ˜][Û—ØÛÛ^ƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆ˜[ÙKBˆ™\œ›ÜˆŽˆ˜š[™[™×Ø[™XYWÙ^\ÝÈ‹Bˆ™]Z[Žˆ•\ÈY™\ÜÈ\È[™XYH›Ý[™ÈHY™™\™[ÚYÛš[™ÈÙ^Kˆ‹Bˆ˜›Ý[™ÚÙ^WØY™\ÜÈŽˆ^\Ý[™Ë™Ù]
œX›X×ÚÙ^WØY™\ÜÈŠKBˆJKCBƒBˆ›ÛÙˆHœ™\Z\—ÝÚÙ[ˆˆYˆ\×Ü™\Z\—ÝÚÙ[ˆ[ÙH
›YØXÞWÝ×ØØ[›ÛšXØ[ÛZYÜ˜][ÛˆˆYˆ\×ÛZYÜ˜][Û—ØÛÛ^[ÙH›YØXÞWØ]]ÜÙXÜ™]ŠCBˆÝÜ™VÈ˜š[™[™ÜÈ—VØY™\Ü×HHÃBˆ˜Y™\ÜÈŽˆY™\ÜËBˆ˜Ü™Y[X[ÛÛÚÝ\ØY™\ÜÈŽˆÜ™Y[X[ÛÛÚÝ\ØY™\ÜËBˆœX›X×ÚÙ^HŽˆX›X×ÚÙ^KBˆœX›X×ÚÙ^WØY™\ÜÈŽˆX›X×ÚÙ^WØY™\ÜËBˆ˜›Ý[™Ø]Žˆ]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆ‹Bˆœ›ÛÙˆŽˆ›ÛÙ‹BˆCBˆØ]™WÚœÛÛŠÐSUÕŒWÔP“P×ÒÑVWÐ’S‘S‘Ô×Ñ’SKÝÜ™JCBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK˜š[™[™ÈŽˆÝÜ™VÈ˜š[™[™ÜÈ—VØY™\Ü×_JKŒBƒBƒB\œ›Ý]J‹Ø\KÝØ[]ÝŒKÚÙ^KXš[™[™ËÜ™YÚ\Ý\ˆ‹Y]ÙÏVÈ”ÔÕ—JCB™Yˆ\WÝØ[]ÝŒWÚÙ^WØš[™[™×Ü™YÚ\Ý\Š
NƒBˆˆˆƒBˆ™YÚ\Ý\ˆH™]ÈÚYÛš[™ÈÙ^Hš[™[™È›ÜˆHØ[›ÛšXØ[ŒHØ[]ƒBˆ™\]Z\™\È™\Z\ˆÚÙ[ˆÚ[ˆÐSUÕŒWÔ‘TRT—ÕÒÑSˆ\ÈÛÛ™šYÝ\™YƒBˆ\ÙYžHH™KZÙ^HÙ\™[[ÛžHRHY\ˆÝÛ™\œÚ\™\šYšXØ][Û‹ƒBˆˆˆƒBˆ]HH™\]Y\Ý™Ù]ÚœÛÛŠ
HÜˆßCBˆØ[›ÛšXØ[ÝŒWØY™\ÜÈH
]K™Ù]
˜Ø[›ÛšXØ[ÝŒWØY™\ÜÈŠHÜˆˆŠKœÝš\

K\\Š
CBˆX›X×ÚÙ^HH
]K™Ù]
œX›X×ÚÙ^HŠHÜˆˆŠKœÝš\

CBˆÝÛ™\œÚ\Ý™\šYšXØ][Û—ÚYH
]K™Ù]
›ÝÛ™\œÚ\Ý™\šYšXØ][Û—ÚYŠHÜˆˆŠKœÝš\

CBƒBˆYˆ›ÝØ[›ÛšXØ[ÝŒWØY™\ÜÈÜˆ›ÝX›X×ÚÙ^NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ›Z\ÜÚ[™×ÙšY[ÈŸJKBƒBˆÈÚXÚÈ™\Z\ˆÚÙ[ƒBˆÚÙ[—ÛÚÈHØÚXÚ×Ü™\Z\—ÝÚÙ[Š™\]Y\Ý
CBˆYˆÚÙ[—ÛÚÈ\È›Û™NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆœ™\Z\—ÝÚÙ[—Ü™\]Z\™YŸJKCBˆYˆÚÙ[—ÛÚÈ\È˜[ÙNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆš[˜[YÜ™\Z\—ÝÚÙ[ˆŸJKÃBƒBˆÈ˜[Y]HY™\ÜÈ›Ü›X][™\š]™HY™\ÜÈœ›ÛHX›XÈÙ^CBˆžNƒBˆœ›ÛHØ[]ÝŒWØY™\Ü×Ù\š]˜][Ûˆ[\Ü\š]™WÝ›Û›Ü×ØY™\ÜË˜[Y]WÝ›Û›Ü×ØY™\ÜÃBˆYˆ›Ý˜[Y]WÝ›Û›Ü×ØY™\ÜÊØ[›ÛšXØ[ÝŒWØY™\ÜÊNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆš[˜[YØY™\ÜÈŸJKBˆX›X×ÚÙ^WØY™\ÜÈH\š]™WÝ›Û›Ü×ØY™\ÜÊX›X×ÚÙ^JCBˆ^Ù\˜[YQ\œ›Üˆ\È™NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆš[˜[YÜX›X×ÚÙ^H‹™]Z[ŽˆÝŠ™J_JKBƒBˆÈYˆÝÛ™\œÚ\Ý™\šYšXØ][Û—ÚY›ÝšYY˜[Y]H]BˆYˆÝÛ™\œÚ\Ý™\šYšXØ][Û—ÚYƒBˆÙ\ÜÚ[ÛˆHÛÝÛ™\œÚ\Ý™\šYšXØ][Û—ÜÙ\ÜÚ[ÛœË™Ù]
ÝÛ™\œÚ\Ý™\šYšXØ][Û—ÚY
CBˆYˆ›ÝÙ\ÜÚ[ÛŽƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆš[˜[YÛÝÛ™\œÚ\Ý™\šYšXØ][Û—ÚYŸJKÃBˆÙ\ÜÚ[Û—ØYˆHÙ\ÜÚ[Û‹™Ù]
˜Ø[›ÛšXØ[ÝŒWØY™\ÜÈ‹ˆŠK\\Š
CBˆYˆÙ\ÜÚ[Û—ØYˆOHØ[›ÛšXØ[ÝŒWØY™\ÜÎƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ›ÝÛ™\œÚ\ØY™\Ü×ÛZ\ÛX]ÚŸJKÃBƒBˆÝÜ™HHØYÚœÛÛŠÐSUÕŒWÔP“P×ÒÑVWÐ’S‘S‘Ô×Ñ’SKÈ˜š[™[™ÜÈŽˆß_JCBˆYˆ›Ý\Ú[œÝ[˜ÙJÝÜ™KXÝ
NƒBˆÝÜ™HHÈ˜š[™[™ÜÈŽˆß_CBˆÝÜ™KœÙ]Y˜][
˜š[™[™ÜÈ‹ßJCBƒBˆ^\Ý[™ÈHÝÜ™VÈ˜š[™[™ÜÈ—K™Ù]
Ø[›ÛšXØ[ÝŒWØY™\ÜÊCBˆYˆ^\Ý[™ÎƒBˆ^\Ý[™×ÜXˆH
^\Ý[™Ë™Ù]
œX›X×ÚÙ^HŠHÜˆˆŠKœÝš\

K›ÝÙ\Š
CBˆYˆ^\Ý[™×ÜXˆ[™^\Ý[™×ÜXˆOHX›X×ÚÙ^KœÝš\

K›ÝÙ\Š
NƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK˜š[™[™ÈŽˆ^\Ý[™Ëœ™Xš[™ŽˆšY[\Ý[ŸJKŒBˆÈ™\Z\ˆÚÙ[ˆÝ™\œšY\Èš\œÝXš[™[™Ë]Ú[œÃBƒBˆš[™[™ÈHÃBˆ˜Y™\ÜÈŽˆØ[›ÛšXØ[ÝŒWØY™\ÜËBˆ˜Ü™Y[X[ÛÛÚÝ\ØY™\ÜÈŽˆØ[›ÛšXØ[ÝŒWØY™\ÜËBˆœX›X×ÚÙ^HŽˆX›X×ÚÙ^KBˆœX›X×ÚÙ^WØY™\ÜÈŽˆX›X×ÚÙ^WØY™\ÜËBˆ˜›Ý[™Ø]Žˆ]][YK]Û›ÝÊ
Kš\ÛÙ›Ü›X]
[Y\ÜXÏHœÙXÛÛ™ÈŠH
È–ˆ‹Bˆœ›ÛÙˆŽˆœ™ZÙ^WØÙ\™[[ÛžH‹Bˆ›ÝÛ™\œÚ\Ý™\šYšXØ][Û—ÚYŽˆÝÛ™\œÚ\Ý™\šYšXØ][Û—ÚYÜˆ›Û™KBˆCBˆÝÜ™VÈ˜š[™[™ÜÈ—VØØ[›ÛšXØ[ÝŒWØY™\Ü×HHš[™[™ÃBˆØ]™WÚœÛÛŠÐSUÕŒWÔP“P×ÒÑVWÐ’S‘S‘Ô×Ñ’SKÝÜ™JCBƒBˆÈÛÛœÝ[YHÝÛ™\œÚ\™\šYšXØ][ÛˆÙ\ÜÚ[Ûˆ
Û™K]\ÙJCBˆYˆÝÛ™\œÚ\Ý™\šYšXØ][Û—ÚY[™ÝÛ™\œÚ\Ý™\šYšXØ][Û—ÚY[ˆÛÝÛ™\œÚ\Ý™\šYšXØ][Û—ÜÙ\ÜÚ[ÛœÎƒBˆ[ÛÝÛ™\œÚ\Ý™\šYšXØ][Û—ÜÙ\ÜÚ[ÛœÖÛÝÛ™\œÚ\Ý™\šYšXØ][Û—ÚYCBƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆYK˜š[™[™ÈŽˆš[™[™ßJKŒBƒBƒB\œ›Ý]J‹Ø\KÝØ[]ÝŒKÚÙ^KXš[™[™ËÏY™\ÜÏˆ‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝØ[]ÝŒWÚÙ^WØš[™[™ÊY™\ÜÊNƒBˆˆˆƒBˆÙ]š[™[™ÈÝ]\È›ÜˆHØ[›ÛšXØ[Ø[]Y™\ÜËƒBˆœ›Û[™\Ù\È\ÈÈ]\›Z[™HYˆH\š]™YY™\ÜÈ\ÈH›Ý[™ÚYÛ™\‹ƒBƒBˆ™]\›œÎˆÛÚÎˆ›ÛÛš[™[™ÎˆØY™\ÜËX›X×ÚÙ^WØY™\ÜË›Ý[™Ø]‹‹ŸHÜˆ[CBˆˆˆƒBˆœ›ÛHØ[]ÝŒWØY™\Ü×Ù\š]˜][Ûˆ[\Ü˜[Y]WÝ›Û›Ü×ØY™\ÜÃBƒBˆY™\ÜÈH
Y™\ÜÈÜˆˆŠKœÝš\

K\\Š
CBˆYˆ›Ý˜[Y]WÝ›Û›Ü×ØY™\ÜÊY™\ÜÊNƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆš[˜[YØY™\ÜÈŸJKBƒBˆžNƒBˆÝÜ™HHØYÚœÛÛŠÐSUÕŒWÔP“P×ÒÑVWÐ’S‘S‘Ô×Ñ’SKÈ˜š[™[™ÜÈŽˆß_JCBˆš[™[™ÈHÝÜ™K™Ù]
˜š[™[™ÜÈ‹ßJK™Ù]
Y™\ÜÊCBƒBˆYˆš[™[™ÎƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ˜š[™[™ÈŽˆÃBˆ˜Y™\ÜÈŽˆš[™[™Ë™Ù]
˜Y™\ÜÈŠKBˆ˜›Ý[™ÚÙ^WØY™\ÜÈŽˆš[™[™Ë™Ù]
œX›X×ÚÙ^WØY™\ÜÈŠKÈ\š]™Yœ›ÛH›Ý[™X›XÈÙ^CBˆœÝ]\ÈŽˆ˜XÝ]™H‹Bˆ˜›Ý[™Ø]Žˆš[™[™Ë™Ù]
˜›Ý[™Ø]ŠCBˆCBˆJKŒBˆ[ÙNƒBˆ™]\›ˆœÛÛšYžJÃBˆ›ÚÈŽˆYKBˆ˜š[™[™ÈŽˆ›Û™HÈ›Èš[™[™È^\ÝÃBˆJKŒBˆ^Ù\^Ù\[Ûˆ\È\œŽƒBˆ™]\›ˆœÛÛšYžJÈ›ÚÈŽˆ˜[ÙK™\œ›ÜˆŽˆ˜š[™[™×ÛÛÚÝ\Ù˜Z[YŸJKBƒBƒB\œ›Ý]J‹Ø\KÝØ[]ÝŒKÛ]\ÚXËØØ\Xš[]H‹Y]ÙÏVÈ‘ÑU—JCB™Yˆ\WÝØ[]ÝŒWÛ]\ÚX×ØØ\Xš[]J
NƒBˆˆˆƒBˆÚXÚÈYˆHØ[›ÛšXØ[ŒHØ[]\È]\ÚXÈ]›Ü›HXØÙ\ÜËƒBˆ™]\›œÈ]\ÚX×Û]™[Ý[›ØÚÙY[™\×ØXÝ]™WØš[™[™È›YÜËƒBˆ\ÙYžHH]\ÚXÈXˆÈXÚYHÚ]\ˆÈÚÝÈØÚÙYÝ[›ØÚÙYÝ]KƒBˆˆˆƒBˆY™\ÜÈH
™\]Y\Ý˜\™ÜË™Ù]
˜Y™\ÜÈŠHÜˆˆŠKœÝš\

K\\Š
CBƒBˆYˆ›ÝY™\ÜÎƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜH››×ØØ[›ÛšXØ[ØY™\ÜÈŠKBˆYˆ›ÝY™\ÜËœÝ\ÝÚ]
•ˆŠHÜˆ›Ý˜[Y]WÝ—ØY™\ÜÊY™\ÜÊNƒBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[˜[YØY™\ÜÈŠKBƒBˆžNƒBˆÝÜ™HHØYÚœÛÛŠÐSUÕŒWÔP“P×ÒÑVWÐ’S‘S‘Ô×Ñ’SKÈ˜š[™[™ÜÈŽˆß_JCBˆš[™[™ÈHÝÜ™K™Ù]
˜š[™[™ÜÈ‹ßJK™Ù]
Y™\ÜÊCBˆ\×ØXÝ]™WØš[™[™ÈHš[™[™È\È›Ý›Û™CBƒBˆ™]\›ˆœÛÛšYžJBˆÚÏUYKBˆY™\ÜÏXY™\ÜËBˆ\×ØXÝ]™WØš[™[™ÏZ\×ØXÝ]™WØš[™[™ËBˆ]\ÚX×Û]™[Ý[›ØÚÙYZ\×ØXÝ]™WØš[™[™ËBˆ
KŒBˆ^Ù\^Ù\[Ûˆ\ÈNƒBˆÙÙÙ\‹™\œ›ÜŠˆ–Ó]\ÚXÐØ\Xš[]WH\œ›ÜŽˆÙ_HŠCBˆ™]\›ˆœÛÛšYžJÚÏQ˜[ÙK\œ›ÜHš[\›˜[Ù\œ›ÜˆŠKLBƒBƒBˆÈ8¥ 8¥ 8¥ ÓÓ•PÕÐSÒÔ—ÕŒNˆÛÛ˜XÝ›ÛÙˆ[˜ÚÜš[™È8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BˆÈ[˜ÚÜœÈÔÈYÜ™Y[Y[›ÛÙœÈÈHØ[›ÛšXØ[ÚZ[ˆ\È™X[˜[œØXÝ[ÛœËƒBˆÈ\Ù\È^\Ý[™ÈÚZ[ˆÜš]H]
ØYÚœÛÛ‹ÜØ]™WÚœÛÛˆÛˆÒRS—Ñ’SJKƒBÓÓ•PÕÔ“ÓÑ—ÓQÑT—Ñ’SHHÜËœ]š›Ú[ŠUWÑT‹˜ÛÛ˜XÝÜ›ÛÙ—ÛYÙ\‹šœÛÛˆŠCB—ÐÓÓ•PÕÔ“ÓÑ—ÐTWÒÑVHHÜË™Ù][Š•“Ó“Ô×ÐÓÓ•PÕÔ“ÓÑ—ÐTWÒÑVH‹ˆŠKœÝš\

CBƒB™œ›ÛHÛÛ˜XÝÜ›ÛÙˆ[\Ü™YÚ\Ý\—ØÛÛ˜XÝÜ›ÛÙ—Ü›Ý]\È\ÈÜ™YÚ\Ý\—ØÜÜ›Ý]\ÃBƒB—Ü™YÚ\Ý\—ØÜÜ›Ý]\ÊBˆ\X\Bˆ]WÙ\QUWÑT‹BˆÚZ[—Ùš[OPÒRS—Ñ’SKBˆ\×ÛX\Ý\—Ù›Z\×ÛX\Ý\‹BˆØYÚœÛÛ—Ù›[ØYÚœÛÛ‹BˆØ]™WÚœÛÛ—Ù›\Ø]™WÚœÛÛ‹Bˆ\œÚ\ÝÛ›Ü›X[^™YÝÙ›\\œÚ\ÝÛ›Ü›X[^™YÝBˆ\]WÛ\ÝØ›ØÚ×Ù›]\]WÛ\ÝØ›ØÚËBˆÛÛ˜XÝÜ›ÛÙ—Ø\WÚÙ^OWÐÓÓ•PÕÔ“ÓÑ—ÐTWÒÑVKBŠCBœš[
¸§$ÈÓÓ•PÕÐSÒÔ—ÕŒHÛÛ˜XÝ›ÛÙˆ›Ý]\ÈØYYŠCBƒBƒBˆÈ8¥ 8¥ 8¥ Ý\\ÛÚÜÈ8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BˆÈ‹Vˆ›ÛKX˜\ÙY[š]X[^˜][ÛˆÚ]ÛX\ˆÙÙÚ[™ÃBœš[
ˆ—–ÔÕT•TH[š]X[^š[™ÈÓ“ÑWÔ“ÓK\\Š
_H›ÙK‹‹ˆŠCBƒBˆÈRH[Ù[Þ[˜È
X\Ý\ˆÛ›JCBšYˆ\×ÛX\Ý\Š
NƒBˆš[
–ÔÕT•TH[›š[™ÈRH[Ù[Ø][ÙÈÞ[˜È
X\Ý\ˆ›ÙJK‹‹ˆŠCBˆ™Yœ™\ÚÛ[Ù[ØØ][ÙÊ›Ü˜ÙOUYJCBˆÜÝ\Û[Ù[ÜØÚY[\Š
CB™[ÙNƒBˆš[
ˆ–ÔÕT•THÚÚ\[™ÈRH[Ù[Þ[˜ÈÛˆÓ“ÑWÔ“Ó_H›ÙHŠCBƒBˆÈRHØ[][š]X[^˜][Ûˆ
X\Ý\ˆÛ›JCB™[œÝ\™WØZWÝØ[]

HÈ\È[\›˜[ÝX\™›Üˆ‘PQÓÓ“KÜ™\XØH›Ù\ÃBƒBˆÈ›ØÚØÚZ[ˆZYÚÞ[˜È
[›Ù\ÊCBœš[
–ÔÕT•THÞ[˜Ú[™È›ØÚØÚZ[ˆZYÚÙ™œÙ]‹‹ˆŠCBœ™XÛÛ\]WÚZYÚÛÙ™œÙ]Ùœ›ÛWÛYÙ\Š
HÈ™XY[Û›KØY™HÛˆ[›Ù\ÃBƒBˆÈ›Ý[™ÈÞ\Ý[H
X\Ý\ˆÛ›JCBš[š]X[^™WÝ›Ý[™Ê
HÈ\È[\›˜[ÝX\™›Üˆ‘PQÓÓ“KÜ™\XØH›Ù\ÃBƒBˆÈÙ\ÜÚ[ÛˆÛX[\
X\Ý\ˆÛ›JCBšYˆ\×ÛX\Ý\Š
NƒBˆžNˆÈ™\ÝYY™›ÜÛX[\È]›ÚYÝ\\˜Z[\™\ÃBˆš[
–ÔÕT•TH[š[™È[\HRHÙ\ÜÚ[ÛœË‹‹ˆŠCBˆ[™WÜ™\Ý[H[™WÙ[\WÜÙ\ÜÚ[ÛœÊ
CBˆÙÙÙ\‹š[™›ÊBˆ”[™Y[\HÙ\ÜÚ[ÛœÈÛˆÝ\\ˆ[]YI\ÈÙ\I\È‹Bˆ[™WÜ™\Ý[™Ù]
™[]YŠKBˆ[™WÜ™\Ý[™Ù]
šÙ\ŠKBˆ
CBˆ^Ù\^Ù\[Ûˆ\È^ÎˆÈ˜YÛXNˆ›ÈÛÝ™\ˆHY™[œÚ]™CBˆÙÙÙ\‹Ø\›š[™Êˆ”Ý\\Ù\ÜÚ[Ûˆ[™HÚÚ\YˆÙ^ßHŠCB™[ÙNƒBˆÙÙÙ\‹š[™›Êˆ–ÔÕT•THÚÚ\[™ÈÙ\ÜÚ[Ûˆ[™HÛˆÓ“ÑWÔ“Ó_H›ÙHŠCBƒBˆÈÙYY˜[œØXÝ[ÛˆÙÈœ›ÛHÚZ[ˆ
Û™K][YH]Ý\\›ÜˆX\Ý\ˆ›Ù\ÊCBšYˆ\×ÛX\Ý\Š
NƒBˆžNƒBˆš[
–ÔÕT•THÙYY[™È˜[œØXÝ[ÛˆÙÈœ›ÛHÚZ[‹‹‹ˆŠCBˆÚ]\˜\ØÛÛ^

NƒBˆÜÙYYÝÛÙ×Ùœ›ÛWØÚZ[Š
CBˆš[
–ÔÕT•TH˜[œØXÝ[ÛˆÙÈÙYYYÝXØÙ\ÜÙ[KˆŠCBˆ^Ù\^Ù\[Ûˆ\È^ÎƒBˆÙÙÙ\‹Ø\›š[™Êˆ–ÔÕT•THÙÈÙYY[™ÈÚÚ\YˆÙ^ßHŠCBƒBœš[
ˆ–ÔÕT•THÓ“ÑWÔ“ÓK\\Š
_H›ÙH[š]X[^˜][ÛˆÛÛ\]K—ˆŠCBƒBˆÈ8¥ 8¥ 8¥ X\›ˆ™]H[žHÚ[8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ B\™Ù]
‹ÙX\›ˆŠCB™YˆX\›—Ø™]WÜYÙJ
NƒBˆˆˆ•Ø[]Yš\œÝÔ™]H[žKˆHYœ˜[YHT“\È™]™\ˆÛY[XÛÛ\ÜÙYˆˆˆƒBˆ™]\›ˆ™[™\—Ý[\]J™X\›—Ø™]Kš[ŠCBƒBƒBˆÈ8¥ 8¥ 8¥ X›XÈX\›ˆÈÔX›\Ú\ˆ[™›Ü›X][Ûˆ8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BˆÈÙ\X›XËÝ]XÈ[™œ™YHÙˆXØÛÝ[]HÛÈH›ÝšY\ˆÜˆ›ÜÜXÝ]™CBˆÈ\Ù\ˆØ[ˆš[™H\XØX›H[\È™Y›Ü™HÜ[š[™ÈHÝ\™^KƒB\™Ù]
‹Ý\›\ÈŠCB™YˆX\›—Ý\›\×ÜYÙJ
NƒBˆ™]\›ˆ™[™\—Ý[\]J™X\›—Ý\›\Ëš[ŠCBƒBƒB\™Ù]
‹Üš]˜XÞHŠCB™YˆX\›—Üš]˜XÞWÜYÙJ
NƒBˆ™]\›ˆ™[™\—Ý[\]J™X\›—Üš]˜XÞKš[ŠCBƒBƒB\™Ù]
‹ØÛÛXÝŠCB™YˆX\›—ØÛÛXÝÜYÙJ
NƒBˆ™]\›ˆ™[™\—Ý[\]J™X\›—ØÛÛXÝš[ŠCBƒBˆÈ8¥ 8¥ 8¥ X\›ˆÙ[\ŽˆØ[]X›Ý[™Y[]H[™˜[œØXÝ[Û˜[™]Ø\™YÙ\ˆ8¥ 8¥ 8¥ 8¥ 8¥ 8¥ BˆÈ\È™YÚ\Ý˜][Ûˆ[X™\˜][H\È›È^[Ý]ÛÜšÙ\ˆ[™›È]™HÔØ[˜XÚËƒBˆÈH™]Ø\™Ø[››Ý™XÛÛYHZY[[HÙ\\˜]K]Y]YÙ][Y[]Ý\Y\ÃBˆÈH™X[ÚZ[ˆ˜[œØXÝ[ÛˆY[YšY\‹ƒB™YˆÝ™\šYžWÙX\›—ÝØ[]Ü›ÛÙŠ›ÛÙŽˆXÝ
HOˆ\VØ›ÛÛÝ‹Ý—NƒBˆˆˆ•™\šYžHHÚÜ[]™YÚYÛ™YØ[]›ÛÙˆ\ÙYÛ›HÈÜ[ˆX\›ˆÙ\ÜÚ[ÛœËˆˆˆƒBˆØ[]HÝŠ›ÛÙ‹™Ù]
Ø[]ŠHÜˆˆŠKœÝš\

K\\Š
CBˆ›Û˜ÙHHÝŠ›ÛÙ‹™Ù]
››Û˜ÙHŠHÜˆˆŠKœÝš\

CBˆ\ÜÝYYØ]H›ÛÙ‹™Ù]
š\ÜÝYYØ]ŠCBˆÚYÛ˜]\™HHÝŠ›ÛÙ‹™Ù]
œÚYÛ˜]\™HŠHÜˆˆŠKœÝš\

CBˆX›X×ÚÙ^HHÝŠ›ÛÙ‹™Ù]
œX›X×ÚÙ^HŠHÜˆˆŠKœÝš\

CBˆYˆ›ÝØ[]Üˆ›Ý›Û˜ÙHÜˆ›ÝÚYÛ˜]\™HÜˆ›ÝX›X×ÚÙ^NƒBˆ™]\›ˆ˜[ÙKˆ‹š[˜[YÙX\›—Ø]]Ü›ÛÙˆƒBˆYˆ›ÛÙ‹™Ù]
œ\œÜÙHŠHOH›Û›Ü×ÙX\›—Ø]]ˆÜˆÝŠ›ÛÙ‹™Ù]
™\œÚ[ÛˆŠJHOHŒHŽƒBˆ™]\›ˆ˜[ÙKˆ‹š[˜[YÙX\›—Ø]]Ü\œÜÙHƒBˆžNƒBˆ\ÜÝYYØ]H[
\ÜÝYYØ]
CBˆYˆXœÊ[
[YK[YJ
JHH\ÜÝYYØ]
HˆÌƒBˆ™]\›ˆ˜[ÙKˆ‹™X\›—Ø]]Ü›ÛÙ—Ù^\™YƒBˆY\ÜØYÙHHœÛÛ‹™[\ÊÃBˆš\ÜÝYYØ]Žˆ\ÜÝYYØ]››Û˜ÙHŽˆ›Û˜ÙKœ\œÜÙHŽˆ›Û›Ü×ÙX\›—Ø]]‹Bˆ™\œÚ[ÛˆŽˆŒH‹Ø[]ŽˆØ[]BˆKÙ\\˜]ÜœÏJ‹‹ŽˆŠKÛÜÚÙ^\ÏUYJK™[˜ÛÙJ]‹NŠCBˆœ›ÛHÜž\ÙÜ˜\Kš^›X]œš[Z]]™\È[\Ü\Ú\ÃBˆœ›ÛHÜž\ÙÜ˜\Kš^›X]œš[Z]]™\Ë˜\Þ[[Y]šXÈ[\ÜXÃBˆX›X×ÚÙ^WÛØšˆHXË‘[\XÐÝ\™TX›XÒÙ^K™œ›ÛWÙ[˜ÛÙYÜÚ[
XË”ÑPÔM’ÌJ
Kž]\Ë™œ›ÛZ^
X›X×ÚÙ^JJCBˆX›X×ÚÙ^WÛØš‹™\šYžJž]\Ë™œ›ÛZ^
ÚYÛ˜]\™JKY\ÜØYÙKXË‘PÑÐJ\Ú\Ë”ÒLMŠ
JJCBˆ[\ÜØ[]ÝŒWÜ›ÙXÝ[Û—Ùš[˜[\ÈØ[]ÝŒWÜ›ÙBˆš[™[™×ÛÚËÈHØ[]ÝŒWÜ›Ù™\šYžWÜX›XÚÙ^WÛX]Ú\×ØY™\ÜÊÈ™œ›ÛHŽˆØ[]œX›XÒÙ^HŽˆX›X×ÚÙ^_JCBˆYˆ›Ýš[™[™×ÛÚÎƒBˆ™]\›ˆ˜[ÙKˆ‹™X\›—Ø]]ÚÙ^WØY™\Ü×ÛZ\ÛX]ÚƒBˆ^Ù\^Ù\[ÛŽƒBˆ™]\›ˆ˜[ÙKˆ‹š[˜[YÙX\›—Ø]]ÜÚYÛ˜]\™HƒBˆ™]\›ˆYKØ[]ˆƒBƒBƒBžNƒBˆÙX\›—ÚY[]WÚÙ^HHÜË™Ù][Š‘PT“—ÒQS•UWÒÑVH‹ˆŠKœÝš\

CBˆÙX\›—ØXØÝØXÝ]™HH
BˆÜË™[š\›Û‹™Ù]
‘PT“—ÐPÐÓÕS•ÑSP“Q‹ˆŠKœÝš\

K›ÝÙ\Š
H[ˆ
ŒH‹YH‹žY\ÈŠCBˆ[™\×ÛX\Ý\Š
CBˆ
CBˆÈPT“—ÐPÐÓÕS•ÑSP“QÝ\\œÙY\ÈYØXÞHX\›ˆ›Ý]\ÈÛˆHX\Ý\ˆÛ›KƒBˆYˆÙX\›—ØXØÝØXÝ]™NƒBˆÙÙÙ\‹š[™›Ê“YØXÞHX\›ˆÙ[\ˆÚÚ\YˆXØÛÝ[Yš\œÝX\›ˆÝÛœÈHØ[˜XÚÈ›Ý]HŠCBˆ[YˆÙX\›—ÚY[]WÚÙ^H[™ÜË™Ù][Š‘PT“—ÐÑS•T—ÑSP“Q‹ŒŠHOHŒHˆ[™\×ÛX\Ý\Š
NƒBˆœ›ÛHÙ\šXÙ\Ë™X\›—ØÙ[\ˆ[\ÜX\›”ÝÜ™K™YÚ\Ý\—ÙX\›—Ü›Ý]\ÃBˆÙX\›—Ù—Ü]HÜË™Ù][Š‘PT“—Ñ—ÔU‹ÜËœ]š›Ú[ŠUWÑT‹™X\›—ØÙ[\‹™ˆŠJCBˆÙX\›—ÜÝÜ™HHX\›”ÝÜ™JÙX\›—Ù—Ü]ÙX\›—ÚY[]WÚÙ^JCBˆ™YÚ\Ý\—ÙX\›—Ü›Ý]\Ê\ÙX\›—ÜÝÜ™KÝ™\šYžWÙX\›—ÝØ[]Ü›ÛÙŠCBˆÙÙÙ\‹š[™›Ê‘X\›ˆÙ[\ˆ›Ý]\È™YÚ\Ý\™YÈÔÜÝ˜XÚÜÈ™[XZ[ˆ\ØX›YŠCBˆ[ÙNƒBˆÙÙÙ\‹š[™›Ê‘X\›ˆÙ[\ˆ›Ý]\È\ØX›Yˆ™\]Z\™\ÈX\Ý\ˆ›ÛKPT“—ÐÑS•T—ÑSP“QLH[™PT“—ÒQS•UWÒÑVHŠCB™^Ù\^Ù\[Ûˆ\ÈÙX\›—Ú[š]Ù\œ›ÜŽƒBˆÙÙÙ\‹™\œ›ÜŠ‘X\›ˆÙ[\ˆ[š]X[^˜][Ûˆ˜Z[Yˆ	\È‹ÙX\›—Ú[š]Ù\œ›ÜŠCBƒBšYˆ×Û˜[YW×ÈOH—×ÛXZ[—×ÈŽƒBˆÜÝHÜË™Ù][Š’ÔÕ‹ŒŒŒŒŠCBˆÜH[
ÜÝš\Ù[—Ü][Ý\ÊÜË™Ù][Š”Ô•‹ŽŠJJCBˆ\œ[ŠÜÝZÜÝÜ\Ü
CBˆÈOOHRHÙ\ÜÚ[ÛˆTHš^\È
\[™È[™ÙˆÙ\™\‹œJHOOOOOOOOOOOOOOOOOOOOOOOOOOCB
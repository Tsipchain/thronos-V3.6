"""Regression for empty replica read-through; no live endpoints or credentials."""
import ast
from pathlib import Path
from types import SimpleNamespace

from flask import Flask, Response, jsonify


ROOT = Path(__file__).resolve().parents[1]


def empty_replica_app():
    source_path = ROOT / "server.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    wanted = {"_replica_sync_pending", "_chain_ready", "forward_reads_to_leader", "api_replica_health"}
    nodes = [node for node in tree.body
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted]
    assert {node.name for node in nodes} == wanted

    app = Flask("pair-a-replica-read-proxy-test")
    upstream_calls = []

    def upstream_request(**kwargs):
        upstream_calls.append(kwargs)
        return SimpleNamespace(
            content=b'{"served_by":"master"}',
            status_code=200,
            headers={"Content-Type": "application/json"},
        )

    def load_json(_path, default):
        return default

    namespace = {
        "app": app,
        "request": __import__("flask").request,
        "jsonify": jsonify,
        "Response": Response,
        "requests": SimpleNamespace(request=upstream_request),
        "load_json": load_json,
        "CHAIN_FILE": "/unused/chain.json",
        "LAST_BLOCK_FILE": "/unused/last-block.json",
        "NODE_ROLE": "replica",
        "READ_ONLY": True,
        "SCHEDULER_ENABLED": False,
        "HEARTBEAT_ENABLED": False,
        "LEADER_URL": "https://master.example",
        "PRIMARY_PROXY": "https://fallback.example",
    }
    module = ast.Module(body=nodes, type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), str(source_path), "exec"), namespace)
    return app, upstream_calls


def test_empty_replica_api_read_is_forwarded_to_master():
    app, calls = empty_replica_app()
    response = app.test_client().get("/api/empty-chain-check?sample=1")

    assert response.status_code == 200
    assert response.get_json() == {"served_by": "master"}
    assert response.headers["X-Forwarded-To-Leader"] == "true"
    assert len(calls) == 1
    assert calls[0]["url"] == "https://master.example/api/empty-chain-check"
    assert calls[0]["params"].get("sample") == "1"


def test_replica_health_stays_local_and_reports_read_only_state():
    app, calls = empty_replica_app()
    response = app.test_client().get("/api/replica_health")

    assert response.status_code == 200
    body = response.get_json()
    assert body["node_role"] == "replica"
    assert body["read_only"] is True
    assert body["chain_ready"] is False
    assert body["sync_pending"] is True
    assert "master_url" not in body
    assert calls == []

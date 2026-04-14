"""
Integration tests for the /buzon endpoint.
Uses FastAPI's TestClient with all external I/O patched.
"""
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from state_manager import state as global_state


# ---------------------------------------------------------------------------
# Fixture: a running TestClient with external calls mocked
# ---------------------------------------------------------------------------

@pytest.fixture()
def client():
    """
    Return a TestClient whose lifespan startup is fully mocked so tests
    never touch the real Butler server or Ollama.
    """
    global_state.initialize(
        inventory={"arroz": 5, "madera": 3},
        goal={"madera": 1},  # madera is blocked — must not be traded
    )

    startup_patches = [
        patch("butler.register_agent", new_callable=AsyncMock),
        patch("butler.get_agent_info", new_callable=AsyncMock, return_value=None),
        patch("butler.get_active_agents", new_callable=AsyncMock, return_value=[]),
        patch("agents.broadcast_message", new_callable=AsyncMock),
    ]
    for p in startup_patches:
        p.start()

    import main  # import after patches so lifespan uses mocked functions
    with TestClient(main.app) as c:
        yield c

    for p in startup_patches:
        p.stop()


# ---------------------------------------------------------------------------
# /buzon: JSON request flow
# ---------------------------------------------------------------------------

def test_json_request_for_available_resource(client):
    payload = {"msg": json.dumps({
        "kind": "request",
        "resources": {"arroz": 2},
        "from_agent": "peer",
    })}
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=None), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock, return_value="peer"), \
         patch("decision_engine.butler.send_resources", new_callable=AsyncMock):
        resp = client.post("/buzon", json=payload)

    assert resp.status_code == 200
    data = resp.json()
    assert "decision" in data
    assert data["decision"] in ("accept", "offer", "reject")


def test_json_request_for_target_resource_is_rejected(client):
    """madera is a target resource — must always be rejected."""
    payload = {"msg": json.dumps({
        "kind": "request",
        "resources": {"madera": 1},
        "from_agent": "peer",
    })}
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=None), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock, return_value="peer"), \
         patch("decision_engine.butler.send_resources", new_callable=AsyncMock):
        resp = client.post("/buzon", json=payload)

    assert resp.status_code == 200
    data = resp.json()
    assert data["decision"] == "reject"
    assert "madera" not in data.get("resources", {})


# ---------------------------------------------------------------------------
# /buzon: JSON delivery flow
# ---------------------------------------------------------------------------

def test_json_delivery_updates_state(client):
    arroz_before = global_state.snapshot()["inventory"].get("arroz", 0)
    payload = {"msg": json.dumps({
        "kind": "delivery",
        "resources": {"arroz": 3},
        "from_agent": "peer",
    })}
    resp = client.post("/buzon", json=payload)

    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert global_state.snapshot()["inventory"]["arroz"] == arroz_before + 3


def test_json_delivery_satisfying_goal_unblocks_resource(client):
    # madera goal = 1; sending 1 madera should satisfy it
    payload = {"msg": json.dumps({
        "kind": "delivery",
        "resources": {"madera": 1},
        "from_agent": "peer",
    })}
    resp = client.post("/buzon", json=payload)

    assert resp.status_code == 200
    snap = global_state.snapshot()
    assert "madera" not in snap["goal_needs"]
    assert "madera" not in snap["target_resources"]


# ---------------------------------------------------------------------------
# /buzon: accept / reject acknowledgement
# ---------------------------------------------------------------------------

def test_json_accept_ack_returns_ok(client):
    payload = {"msg": json.dumps({"kind": "accept", "resources": {}, "from_agent": "peer"})}
    resp = client.post("/buzon", json=payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_json_reject_ack_returns_ok(client):
    payload = {"msg": json.dumps({"kind": "reject", "resources": {}, "from_agent": "peer"})}
    resp = client.post("/buzon", json=payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


# ---------------------------------------------------------------------------
# /buzon: natural-language input
# ---------------------------------------------------------------------------

def test_natural_language_request(client):
    payload = {"msg": "necesito 2 arroz, te doy 1 tela"}
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=None), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock, return_value="peer"), \
         patch("decision_engine.butler.send_resources", new_callable=AsyncMock):
        resp = client.post("/buzon", json=payload)

    assert resp.status_code == 200
    data = resp.json()
    # Should be processed as a request (decision field present) or unknown
    assert "decision" in data or "status" in data


# ---------------------------------------------------------------------------
# /state debug endpoint
# ---------------------------------------------------------------------------

def test_state_endpoint_returns_current_state(client):
    resp = client.get("/state")
    assert resp.status_code == 200
    data = resp.json()
    assert "inventory" in data
    assert "goal_needs" in data
    assert "target_resources" in data

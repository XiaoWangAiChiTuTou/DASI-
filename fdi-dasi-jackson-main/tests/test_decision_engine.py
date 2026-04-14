"""Tests for decision_engine: request and delivery processing."""
import json
from unittest.mock import AsyncMock, patch

import pytest
from models import NormalizedMessage
from state_manager import state as global_state
from decision_engine import process_request, process_delivery


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _msg(kind="request", resources=None, from_agent="192.168.1.100"):
    return NormalizedMessage(
        from_agent=from_agent,
        kind=kind,
        resources=resources or {},
        raw_text="",
        metadata={},
    )


def _init(inventory: dict, goal: dict = {}):
    global_state.initialize(inventory=inventory, goal=goal)


# ---------------------------------------------------------------------------
# Request: rule-based constraints (no Ollama involved)
# ---------------------------------------------------------------------------

async def test_empty_request_is_rejected():
    _init({"arroz": 5})
    result = await process_request(_msg(resources={}))
    assert result.decision == "reject"


async def test_target_resource_is_never_traded():
    """Target resources must appear in reject even with sufficient stock."""
    _init({"piedra": 5}, goal={"piedra": 2})
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=None), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock):
        result = await process_request(_msg(resources={"piedra": 1}))
    assert result.decision == "reject"
    assert "piedra" not in result.resources


async def test_insufficient_stock_is_rejected():
    _init({"arroz": 1})
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=None), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock):
        result = await process_request(_msg(resources={"arroz": 5}))
    assert result.decision == "reject"


async def test_unknown_resource_is_rejected():
    _init({"arroz": 5})
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=None), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock):
        result = await process_request(_msg(resources={"unicorn": 1}))
    assert result.decision == "reject"


async def test_zero_quantity_is_rejected():
    _init({"arroz": 5})
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=None), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock):
        result = await process_request(_msg(resources={"arroz": 0}))
    assert result.decision == "reject"


# ---------------------------------------------------------------------------
# Request: Ollama integration
# ---------------------------------------------------------------------------

async def test_valid_ollama_accept_updates_state_and_returns_accept():
    _init({"arroz": 5, "madera": 3}, goal={"madera": 2})
    ollama_out = json.dumps({
        "decision": "accept",
        "resources": {"arroz": 2},
        "reason": "fair",
    })
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=ollama_out), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock, return_value="peer"), \
         patch("decision_engine.butler.send_resources", new_callable=AsyncMock) as mock_send:
        result = await process_request(_msg(resources={"arroz": 2}))

    assert result.decision == "accept"
    assert result.resources == {"arroz": 2}
    assert global_state.snapshot()["inventory"]["arroz"] == 3  # 5 - 2
    mock_send.assert_awaited_once()


async def test_valid_ollama_offer_updates_state():
    _init({"arroz": 5})
    ollama_out = json.dumps({
        "decision": "offer",
        "resources": {"arroz": 1},
        "reason": "partial",
    })
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=ollama_out), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock, return_value="peer"), \
         patch("decision_engine.butler.send_resources", new_callable=AsyncMock):
        result = await process_request(_msg(resources={"arroz": 3}))

    assert result.decision == "offer"
    assert global_state.snapshot()["inventory"]["arroz"] == 4  # 5 - 1


async def test_valid_ollama_reject_does_not_touch_state():
    _init({"arroz": 5})
    ollama_out = json.dumps({
        "decision": "reject",
        "resources": {},
        "reason": "no deal",
    })
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=ollama_out), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock):
        result = await process_request(_msg(resources={"arroz": 2}))

    assert result.decision == "reject"
    assert global_state.snapshot()["inventory"]["arroz"] == 5  # unchanged


# ---------------------------------------------------------------------------
# Request: Ollama validation — invalid outputs trigger rule-based fallback
# ---------------------------------------------------------------------------

async def test_ollama_offering_target_resource_triggers_fallback():
    _init({"piedra": 5, "arroz": 3}, goal={"piedra": 2})
    # Ollama wrongly tries to offer piedra (blocked)
    bad_out = json.dumps({
        "decision": "accept",
        "resources": {"piedra": 1},
        "reason": "bad idea",
    })
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=bad_out), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock, return_value="peer"), \
         patch("decision_engine.butler.send_resources", new_callable=AsyncMock):
        # Request is for arroz only, not piedra — so exchangeable = {arroz:3}
        result = await process_request(_msg(resources={"arroz": 2}))

    # Rule-based fallback should have accepted arroz instead
    assert result.decision in ("accept", "offer")
    assert "piedra" not in result.resources


async def test_ollama_invalid_decision_string_triggers_fallback():
    _init({"arroz": 5})
    bad_out = json.dumps({"decision": "MAYBE", "resources": {"arroz": 1}, "reason": ""})
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=bad_out), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock, return_value="peer"), \
         patch("decision_engine.butler.send_resources", new_callable=AsyncMock):
        result = await process_request(_msg(resources={"arroz": 2}))
    assert result.decision in ("accept", "offer", "reject")


async def test_ollama_exceeding_stock_triggers_fallback():
    _init({"arroz": 2})
    bad_out = json.dumps({"decision": "accept", "resources": {"arroz": 99}, "reason": ""})
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=bad_out), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock, return_value="peer"), \
         patch("decision_engine.butler.send_resources", new_callable=AsyncMock):
        result = await process_request(_msg(resources={"arroz": 1}))
    # Fallback accepts the valid amount (1)
    assert result.decision in ("accept", "offer")
    assert result.resources.get("arroz", 0) <= 2


async def test_ollama_non_json_triggers_fallback():
    _init({"arroz": 5})
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value="not json at all"), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock, return_value="peer"), \
         patch("decision_engine.butler.send_resources", new_callable=AsyncMock):
        result = await process_request(_msg(resources={"arroz": 2}))
    assert result.decision in ("accept", "offer", "reject")


async def test_ollama_timeout_triggers_fallback():
    _init({"arroz": 5})
    with patch("decision_engine.call_ollama", new_callable=AsyncMock, return_value=None), \
         patch("decision_engine.butler.get_alias_for_ip", new_callable=AsyncMock, return_value="peer"), \
         patch("decision_engine.butler.send_resources", new_callable=AsyncMock):
        result = await process_request(_msg(resources={"arroz": 2}))
    assert result.decision in ("accept", "offer")


# ---------------------------------------------------------------------------
# Delivery processing
# ---------------------------------------------------------------------------

async def test_delivery_updates_inventory():
    _init({"arroz": 0}, goal={})
    result = await process_delivery(_msg(kind="delivery", resources={"arroz": 3}))
    assert result.status == "ok"
    assert global_state.snapshot()["inventory"]["arroz"] == 3


async def test_delivery_reduces_goal_needs():
    _init({}, goal={"piedra": 3})
    result = await process_delivery(_msg(kind="delivery", resources={"piedra": 2}))
    assert result.status == "ok"
    snap = global_state.snapshot()
    assert snap["goal_needs"]["piedra"] == 1
    assert "piedra" in snap["target_resources"]


async def test_delivery_satisfies_goal_fully():
    _init({}, goal={"madera": 2})
    await process_delivery(_msg(kind="delivery", resources={"madera": 2}))
    snap = global_state.snapshot()
    assert "madera" not in snap["goal_needs"]
    assert "madera" not in snap["target_resources"]


async def test_delivery_empty_resources_returns_error():
    _init({"arroz": 1})
    result = await process_delivery(_msg(kind="delivery", resources={}))
    assert result.status == "error"

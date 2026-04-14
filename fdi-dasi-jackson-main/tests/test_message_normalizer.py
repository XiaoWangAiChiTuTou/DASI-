"""Tests for message_normalizer.normalize."""
import json
from unittest.mock import AsyncMock, patch

import pytest
from message_normalizer import normalize


# ---------------------------------------------------------------------------
# JSON input
# ---------------------------------------------------------------------------

async def test_normalize_json_request():
    msg = json.dumps({
        "kind": "request",
        "resources": {"arroz": 2},
        "from_agent": "grupo7",
    })
    result = await normalize(msg, from_agent="192.168.1.1")
    assert result.kind == "request"
    assert result.resources == {"arroz": 2}
    assert result.from_agent == "grupo7"  # JSON field takes precedence


async def test_normalize_json_delivery():
    msg = json.dumps({
        "kind": "delivery",
        "resources": {"madera": 3},
        "from_agent": "grupo5",
    })
    result = await normalize(msg)
    assert result.kind == "delivery"
    assert result.resources["madera"] == 3


async def test_normalize_json_accept():
    msg = json.dumps({"kind": "accept", "resources": {}, "from_agent": "x"})
    result = await normalize(msg)
    assert result.kind == "accept"


async def test_normalize_json_reject():
    msg = json.dumps({"kind": "reject", "resources": {}, "from_agent": "x"})
    result = await normalize(msg)
    assert result.kind == "reject"


async def test_normalize_json_invalid_kind_becomes_unknown():
    msg = json.dumps({"kind": "INVALID", "resources": {}, "from_agent": "x"})
    result = await normalize(msg)
    assert result.kind == "unknown"


async def test_normalize_json_negative_qty_stripped():
    msg = json.dumps({"kind": "request", "resources": {"arroz": -1}, "from_agent": "x"})
    result = await normalize(msg)
    assert "arroz" not in result.resources


async def test_normalize_json_missing_from_agent_uses_caller():
    msg = json.dumps({"kind": "request", "resources": {"arroz": 1}})
    result = await normalize(msg, from_agent="192.168.0.5")
    assert result.from_agent == "192.168.0.5"


# ---------------------------------------------------------------------------
# Natural-language input (rule-based)
# ---------------------------------------------------------------------------

async def test_normalize_nl_request_keyword():
    result = await normalize("quiero 2 arroz", from_agent="1.2.3.4")
    assert result.kind == "request"
    assert result.resources.get("arroz") == 2


async def test_normalize_nl_delivery_keyword():
    result = await normalize("te envío 1 madera como acordamos", from_agent="1.2.3.4")
    assert result.kind == "delivery"
    assert "madera" in result.resources


async def test_normalize_nl_accept_keyword():
    result = await normalize("acepto el trato", from_agent="1.2.3.4")
    assert result.kind == "accept"


async def test_normalize_nl_reject_keyword():
    result = await normalize("rechazo tu oferta", from_agent="1.2.3.4")
    assert result.kind == "reject"


async def test_normalize_nl_resource_quantity_extraction():
    result = await normalize("necesito 3 madera y 1 queso", from_agent="x")
    assert result.resources.get("madera") == 3
    assert result.resources.get("queso") == 1


# ---------------------------------------------------------------------------
# Unknown / ambiguous input
# ---------------------------------------------------------------------------

async def test_normalize_gibberish_falls_back_to_unknown():
    with patch("message_normalizer.call_ollama", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = None  # Ollama unavailable
        result = await normalize("xyzzy frobble wibble", from_agent="1.2.3.4")
    assert result.kind == "unknown"


async def test_normalize_ollama_fallback_used_for_ambiguous_text():
    ollama_output = json.dumps({
        "kind": "request",
        "resources": {"arroz": 1},
        "from_agent": "unknown",
    })
    with patch("message_normalizer.call_ollama", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = ollama_output
        result = await normalize("something completely ambiguous ???", from_agent="1.2.3.4")
    assert result.kind == "request"

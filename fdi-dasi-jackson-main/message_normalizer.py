"""
message_normalizer.py
---------------------
Converts any incoming message — JSON or natural language — into a
single NormalizedMessage before business logic runs.

Priority order:
  1. Parse as JSON directly.
  2. Rule/pattern-based extraction from plain text.
  3. Ollama LLM fallback.
  4. Return kind="unknown" rather than crashing.
"""

import json
import re
from loguru import logger

from models import NormalizedMessage

VALID_RESOURCES: set[str] = {
    "arroz", "ladrillos", "madera", "piedra", "queso", "tela", "trigo", "oro"
}

# Keywords that suggest each message kind
_KIND_KEYWORDS: dict[str, list[str]] = {
    "request":  ["quiero", "necesito", "me das", "tienes", "ofreces",
                 "dame", "intercambio", "por", "cambio", "puedes darme"],
    "delivery": ["te envío", "te mando", "aquí tienes", "entrego",
                 "enviando", "recibe", "te doy"],
    "accept":   ["acepto", "trato", "hecho", "ok", "de acuerdo",
                 "vale", "perfecto", "genial", "aceptado"],
    "reject":   ["rechazo", "no puedo", "imposible", "no tengo",
                 "no acepto"],
}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _try_parse_json(text: str) -> dict | None:
    """Return a dict if text is valid JSON, else None."""
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except (json.JSONDecodeError, ValueError):
        pass
    return None


def _extract_resources(text: str) -> dict[str, int]:
    """Extract {resource: quantity} pairs from plain text."""
    text_lower = text.lower()
    result: dict[str, int] = {}
    for resource in VALID_RESOURCES:
        if resource not in text_lower:
            continue
        # Accept patterns like "2 arroz", "arroz: 3", "arroz x2"
        match = re.search(
            rf"(\d+)\s*(?:de\s+)?{resource}|{resource}[\s:x]+(\d+)",
            text_lower,
        )
        result[resource] = int(match.group(1) or match.group(2)) if match else 1
    return result


def _detect_kind(text: str) -> str:
    """Return the most likely message kind from keyword matching."""
    text_lower = text.lower()
    scores = {kind: 0 for kind in _KIND_KEYWORDS}
    for kind, keywords in _KIND_KEYWORDS.items():
        for kw in keywords:
            if kw in text_lower:
                scores[kind] += 1
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] > 0 else "unknown"


def _from_json(data: dict, raw_text: str) -> NormalizedMessage:
    """Build a NormalizedMessage from a parsed JSON dict."""
    kind = data.get("kind", "unknown")
    if kind not in ("request", "delivery", "accept", "reject", "unknown"):
        kind = "unknown"

    resources: dict[str, int] = {}
    for k, v in (data.get("resources") or {}).items():
        if isinstance(v, (int, float)) and v >= 0:
            resources[k] = int(v)

    return NormalizedMessage(
        from_agent=str(data.get("from_agent", "unknown")),
        kind=kind,
        resources=resources,
        raw_text=raw_text,
        metadata=data.get("metadata") or {},
    )


def _from_text(text: str) -> NormalizedMessage:
    """Build a NormalizedMessage using rule-based extraction."""
    return NormalizedMessage(
        from_agent="unknown",
        kind=_detect_kind(text),
        resources=_extract_resources(text),
        raw_text=text,
        metadata={},
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def normalize(raw: str, from_agent: str = "unknown") -> NormalizedMessage:
    """
    Normalize an incoming message into a NormalizedMessage.

    Args:
        raw:        The raw message string (JSON or natural language).
        from_agent: The sender identifier (IP or alias) supplied by the caller.
    Returns:
        A NormalizedMessage with kind != "unknown" when possible.
    """
    raw = raw.strip()
    logger.debug(f"Normalizing: {raw[:120]}")

    # --- 1. Try JSON parse ---
    data = _try_parse_json(raw)
    if data is not None:
        msg = _from_json(data, raw)
        if msg.from_agent == "unknown" and from_agent != "unknown":
            msg = msg.model_copy(update={"from_agent": from_agent})
        logger.info(f"Normalized via JSON | kind={msg.kind} resources={msg.resources}")
        return msg

    # --- 2. Rule-based ---
    msg = _from_text(raw)
    if msg.from_agent == "unknown":
        msg = msg.model_copy(update={"from_agent": from_agent})

    if msg.kind != "unknown":
        logger.info(f"Normalized via rules | kind={msg.kind} resources={msg.resources}")
        return msg

    # --- 3. Ollama fallback ---
    try:
        from prompt_builder import build_normalization_prompt
        from ollama_client import call_ollama

        prompt = build_normalization_prompt(raw)
        response_text = await call_ollama(prompt)
        if response_text:
            ollama_data = _try_parse_json(response_text)
            if ollama_data:
                msg = _from_json(ollama_data, raw)
                if msg.from_agent == "unknown":
                    msg = msg.model_copy(update={"from_agent": from_agent})
                logger.info(
                    f"Normalized via Ollama | kind={msg.kind} resources={msg.resources}"
                )
                return msg
    except Exception as exc:
        logger.warning(f"Ollama normalization failed: {exc}")

    # --- 4. Unknown fallback ---
    logger.warning(f"Could not normalize message — returning 'unknown': {raw[:80]}")
    return NormalizedMessage(
        from_agent=from_agent,
        kind="unknown",
        resources={},
        raw_text=raw,
        metadata={},
    )

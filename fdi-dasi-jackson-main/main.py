"""
main.py
-------
FastAPI entry point. Handles startup/shutdown, route definitions, and
high-level orchestration. No heavy business logic lives here.
"""

from contextlib import asynccontextmanager
from loguru import logger
import uvicorn
from fastapi import FastAPI, Request

import butler
import agents
from config import MY_PORT, AGENT_NAME
from models import IncomingMessage
from state_manager import state
from message_normalizer import normalize
from decision_engine import process_request, process_delivery


# ---------------------------------------------------------------------------
# Lifespan: startup registration and initial broadcast
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(f"Starting agent '{AGENT_NAME}' on port {MY_PORT}")

    # Register with Butler
    logger.info("Registering with Butler...")
    await butler.register_agent()

    # Fetch initial inventory and goal from Butler
    info = await butler.get_agent_info()
    if info:
        inventory = (
            info.get("Recursos") or info.get("recursos") or info.get("resources") or {}
        )
        goal = (
            info.get("Objetivo") or info.get("objetivo") or info.get("goal") or {}
        )
        state.initialize(inventory, goal)
        logger.info(f"Agent info: inventory={inventory} | goal={goal}")
    else:
        logger.warning("Could not fetch agent info from Butler — starting with empty state.")

    # Log active peers
    active = await butler.get_active_agents()
    logger.info(f"Active agents: {active}")

    # Broadcast an opening message to all peers
    snap = state.snapshot()
    inv_str = ", ".join(f"{k}({v})" for k, v in snap["inventory"].items())
    goal_str = ", ".join(snap["goal_needs"].keys()) or "none"
    opening = (
        f"Hola! Soy {AGENT_NAME}. "
        f"Ofrezco: [{inv_str}]. "
        f"Necesito: [{goal_str}]."
    )
    await agents.broadcast_message(opening)

    yield

    logger.warning("Agent shutting down.")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(lifespan=lifespan)


@app.post("/buzon")
async def receive_message(message: IncomingMessage, request: Request):
    """Receive a message from another agent, normalize it, and process it."""
    sender_ip = request.client.host
    raw = message.msg
    logger.info(f"[INBOX] {sender_ip}: {raw[:120]}")

    # Normalize: JSON or natural language → NormalizedMessage
    normalized = await normalize(raw, from_agent=sender_ip)
    logger.info(
        f"[NORMALIZED] kind={normalized.kind} | resources={normalized.resources}"
    )

    # Route by message kind
    if normalized.kind == "request":
        result = await process_request(normalized)
        logger.info(f"[DECISION] {result.decision} | resources={result.resources}")
        return result.model_dump()

    if normalized.kind == "delivery":
        result = await process_delivery(normalized)
        logger.info(f"[DELIVERY] status={result.status}")
        return result.model_dump()

    if normalized.kind in ("accept", "reject"):
        logger.info(f"[ACK] '{normalized.kind}' received from {sender_ip}")
        return {"status": "ok", "message": f"Acknowledged: {normalized.kind}"}

    # kind == "unknown"
    logger.warning(f"[UNKNOWN] Unrecognizable message from {sender_ip}")
    return {"status": "ok", "message": "Message received but could not be processed."}


@app.get("/state")
async def get_state():
    """Debug endpoint: current agent state snapshot."""
    snap = state.snapshot()
    snap["target_resources"] = sorted(snap["target_resources"])
    return snap


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=MY_PORT, log_level="warning")

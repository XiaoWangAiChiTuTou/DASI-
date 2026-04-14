"""Tests for state_manager.StateManager."""
import pytest
from state_manager import StateManager


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_state(
    inventory: dict | None = None,
    goal: dict | None = None,
) -> StateManager:
    s = StateManager()
    s.initialize(
        inventory=inventory or {"arroz": 5, "madera": 3, "piedra": 2},
        goal=goal or {"piedra": 2},
    )
    return s


# ---------------------------------------------------------------------------
# Initialization
# ---------------------------------------------------------------------------

def test_initialization_sets_inventory_and_goal():
    s = make_state()
    snap = s.snapshot()
    assert snap["inventory"] == {"arroz": 5, "madera": 3, "piedra": 2}
    assert snap["goal_needs"] == {"piedra": 2}
    assert snap["target_resources"] == {"piedra"}


def test_initialization_ignores_negative_inventory():
    s = StateManager()
    s.initialize(inventory={"arroz": -1, "madera": 3}, goal={})
    snap = s.snapshot()
    assert "arroz" not in snap["inventory"]
    assert snap["inventory"]["madera"] == 3


def test_initialization_ignores_zero_goal():
    s = StateManager()
    s.initialize(inventory={}, goal={"arroz": 0, "madera": 2})
    snap = s.snapshot()
    assert "arroz" not in snap["goal_needs"]
    assert "madera" in snap["goal_needs"]


# ---------------------------------------------------------------------------
# Deduct resources
# ---------------------------------------------------------------------------

async def test_deduct_success_reduces_inventory():
    s = make_state()
    ok = await s.deduct_resources({"arroz": 2})
    assert ok is True
    assert s.snapshot()["inventory"]["arroz"] == 3


async def test_deduct_exact_amount_succeeds():
    s = make_state()
    ok = await s.deduct_resources({"arroz": 5})
    assert ok is True
    assert s.snapshot()["inventory"]["arroz"] == 0


async def test_deduct_insufficient_returns_false_and_leaves_state_unchanged():
    s = make_state()
    ok = await s.deduct_resources({"arroz": 10})
    assert ok is False
    assert s.snapshot()["inventory"]["arroz"] == 5  # unchanged


async def test_deduct_zero_quantity_returns_false():
    s = make_state()
    ok = await s.deduct_resources({"arroz": 0})
    assert ok is False


async def test_deduct_unknown_resource_returns_false():
    s = make_state()
    ok = await s.deduct_resources({"oro": 1})
    assert ok is False


async def test_deduct_partial_batch_fails_atomically():
    """If the batch is invalid halfway through, no resource must be deducted."""
    s = make_state(inventory={"arroz": 5, "madera": 1}, goal={})
    # madera: have 1, need 3 → batch should fail entirely
    ok = await s.deduct_resources({"arroz": 2, "madera": 3})
    assert ok is False
    snap = s.snapshot()
    assert snap["inventory"]["arroz"] == 5  # untouched
    assert snap["inventory"]["madera"] == 1  # untouched


# ---------------------------------------------------------------------------
# Add resources / delivery
# ---------------------------------------------------------------------------

async def test_add_increases_inventory():
    s = make_state()
    await s.add_resources({"arroz": 3})
    assert s.snapshot()["inventory"]["arroz"] == 8


async def test_add_new_resource_creates_entry():
    s = make_state()
    await s.add_resources({"oro": 1})
    assert s.snapshot()["inventory"]["oro"] == 1


async def test_add_satisfies_goal_fully():
    s = make_state()  # needs 2 piedra
    await s.add_resources({"piedra": 2})
    snap = s.snapshot()
    assert "piedra" not in snap["goal_needs"]
    assert "piedra" not in snap["target_resources"]


async def test_add_satisfies_goal_partially():
    s = make_state()  # needs 2 piedra
    await s.add_resources({"piedra": 1})
    snap = s.snapshot()
    assert snap["goal_needs"]["piedra"] == 1
    assert "piedra" in snap["target_resources"]  # still blocked


async def test_add_excess_delivery_still_satisfies_goal():
    s = make_state()  # needs 2 piedra
    await s.add_resources({"piedra": 10})
    snap = s.snapshot()
    assert "piedra" not in snap["goal_needs"]
    assert "piedra" not in snap["target_resources"]
    assert snap["inventory"]["piedra"] == 12  # 2 original + 10 received


async def test_add_non_target_resource_does_not_affect_goals():
    s = make_state()
    await s.add_resources({"arroz": 2})
    snap = s.snapshot()
    # goal_needs unchanged
    assert snap["goal_needs"] == {"piedra": 2}

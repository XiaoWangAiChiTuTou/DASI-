"""
Shared pytest fixtures and configuration.
pytest-asyncio is set to "auto" mode in pyproject.toml so all async
test functions run automatically without @pytest.mark.asyncio decorators.
"""
import pytest
from state_manager import state as global_state


@pytest.fixture(autouse=True)
def reset_state():
    """Reset the global StateManager singleton before every test."""
    global_state.initialize(inventory={}, goal={})
    yield

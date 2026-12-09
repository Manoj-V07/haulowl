"""Use the same Windows event-loop policy as the service launcher."""

import asyncio
import sys

import pytest


@pytest.fixture
def event_loop_policy():
    if sys.platform == "win32":
        return asyncio.WindowsSelectorEventLoopPolicy()
    return asyncio.get_event_loop_policy()

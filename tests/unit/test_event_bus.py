"""Unit tests for InMemoryEventBus typed routing and dead-letter handling."""

from datetime import datetime, timezone

import pytest

from haulowl.infra import InMemoryEventBus
from haulowl.schemas import DomainEvent


@pytest.mark.asyncio
async def test_event_bus_typed_routing_and_dead_letter_capture() -> None:
    bus = InMemoryEventBus()
    received: list[str] = []

    async def on_incident(event: DomainEvent) -> None:
        received.append(f"typed:{event.event_id}")

    async def failing_handler(event: DomainEvent) -> None:
        raise RuntimeError("downstream boom")

    bus.subscribe("IncidentOpened", on_incident)
    bus.subscribe("IncidentOpened", failing_handler)

    now = datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc)
    await bus.publish(
        DomainEvent(event_id="E1", event_type="IncidentOpened", emitted_at=now)
    )
    await bus.publish(
        DomainEvent(event_id="E2", event_type="OtherEvent", emitted_at=now)
    )

    assert received == ["typed:E1"]
    assert len(bus.published_events) == 2
    assert len(bus.dead_letters) == 1
    assert bus.dead_letters[0].event.event_id == "E1"
    assert "downstream boom" in bus.dead_letters[0].error

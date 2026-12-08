"""Typed asynchronous domain event bus with dead-letter capture."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass
from typing import Awaitable, Callable

from haulowl.schemas.events import DomainEvent

EventHandler = Callable[[DomainEvent], Awaitable[None]]


@dataclass(frozen=True)
class DeadLetterRecord:
    """Captures failed handler invocations without dropping events silently."""

    event: DomainEvent
    handler_name: str
    error: str


class InMemoryEventBus:
    """Async pub/sub bus used by Phase 0 and integration test harnesses."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)
        self.published_events: list[DomainEvent] = []
        self.dead_letters: list[DeadLetterRecord] = []

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        """Register an async handler for a specific event_type or '*' wildcard."""
        self._subscribers[event_type].append(handler)

    async def publish(self, event: DomainEvent) -> None:
        """Publish an event to matching subscribers and record audit history."""
        self.published_events.append(event)
        handlers = list(self._subscribers.get(event.event_type, [])) + list(
            self._subscribers.get("*", [])
        )
        if not handlers:
            return

        results = await asyncio.gather(
            *(handler(event) for handler in handlers),
            return_exceptions=True,
        )
        for handler, result in zip(handlers, results):
            if isinstance(result, Exception):
                self.dead_letters.append(
                    DeadLetterRecord(
                        event=event,
                        handler_name=getattr(handler, "__name__", repr(handler)),
                        error=repr(result),
                    )
                )

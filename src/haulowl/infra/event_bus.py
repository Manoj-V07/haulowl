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

    def __init__(self, history_limit: int | None = None) -> None:
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)
        self.published_events: list[DomainEvent] = []
        self.dead_letters: list[DeadLetterRecord] = []
        self.history_limit = history_limit

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        """Register an async handler for a specific event_type or '*' wildcard."""
        self._subscribers[event_type].append(handler)

    async def invoke(self, event: DomainEvent, handler: EventHandler) -> None:
        await handler(event)

    async def publish(self, event: DomainEvent, *, raise_on_error: bool = False) -> None:
        """Publish an event to matching subscribers and record audit history."""
        self.published_events.append(event)
        if self.history_limit is not None:
            del self.published_events[:max(0, len(self.published_events) - self.history_limit)]
        handlers = list(self._subscribers.get(event.event_type, [])) + list(
            self._subscribers.get("*", [])
        )
        if not handlers:
            return

        results = await asyncio.gather(
            *(self.invoke(event, handler) for handler in handlers),
            return_exceptions=True,
        )
        for handler, result in zip(handlers, results):
            if isinstance(result, BaseException):
                self.dead_letters.append(
                    DeadLetterRecord(
                        event=event,
                        handler_name=getattr(handler, "__name__", repr(handler)),
                        error=repr(result),
                    )
                )
        if self.history_limit is not None:
            del self.dead_letters[:max(0, len(self.dead_letters) - self.history_limit)]
        if raise_on_error:
            for result in results:
                if isinstance(result, BaseException):
                    raise result

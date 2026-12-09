"""Bounded external calls and saga-owned retries for uncertain webhook delivery."""

import asyncio
from time import monotonic

import httpx

from haulowl.infra.observed import observed, observer_context
from haulowl.phase2.booking import RetryableBookingError


class CircuitOpen(RuntimeError):
    """The dependency is cooling down or another request is probing recovery."""


class CircuitBreaker:
    def __init__(self, *, threshold=3, cooldown=15, timeout=3, clock=monotonic):
        if threshold < 1 or cooldown <= 0 or timeout <= 0:
            raise ValueError("Circuit thresholds, cooldown and timeout must be positive")
        self.threshold, self.cooldown, self.timeout, self.clock = threshold, cooldown, timeout, clock
        self.failures, self.open_until, self.generation = 0, None, 0
        self.probing = False
        self.lock = asyncio.Lock()

    async def call(self, operation, *args):
        async with self.lock:
            probe = self.open_until is not None
            if probe and (self.clock() < self.open_until or self.probing):
                raise CircuitOpen("External dependency is unavailable")
            if probe:
                self.probing = True
            generation = self.generation
        try:
            async with asyncio.timeout(self.timeout):
                result = await operation(*args)
        except asyncio.CancelledError:
            if probe:
                async with self.lock:
                    self.probing = False
            raise
        except Exception:
            async with self.lock:
                if generation == self.generation:
                    self.failures += 1
                    if probe or self.failures >= self.threshold:
                        self.open_until = self.clock() + self.cooldown
                        self.generation += 1
                        self.probing = False
            raise
        async with self.lock:
            if generation == self.generation:
                self.failures, self.open_until, self.probing = 0, None, False
                if probe:
                    self.generation += 1
        return result


class GuardedInventory:
    def __init__(self, primary, circuit, fallback=None):
        self.primary, self.circuit, self.fallback = primary, circuit, fallback

    @observed("poi.inventory")
    async def along(self, route, radius_km):
        try:
            return await self.circuit.call(self.primary.along, route, radius_km)
        except Exception:
            if self.fallback is None:
                raise
            async with asyncio.timeout(self.circuit.timeout):
                return await self.fallback.along(route, radius_km)


class GuardedSafetySource:
    def __init__(self, source, circuit):
        self.source, self.circuit = source, circuit

    @observed("traffic.refresh")
    async def fetch(self):
        return await self.circuit.call(self.source.fetch)

    async def close(self):
        await self.source.close()


class GuardedNavigation:
    def __init__(self, router, make_circuit):
        self.router = router
        self.map_circuit, self.route_circuit = make_circuit(), make_circuit()

    @observed("navigation.match")
    async def matched(self, fixes, profile):
        return await self.map_circuit.call(self.router.matched, fixes, profile)

    @observed("navigation.truck_route")
    async def through(self, profile, points, language):
        return await self.route_circuit.call(self.router.through, profile, points, language)

    @observed("navigation.truck_return")
    async def return_path(self, profile, point, route, progress, language):
        return await self.route_circuit.call(self.router.return_path, profile, point, route, progress, language)


def transient(error):
    return isinstance(error, (httpx.TransportError, OSError, TimeoutError)) or (
        isinstance(error, httpx.HTTPStatusError)
        and (error.response.status_code in (408, 429) or error.response.status_code >= 500)
    )


class DurableBookingGateway:
    def __init__(self, gateway, journal):
        self.gateway, self.journal = gateway, journal

    @observed("booking.send")
    async def book(self, booking_id, resource_id, option):
        if await asyncio.to_thread(self.journal.delivery_state, booking_id, "book") == "delivered":
            return
        await asyncio.to_thread(self.journal.webhook, booking_id, "book", resource_id, "sending")
        try:
            await self.gateway.book(booking_id, resource_id, option)
            await asyncio.to_thread(self.journal.webhook, booking_id, "book", resource_id, "delivered")
        except Exception as exc:
            await asyncio.to_thread(self.journal.webhook, booking_id, "book", resource_id, "failed", type(exc).__name__)
            if transient(exc):
                raise RetryableBookingError("Booking delivery is uncertain") from exc
            raise

    @observed("booking.cancel")
    async def cancel(self, booking_id, resource_id):
        if await asyncio.to_thread(self.journal.delivery_state, booking_id, "cancel") == "delivered":
            return True
        await asyncio.to_thread(self.journal.webhook, booking_id, "cancel", resource_id, "sending")
        try:
            confirmed = await self.gateway.cancel(booking_id, resource_id)
            await asyncio.to_thread(
                self.journal.webhook, booking_id, "cancel", resource_id, "delivered" if confirmed else "pending",
            )
            if confirmed:
                await asyncio.to_thread(self.journal.webhook, booking_id, "book", resource_id, "reconciled")
            return confirmed
        except Exception as exc:
            await asyncio.to_thread(
                self.journal.webhook, booking_id, "cancel", resource_id, "failed", type(exc).__name__,
            )
            raise

    @observed("booking.provider_receipt", kind="handoff")
    async def delivery_receipt(self, booking_id, resource_id, signal):
        await asyncio.to_thread(
            self.journal.webhook, booking_id, "book", resource_id,
            "delivered" if signal == "ACCEPTED" else "reconciled",
        )
        if signal in ("REJECTED", "CANCELLED") and await asyncio.to_thread(
            self.journal.delivery_state, booking_id, "cancel",
        ) is not None:
            await asyncio.to_thread(self.journal.webhook, booking_id, "cancel", resource_id, "delivered")
        previous = await asyncio.to_thread(self.journal.delivery_state, booking_id, "provider_receipt")
        if previous != signal:
            await asyncio.to_thread(self.journal.webhook, booking_id, "provider_receipt", resource_id, signal)
            observer = observer_context.get()
            if observer:
                observer.booking_outcomes.add(1, {"outcome": signal.lower()})

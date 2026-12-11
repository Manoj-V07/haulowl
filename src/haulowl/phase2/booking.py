"""Booking gateway. Provider notifications are sent only through an explicitly configured adapter."""

from typing import Protocol

import httpx


class BookingGateway(Protocol):
    async def book(self, booking_id: str, resource_id: str, option: dict) -> None: ...
    async def cancel(self, booking_id: str, resource_id: str) -> bool: ...


class RetryableBookingError(RuntimeError):
    """Delivery was uncertain. The saga may retry within its existing authorization."""


class WebhookBookingGateway:
    def __init__(self, url: str, token: str, timeout: float = 10):
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout

    async def book(self, booking_id, resource_id, option):
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.url}/bookings",
                headers={"Authorization": f"Bearer {self.token}", "Idempotency-Key": booking_id},
                json={"booking_id": booking_id, "resource_id": resource_id, "plan": option},
            )
            response.raise_for_status()

    async def cancel(self, booking_id, resource_id):
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.url}/bookings/{booking_id}/cancel",
                headers={"Authorization": f"Bearer {self.token}", "Idempotency-Key": f"cancel:{booking_id}"},
                json={"resource_id": resource_id},
            )
            response.raise_for_status()
            return response.json().get("state") == "CANCELLED"


class LocalBookingGateway:
    """In-process booking gateway for local/demo server runs without an external webhook."""

    def __init__(self) -> None:
        self.bookings: dict[str, dict] = {}
        self.cancelled: set[str] = set()

    async def book(self, booking_id, resource_id, option):
        self.bookings[booking_id] = {
            "booking_id": booking_id,
            "resource_id": resource_id,
            "plan": option,
        }

    async def cancel(self, booking_id, resource_id):
        self.cancelled.add(booking_id)
        return True

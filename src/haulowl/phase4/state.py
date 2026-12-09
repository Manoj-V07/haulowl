"""In-memory and Redis storage for active navigation and the sliding GPS window."""

from hashlib import sha256

from .models import NavigationState


class MemoryNavigationStore:
    def __init__(self):
        self.states = {}

    async def get(self, vehicle):
        state = self.states.get(vehicle)
        return state.model_copy(deep=True) if state else None

    async def save(self, state):
        self.states[state.vehicle_id] = state.model_copy(deep=True)

    async def all(self):
        return [state.model_copy(deep=True) for state in self.states.values()]

    async def close(self):
        pass


class RedisNavigationStore:
    def __init__(self, url, *, ttl_seconds=7 * 24 * 3600):
        from redis.asyncio import Redis

        self.client = Redis.from_url(url, socket_connect_timeout=3, socket_timeout=3)
        self.prefix = "haulowl:navigation:v1:"
        self.ttl_seconds = ttl_seconds

    def key(self, vehicle):
        return self.prefix + sha256(vehicle.encode()).hexdigest()

    async def get(self, vehicle):
        raw = await self.client.get(self.key(vehicle))
        return NavigationState.model_validate_json(raw) if raw is not None else None

    async def save(self, state):
        await self.client.set(self.key(state.vehicle_id), state.model_dump_json(), ex=self.ttl_seconds)

    async def all(self):
        states = []
        async for key in self.client.scan_iter(match=self.prefix + "*", count=100):
            raw = await self.client.get(key)
            if raw is not None:
                states.append(NavigationState.model_validate_json(raw))
        return states

    async def close(self):
        await self.client.aclose()

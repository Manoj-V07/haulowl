"""Recent temperature series for the local and TimescaleDB runtimes."""

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Protocol

from haulowl.phase1.cargo_ttb_scorer import TemperatureSeries


class TemperatureStore(Protocol):
    async def append(self, vehicle: str, profile: str, time: datetime, temp: float) -> None: ...
    async def recent(
        self, vehicle: str, profile: str, start: datetime, end: datetime
    ) -> TemperatureSeries: ...


class MemoryTemperatureStore:
    def __init__(self):
        self.samples = defaultdict(dict)

    async def append(self, vehicle, profile, time, temp):
        series = self.samples[vehicle, profile]
        series.setdefault(time, temp)
        cutoff = time - timedelta(hours=1)
        for expired in [stamp for stamp in series if stamp < cutoff]:
            del series[expired]

    async def recent(self, vehicle, profile, start, end):
        return sorted(
            (time, temp) for time, temp in self.samples.get((vehicle, profile), {}).items()
            if start <= time <= end
        )


class TimescaleTemperatureStore:
    def __init__(self, dsn: str):
        self.dsn = dsn

    async def append(self, vehicle, profile, time, temp):
        from psycopg import AsyncConnection

        async with await AsyncConnection.connect(self.dsn) as connection:
            await connection.execute(
                """INSERT INTO phase1_temperatures (vehicle_id, profile_id, observed_at, temp_c)
                   VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (vehicle, profile, time, temp),
            )

    async def recent(self, vehicle, profile, start, end):
        from psycopg import AsyncConnection

        async with await AsyncConnection.connect(self.dsn) as connection:
            cursor = await connection.execute(
                """SELECT observed_at, temp_c FROM phase1_temperatures
                   WHERE vehicle_id = %s AND profile_id = %s AND observed_at BETWEEN %s AND %s
                   ORDER BY observed_at""",
                (vehicle, profile, start, end),
            )
            return await cursor.fetchall()

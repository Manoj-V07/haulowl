"""Run FastAPI and use a selector loop compatible with MQTT on Windows."""

import asyncio
import os

import uvicorn


def serve(factory):
    os.environ.setdefault("HAULOWL_LIVE_ROUTE_SIMULATION", "1")
    os.environ.setdefault("HAULOWL_LOCAL_BOOKING_GATEWAY", "1")
    host = os.getenv("HAULOWL_HOST", "0.0.0.0")
    port = int(os.getenv("PORT", os.getenv("HAULOWL_PORT", "8000")))
    config = uvicorn.Config(factory, factory=True, host=host, port=port)
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(uvicorn.Server(config).serve())


if __name__ == "__main__":
    serve("haulowl.phase1.api:create_app")

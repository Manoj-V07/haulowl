"""Run FastAPI and use a selector loop compatible with MQTT on Windows."""

import asyncio

import uvicorn


def serve(factory):
    config = uvicorn.Config(factory, factory=True)
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(uvicorn.Server(config).serve())


if __name__ == "__main__":
    serve("haulowl.phase1.api:create_app")

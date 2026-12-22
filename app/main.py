from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI

from app.api.routes import router
from app.config import get_settings
from app.runtime import MarketRuntime
from app.utils.logging import configure_logging

load_dotenv(override=False)

settings = get_settings()
configure_logging(settings.log_level)
runtime = MarketRuntime(settings)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.runtime = runtime
    await runtime.start()
    yield
    await runtime.stop()


app = FastAPI(
    title="Binance Market Intelligence",
    description="Read-only intelligence from public Binance market data. No trading endpoints.",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(router)


def cli() -> None:
    parser = argparse.ArgumentParser(description="Binance public market intelligence")
    parser.add_argument(
        "--collect-only", action="store_true", help="Run collectors without HTTP API"
    )
    args = parser.parse_args()
    if args.collect_only:
        asyncio.run(_collect_forever())
    else:
        # The runtime and SQLite write lock are process-local singletons.
        uvicorn.run(
            "app.main:app",
            host=settings.api_host,
            port=settings.api_port,
            reload=False,
            workers=1,
        )


async def _collect_forever() -> None:
    await runtime.start()
    try:
        await asyncio.Event().wait()
    finally:
        await runtime.stop()


if __name__ == "__main__":
    cli()

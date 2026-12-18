"""Startup and shutdown of the connections the web process and the cron worker each hold."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
import redis.asyncio as redis

from app import constants
from app.core import connections
from app.core.config import settings
from app.core.live_push import start_live_push, stop_live_push
from app.db.lifecycle import start_database, stop_database

logger = logging.getLogger(__name__)


@asynccontextmanager
async def open_connections() -> AsyncIterator[None]:
    """Hold this process's HTTP client, database engine, push clients and Redis pool open.

    :return: Context manager that closes them on exit.
    :raises RuntimeError: If live push is enabled without API keys.
    :raises ValueError: If the Firebase service account is invalid.
    """
    logger.info("Creating shared HTTP client")
    connections.http_client = httpx2.AsyncClient(
        transport=connections.build_transport(),
        timeout=constants.REQUEST_TIMEOUT,
        headers={},
        event_hooks={"request": [connections.rotate_user_agent]},
    )
    try:
        await start_database()
        if settings.ENABLE_LIVE_PUSH:
            await start_live_push()
        if settings.needs_redis:
            logger.info("Connecting to redis")
            connections.redis_pool = redis.ConnectionPool(
                host=settings.REDIS_HOST,
                password=settings.REDIS_PASSWORD,
                port=settings.REDIS_PORT,
            )
        yield
    finally:
        if connections.redis_pool:
            logger.info("Closing redis connection pool")
            await connections.redis_pool.aclose()
            connections.redis_pool = None
        await stop_live_push()
        await stop_database()
        logger.info("Closing shared HTTP client")
        await connections.http_client.aclose()
        connections.http_client = None

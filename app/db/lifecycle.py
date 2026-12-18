"""Startup and shutdown for the database, independent of live push."""

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import connections
from app.core.config import settings


async def start_database() -> None:
    """Open the shared session factory on a database that ``python -m app.db.migrations`` has migrated.

    :return: None.
    """
    connections.database_engine = create_async_engine(settings.DATABASE_URL)
    connections.subscription_sessions = async_sessionmaker(connections.database_engine, expire_on_commit=False)


async def stop_database() -> None:
    """Dispose of the database engine when present.

    :return: None.
    """
    if connections.database_engine is not None:
        await connections.database_engine.dispose()
        connections.database_engine = None
        connections.subscription_sessions = None

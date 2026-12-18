"""Alembic environment for the async PostgreSQL database."""

import asyncio
from logging.config import fileConfig

from alembic.runtime.environment import NameFilterType
from sqlalchemy import Connection, pool, text
from sqlalchemy.ext.asyncio import async_engine_from_config
from sqlalchemy.sql.schema import SchemaItem

from alembic import context
from app.core.config import settings
from app.db.models import Base

config = context.config
if config.config_file_name and not config.attributes.get("app"):
    fileConfig(config.config_file_name, disable_existing_loggers=False)
database_url = config.get_main_option("sqlalchemy.url") or settings.DATABASE_URL
config.set_main_option("sqlalchemy.url", database_url)
target_metadata = Base.metadata
# app.db.migrations points an extension's run at its own revisions and version table.
version_table = config.attributes.get("version_table", "alembic_version")


def include_object(
    _object: SchemaItem,
    _name: str | None,
    type_: NameFilterType,
    reflected: bool,
    compare_to: SchemaItem | None,
) -> bool:
    """Leave autogenerate blind to tables these models do not define, such as an extension's.

    :param _object: The schema item.
    :param _name: Its name.
    :param type_: Its kind, such as ``table``.
    :param reflected: Whether it was read from the database.
    :param compare_to: The matching item from the models, if any.
    :return: False for a database table no model defines, so autogenerate never drops it.
    """
    return not (type_ == "table" and reflected and compare_to is None)


def run_migrations_offline() -> None:
    """Run migrations without a database connection.

    :return: None.
    """
    context.configure(
        url=database_url, target_metadata=target_metadata, literal_binds=True, version_table=version_table
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run migrations on a synchronous connection.

    :param connection: Alembic's synchronous connection.
    :return: None.
    """
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table=version_table,
        include_object=include_object,
    )
    with context.begin_transaction():
        # Two runs at once, such as a deploy and a manual upgrade: the second waits, then finds the schema at head.
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('vlrgg-alembic'))"))
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run online migrations using the async engine.

    :return: None.
    """
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())

"""Apply the Alembic migrations: ``python -m app.db.migrations``.

The web process and the cron worker never migrate; whatever starts them runs this first.
A run at head changes nothing, and two runs at once wait for each other.
"""

import asyncio

from alembic.config import Config

from alembic import command
from app import extensions
from app.core.config import settings
from app.core.observability import configure_logging, init_sentry


async def upgrade_to_head(database_url: str) -> None:
    """Apply the current Alembic schema to the subscription database, then each extension's.

    An extension's revisions live in its own directory and are tracked in its own version table, so
    this repository's history, and an ``alembic`` command run without the extension, never see them.

    :param database_url: SQLAlchemy database URL.
    :return: None.
    """

    def upgrade() -> None:
        """Run synchronous Alembic migrations in the worker thread.

        :return: None.
        """
        config = Config("alembic.ini")
        config.attributes["app"] = True
        config.set_main_option("sqlalchemy.url", database_url)
        command.upgrade(config, "head")
        for extension in extensions.loaded():
            if extension.migrations is None:
                continue
            config = Config("alembic.ini")
            config.attributes["app"] = True
            config.attributes["version_table"] = f"alembic_version_{extension.name}"
            config.set_main_option("sqlalchemy.url", database_url)
            config.set_main_option("version_locations", str(extension.migrations))
            command.upgrade(config, "head")

    await asyncio.to_thread(upgrade)


if __name__ == "__main__":
    configure_logging()
    init_sentry()
    asyncio.run(upgrade_to_head(settings.DATABASE_URL))

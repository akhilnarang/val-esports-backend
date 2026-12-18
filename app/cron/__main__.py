"""Run the cron worker as its own process: ``python -m app.cron``."""

import asyncio
import logging
import signal

from arq.connections import RedisSettings

from app.core.config import settings
from app.core.lifecycle import open_connections
from app.core.observability import configure_logging, init_sentry
from app.cron import arq_worker

logger = logging.getLogger(__name__)


async def main() -> None:
    """Run the enabled cron jobs until SIGINT or SIGTERM, then close what they used.

    Returns at once when no job is enabled, so the process exits cleanly instead of idling.

    :return: None.
    """
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stop.set)
    async with open_connections():
        await arq_worker.start(
            # Signals are handled above, so arq stops before the connections its jobs use are closed.
            handle_signals=False,
            redis_settings=RedisSettings(
                host=settings.REDIS_HOST,
                port=settings.REDIS_PORT,
                password=settings.REDIS_PASSWORD,
            ),
        )
        if arq_worker.task is None:
            return
        try:
            await stop.wait()
        finally:
            logger.info("Stopping arq worker")
            await arq_worker.stop()


if __name__ == "__main__":
    configure_logging()
    init_sentry()
    asyncio.run(main())

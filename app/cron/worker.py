import asyncio
import logging
from asyncio import Task
from copy import copy
from typing import Any

import arq.worker
from arq import cron

from app import extensions
from app.core.config import settings

logger = logging.getLogger(__name__)
_ARQ_RESTART_DELAY = 5


class ArqWorker:
    """Run the scheduled arq jobs and restart a stopped worker."""

    def __init__(self) -> None:
        """Initialize the worker task reference.

        :return: None.
        """
        self.task: Task | None = None

    async def start(self, **kwargs: Any) -> None:
        """Schedule enabled jobs and start the worker task.

        :param kwargs: Arguments forwarded to the arq worker.
        :return: None.
        """
        cron_jobs = []
        if settings.ENABLE_CACHE:
            cron_jobs.extend(
                [
                    cron("app.cron.jobs.rankings_cron", hour=None, minute={0, 30}),
                    cron(
                        "app.cron.jobs.matches_cron",
                        hour=None,
                        minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55},
                    ),
                    cron("app.cron.jobs.events_cron", hour=None, minute={0, 30}),
                    cron("app.cron.jobs.news_cron", hour=None, minute={0, 30}),
                    cron("app.cron.jobs.standings_cron", hour=0, minute=0),
                    cron("app.cron.team_rankings.team_rankings_cron", hour=None, minute={10, 25, 40, 55}),
                ]
            )

        # Only try to run the FCM cron if we have a service account JSON
        if settings.ENABLE_CACHE and settings.GOOGLE_APPLICATION_CREDENTIALS is not None:
            cron_jobs.append(cron("app.cron.legacy_fcm.fcm_notification_cron", hour=None, minute={0, 15, 30, 45}))
        if settings.ENABLE_ID_MAPPING:
            cron_jobs.append(cron("app.cron.favorite_players.favorite_players_cron", hour=None, minute={10, 40}))
        if settings.RIOT_API_KEY:
            cron_jobs.append(
                cron(
                    "app.cron.riot_matches.riot_matches_cron",
                    hour=None,
                    minute={2, 7, 12, 17, 22, 27, 32, 37, 42, 47, 52, 57},
                )
            )
        if settings.RIOT_WEB_API_KEY:
            # One minute after the matches cron, so the VLR listing this links against is fresh.
            cron_jobs.append(
                cron("app.cron.riot_web.riot_web_schedule_cron", hour=None, minute={1, 11, 21, 31, 41, 51})
            )
            cron_jobs.append(cron("app.cron.riot_web.riot_web_details_cron", hour=None, minute={4, 14, 24, 34, 44, 54}))
        for extension in extensions.loaded():
            if extension.cron_jobs is not None:
                cron_jobs.extend(extension.cron_jobs())
        if settings.ENABLE_LIVE_PUSH:
            # Every minute; the fixed job_id makes arq skip a run while the previous one is still going.
            cron_jobs.append(cron("app.cron.live_push.live_push_cron", second=0, job_id="live_push_cron"))

        if not cron_jobs:
            # arq refuses an empty worker, e.g. a route-only extension with no core jobs enabled.
            logger.info("no cron jobs enabled; not starting the arq worker")
            return
        names = [job.name for job in cron_jobs]
        if duplicates := sorted({name for name in names if names.count(name) > 1}):
            logger.warning("cron jobs share a name, so arq runs only one handler for each: %s", duplicates)
        self.task = asyncio.create_task(self._run(cron_jobs, kwargs))

    async def _run(self, cron_jobs: list, kwargs: dict[str, Any]) -> None:
        """Restart the arq worker if it exits unexpectedly.

        :param cron_jobs: Scheduled arq jobs.
        :param kwargs: Arguments forwarded to the arq worker.
        :return: None.
        """
        while True:
            # Sentry replaces arq.worker.create_worker when it starts, after this module is imported, so
            # the function is looked up here. Its version wraps each job's coroutine in place: the worker
            # gets copies, or every restart would wrap the same jobs again until a job overflows the stack.
            # A copy also starts at its next slot instead of replaying the slots missed while arq was down.
            worker = arq.worker.create_worker({"cron_jobs": [copy(job) for job in cron_jobs]}, **kwargs)
            try:
                await worker.async_run()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("arq worker crashed; restarting")
            else:
                logger.error("arq worker stopped unexpectedly; restarting")
            finally:
                try:
                    await worker.close()
                except Exception:
                    logger.warning("failed to close arq worker", exc_info=True)
            await asyncio.sleep(_ARQ_RESTART_DELAY)

    async def stop(self) -> None:
        """Cancel the worker.

        :return: None.
        """
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


arq_worker = ArqWorker()

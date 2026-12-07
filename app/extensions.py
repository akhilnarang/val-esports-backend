"""Extensions: packages kept outside this repository that add routes, cron jobs and tables.

``EXTENSIONS`` names a directory; each package directly inside it is imported by its directory
name and must define a module-level ``extension``. See docs/extensions.md.
"""

import importlib
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from arq.cron import CronJob
from fastapi import APIRouter

from app.core.config import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Extension:
    """What one extension adds.

    :param name: Short unique name; its migrations are tracked in ``alembic_version_<name>``.
    :param router: Routes mounted under ``/api/v1``, behind the same API-key check as the rest.
    :param cron_jobs: Called once when the worker starts, so the jobs can depend on settings.
    :param migrations: Directory of Alembic revisions, applied after the application's own.
    """

    name: str
    router: APIRouter | None = None
    cron_jobs: Callable[[], list[CronJob]] | None = None
    migrations: Path | None = None


@cache
def loaded() -> tuple[Extension, ...]:
    """Import every extension package in ``EXTENSIONS``, once per process.

    :return: The extensions, in directory-name order; empty when ``EXTENSIONS`` is unset.
    :raises ValueError: When ``EXTENSIONS`` is not a directory, or two extensions share a name.
    :raises TypeError: When a package does not define an :class:`Extension` named ``extension``.
    """
    if settings.EXTENSIONS is None:
        return ()
    root = settings.EXTENSIONS.resolve()
    if not root.is_dir():
        raise ValueError(f"EXTENSIONS is not a directory: {root}")
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    found = []
    for package in sorted(path for path in root.iterdir() if (path / "__init__.py").is_file()):
        extension = getattr(importlib.import_module(package.name), "extension", None)
        if not isinstance(extension, Extension):
            raise TypeError(f"extension package {package.name} defines no Extension named 'extension'")
        found.append(extension)
        logger.info("loaded extension %s from %s", extension.name, package)
    names = [extension.name for extension in found]
    if len(names) != len(set(names)):
        raise ValueError(f"extension names must be unique: {names}")
    return tuple(found)

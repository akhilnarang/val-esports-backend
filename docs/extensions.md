# Extensions

An extension is a Python package kept in its own repository that adds API routes, cron jobs
and database tables without changes to this one. Set `EXTENSIONS` to a directory, clone each
extension into it, and restart the web service and the cron worker:

```sh
git clone <extension repository> ext/<package name>
echo 'EXTENSIONS=ext/' >> .env
```

`ext/` is gitignored and excluded from Ruff. Every package directly inside `EXTENSIONS` is
imported by its directory name when the web process, the cron worker, or a migration run
starts, and must define a module-level `extension`:

```python
from pathlib import Path

from app.extensions import Extension

from .api import router
from .cron import cron_jobs

extension = Extension(
    name="example",
    router=router,  # mounted under /api/v1
    cron_jobs=cron_jobs,  # called once when the worker starts
    migrations=Path(__file__).parent / "migrations",
)
```

- **Routes** are mounted under `/api/v1`, behind the same API-key check as every other route.
- **Cron jobs** are arq `cron(...)` jobs. The worker (`python -m app.cron`), which needs Redis,
  runs when any job is enabled, an extension's included. It is a separate process from the one
  serving the routes, so a job and a route share state only through Redis and the database.
- **Migrations** are Alembic revisions in the extension's own directory, applied by
  `python -m app.db.migrations` after this repository's and tracked in their own table,
  `alembic_version_<name>`. This repository's `alembic` commands never see them. An
  extension's first revision has `down_revision = None`. Its models use `app.db.models.Base`.

## Migrations

`python -m app.db.migrations` runs this repository's revisions to `head` first, then each
extension's, in package directory order: the extension's directory becomes the only version
location and `alembic_version_<name>` the version table. The two histories never meet, so an
extension revision can rely on every table this repository has at `head`, and removing an
extension leaves its tables and version table in place.

Write an extension revision by hand in its `migrations/` directory, chained by `down_revision`
like any Alembic revision. To downgrade one, point Alembic at it the same way the upgrade does:

```python
from alembic import command
from alembic.config import Config

config = Config("alembic.ini")
config.attributes["version_table"] = "alembic_version_<name>"
config.set_main_option("version_locations", "ext/<package name>/migrations")
command.downgrade(config, "-1")
```

An extension may import anything under `app`; it is versioned against this repository's
`master`. A missing `EXTENSIONS` directory, or a package without an `Extension`, fails startup
rather than running without it.

Run an extension's tests from this repository's root, so `app` and the shared fixtures in
`tests/conftest.py` resolve:

```sh
uv run pytest ext/<package name>/tests
```

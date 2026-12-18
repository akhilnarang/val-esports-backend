# Val Esports Backend

An unofficial FastAPI-based scraper for [vlr.gg](https://www.vlr.gg), providing Valorant esports data in a machine-readable JSON format.

## Features

- **Comprehensive Data**: Scrapes events, matches, teams, players, rankings, standings, and news from vlr.gg
- **RESTful API**: FastAPI-powered endpoints with automatic OpenAPI documentation
- **Caching**: Redis-based caching for improved performance
- **Live match updates**: Optional APNs Live Activities and direct FCM messages for matches that are running
- **Background Jobs**: Cron jobs for periodic data updates
- **Async Support**: Asynchronous HTTP requests for efficient scraping

## Documentation

The running server documents every endpoint at `/docs` (Swagger UI), `/redoc`, and
`/openapi.json`. The guides in `docs/` cover the rest:

- [API Reference](docs/api.md): authentication, live match updates, and errors
- [Architecture](docs/architecture.md): components, data flow, and deployment
- [Caching](docs/caching.md): Redis caching
- [Extensions](docs/extensions.md): loading packages kept in other repositories
- [Background Jobs](docs/cron.md): cron schedules
- [News Media](docs/news-media.md): news article content and media
- [Standings](docs/standings.md): VCT standings
- [Testing](docs/testing.md): test layout and commands

## Quick Start

### Prerequisites

- Python 3.14+
- [uv](https://astral.sh/uv) for dependency management
- PostgreSQL 16+ (the app, and the tests' scratch databases)

### Installation

```bash
# Install uv
curl -LsSf https://astral.sh/uv/install.sh | sh

# Clone and install dependencies
git clone <repo-url>
cd val-esports-backend
uv sync
```

### Development

```bash
# Apply the database migrations (first run, and after pulling new ones)
uv run python -m app.db.migrations

# Run development server with auto-reload
uv run fastapi dev

# Run the cron jobs, in a second terminal (only when a feature that has them is enabled)
uv run python -m app.cron

# Access API docs at http://localhost:8000/docs
# Access API at http://localhost:8000/api/v1/
```

### Testing

```bash
uv run pytest -m "not live_golden and not live_health"
```

Live checks against vlr.gg and more commands are in [docs/testing.md](docs/testing.md).

## Configuration

Environment variables (see `app/core/config.py`):

- `REDIS_HOST`: Redis server host
- `REDIS_PASSWORD`: Redis password
- `ENABLE_CACHE`: Cache VLR responses in Redis and run the cache crons (default `false`)
- `ENABLE_ID_MAPPING`: Resolve team and event IDs in match lists through Redis; requires `ENABLE_CACHE`, and enables the favorites endpoint and players cron (default `false`)
- `ENABLE_LIVE_PUSH`: Enable the live push cron and client endpoints (default `false`)
- `APNS_CREDENTIALS_FILE`: Path to the APNs credential JSON file
- `DATABASE_URL`: PostgreSQL database (default `postgresql+asyncpg:///vlrgg`, the local socket as the current user)
- `INTERNAL_API_KEY`: API key for internal endpoints
- `TIMEZONE`: Server timezone
- `EXTENSIONS`: a directory of extension packages to load at startup ([docs/extensions.md](docs/extensions.md)).
- `RIOT_WEB_API_KEY`: valorantesports.com's frontend API key. Set, it enables every Riot web feature (live discovery, VOD offsets, on-demand brackets); unset, no Riot web call is made and responses are VLR-only. There are no feature flags. Riot rotates the key when the site changes, so plan to replace it (rotation steps in [docs/cron.md](docs/cron.md))
- `RIOT_API_KEY`: Riot's official esports match API key; set, a cron archives every completed game it lists. Linking those games to VLR maps additionally needs `LLM_API_KEY`; without it the archive still runs and only linking is skipped
- `LLM_API_KEY`: OpenAI-compatible model key; set, it lets the archive cron link a Riot game to its VLR map, and `LLM_BASE_URL`/`LLM_MODEL` select the endpoint and model. Unset, no model call is made and the archive stores games without links
- `GOOGLE_APPLICATION_CREDENTIALS`: Path to Firebase credentials (for notifications)

`uv run python -m app.db.migrations` applies the Alembic migrations; in production the
installer and both services run it before any code starts. Back up with
`pg_dump -Fc vlrgg > backups/vlrgg-$(date -u +%Y%m%dT%H%M%SZ).dump`.
See [docs/postgres.md](docs/postgres.md) for server setup, the SQLite cutover,
and read-only access for contributors.

## Deployment

### Docker

```bash
# Build image
docker build -t val-esports-backend .

# Apply the database migrations first
docker run val-esports-backend /app/.venv/bin/python -m app.db.migrations

# Run container
docker run -p 8000:8000 val-esports-backend

# Run the cron worker, as its own container of the same image
docker run val-esports-backend /app/.venv/bin/python -m app.cron
```

### Production

```bash
# First install: sync dependencies, install and start the systemd user services
./scripts/install-systemd-user.sh

# Later deploys: pull, reload the web service and restart the cron worker;
# purge the app cache first if a cached schema changed
./scripts/deploy.sh
```

See [Architecture: Deployment](docs/architecture.md#deployment) for how the services run.

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make changes with tests
4. Submit a pull request

## License

This project is for educational purposes only. Respect vlr.gg's terms of service and rate limits.

## Contact

For questions or issues: [me@akhilnarang.dev](mailto:me@akhilnarang.dev)

# Architecture

This document describes the system architecture and design decisions.

## Overview

The VLR.gg scraper is built as a FastAPI application that provides a REST API for Valorant esports data scraped from vlr.gg. The system emphasizes performance, reliability, and maintainability.

## Core Components

### API Layer (`app/api/`)
- **FastAPI Routers**: Define endpoints and handle HTTP requests/responses
- **Pydantic Validation**: Automatic request/response validation
- **OpenAPI Generation**: Automatic API documentation via Swagger/ReDoc

### Service Layer (`app/services/`)
- **Scraping Logic**: HTTP requests to vlr.gg using httpx2
- **HTML Parsing**: BeautifulSoup for extracting data from HTML
- **Business Logic**: Data transformation and processing

### Schema Layer (`app/schemas/`)
- **Pydantic Models**: Type-safe data models with validation
- **Serialization**: JSON serialization/deserialization
- **API Contracts**: Define request/response structures

### Cache Layer (`app/cache/`)
- **Redis Integration**: In-memory caching for performance
- **TTL Support**: Configurable cache expiration
- **Async Operations**: Non-blocking cache operations

### Core (`app/core/`)
- **Configuration**: Environment-based settings management
- **Connections**: Database and external service connections
- **Observability** (`observability.py`): Logging setup and Sentry init, sampling, and event filtering

### Cron (`app/cron/`)
- **Background Jobs**: Periodic data updates using arq
- **Scheduling**: `worker.py` schedules `jobs.py`, `legacy_fcm.py`, and `live_push.py`
- **Process**: `python -m app.cron` runs the worker on its own, apart from the web process
- **Redis Queue**: Job queuing and execution

## Data Flow

1. **Request**: Client sends HTTP request to FastAPI endpoint
2. **Cache Check**: Endpoint checks Redis for cached data
3. **Cache Hit**: Return cached data if available
4. **Cache Miss**: Call service layer for fresh data
5. **Scraping**: Service makes HTTP request to vlr.gg
6. **Parsing**: Extract and transform data from HTML
7. **Response**: Return data to client
8. **Background Cache**: Cron jobs periodically refresh cache

## Design Patterns

### Repository Pattern
Services act as repositories, abstracting data access logic.

### Dependency Injection
FastAPI's dependency system for clean component coupling.

### Async/Await
Asynchronous operations for concurrent requests and I/O.

### Factory Pattern
Dynamic model creation and configuration.

## Technology Stack

- **Framework**: FastAPI (ASGI)
- **HTTP Client**: httpx2 (async HTTP; Pydantic's maintained fork of httpx)
- **HTML Parser**: BeautifulSoup with lxml
- **Cache**: Redis
- **Job Queue**: arq (Redis-based)
- **Validation**: Pydantic
- **Serialization**: JSON
- **Testing**: pytest with asyncio
- **Linting**: ruff
- **Type Checking**: ty

## Performance Considerations

- **Async Operations**: Non-blocking I/O for concurrent requests
- **Caching**: Redis reduces load on vlr.gg and improves response times
- **Background Updates**: Cron jobs prevent cache stampedes
- **Connection Pooling**: httpx2 client reuse for efficient HTTP requests

## Scalability

- **Horizontal Scaling**: Stateless design allows multiple instances
- **Redis Clustering**: Cache can be scaled independently
- **Job Distribution**: arq supports multiple workers
- **Rate Limiting**: Respect vlr.gg limits to avoid bans

## Security

- **Input Validation**: Pydantic models prevent malformed data
- **HTTPS**: Secure communication with vlr.gg
- **API Keys**: Optional authentication for sensitive endpoints
- **Error Handling**: Generic error responses prevent information leakage

## Monitoring

- **Logging**: Structured logging with context
- **Metrics**: FastAPI middleware for request metrics
- **Health Checks**: `/health` endpoint for monitoring
- **Error Tracking**: Sentry integration for error reporting

## Deployment

Production runs as two systemd user services, installed by
`scripts/install-systemd-user.sh` and updated by `scripts/deploy.sh`. A `Dockerfile`
is also available.

- The web service (`deploy/systemd/val-esports-backend.service`) runs Gunicorn with the
  `uvicorn_worker.UvicornWorker` adapter and one web worker on `gunicorn.sock`.
- The cron worker (`deploy/systemd/val-esports-backend-worker.service`) runs
  `python -m app.cron`: the arq jobs in one process of their own, so the number of web
  workers never changes how many schedulers run. It exits cleanly when no cron job is
  enabled.
- Crons and requests share state only through Redis and PostgreSQL. Each process opens
  its own HTTP client, database pool, Redis pool, and APNs and Firebase clients
  (`app/core/lifecycle.py`). The web process needs the push clients too: tracker score
  pushes and instant starts are sent from requests.
- Neither process migrates the database. `python -m app.db.migrations` changes nothing
  at head and waits for another run in progress, so it runs wherever code could
  otherwise start on a schema older than itself: in the installer before any service is
  touched, in the web unit before a start (`ExecStartPre`) and before a reload (the
  first `ExecReload`), and in the worker unit before a start. A migration that fails
  during a deploy stops it in the installer, with the old web process and the old
  worker still running. One that fails at boot keeps that unit down. Either failure
  is reported to Sentry.
- A deploy reloads the web service (Gunicorn starts a worker with the new code, then
  gracefully stops the old one) and restarts the cron worker. The restart cancels the
  jobs that are running. arq gives a cron job one try, so a cancelled run is not
  repeated; the job runs again at its next scheduled time.
- Gunicorn replaces a worker that stops heartbeating for 60 seconds; this is not a
  maximum duration for an async request. Graceful shutdown has a 60-second Gunicorn
  deadline inside systemd's 90-second stop deadline.
- The app loads configuration from `.env`. The installer syncs the locked
  dependencies, development group included, migrates, installs and enables both units,
  reloads the web service, and restarts the worker. Both start from the venv's
  executables directly, without syncing dependencies. A changed web unit restarts the
  web service instead of reloading it, so server-command changes take effect.
- A deploy that changes the schema of a cached model must purge the application cache
  by hand before the service reloads; cached payloads are validated strictly on read,
  so an old-schema entry raises until it expires. `ci.yml` fails on such a change as a
  reminder (see [Cache Invalidation](caching.md#cache-invalidation) and
  [AGENTS.md: Caching](../AGENTS.md#caching)).
- VLR renders match times in the zone of the address a request arrives from, and every
  parsed time is read as `TIMEZONE` (`app/utils.py`). Each `HTTP_LOCAL_ADDRESSES` entry
  must therefore egress where `TIMEZONE` holds. One address once geolocated elsewhere and
  wrote match times 10.5 hours out, alternating as requests rotated across the pool; the
  egress was rotated rather than the setting changed, because the other addresses render
  the configured zone correctly.
- The Unix socket keeps its `0666` mode for Nginx; restrict access with the
  containing directory's permissions or ACLs. Other files are created owner-only
  (`UMask=0077`). Proxy-header trust is unchanged, so verify Nginx can connect before
  changing socket permissions or trusting forwarded headers from all peers.
- The arq supervisor (`app/cron/worker.py`) reconnects after Redis restarts without
  restarting the worker process. The number of web workers remains an open decision.
- GitHub Actions runs the offline tests (`ci.yml`), scheduled live parser checks
  (`parser-health.yml`), and builds the Docker image to
  `ghcr.io/akhilnarang/vlrgg-scraper` (`build-docker-image.yml`). The systemd deploy
  is run by hand.

## Development Workflow

1. **Local Development**: `uv run python -m app.db.migrations`, then `uv run fastapi dev`
   with auto-reload; `uv run python -m app.cron` in a second terminal runs the cron jobs
2. **Testing**: see [testing.md](testing.md)
3. **Linting**: `uv run ruff check` and `uv run ty check`
4. **Documentation**: Auto-generated OpenAPI docs
5. **Deployment**: `scripts/deploy.sh`, or the Docker image (see [Deployment](#deployment))

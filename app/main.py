import socket
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import sentry_sdk
from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.gzip import GZipMiddleware

from app import exceptions, extensions, i18n
from app.api import deps
from app.api.v1.api import router
from app.api.v1.endpoints.internal import router as internal_router
from app.api.v1.endpoints.video import router as video_router
from app.api.v2.api import router as api_v2_router
from app.core.config import settings
from app.core.lifecycle import open_connections
from app.core.observability import configure_logging, init_sentry
from app.services import insights
from app.web.media import router as media_router

configure_logging()
init_sentry()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator:
    async with open_connections():
        try:
            yield
        finally:
            # Generations outliving their requests use Redis and the database, which close after this.
            await insights.stop_generations()


app = FastAPI(
    title="Scraper",
    description="Scraper for VLR.gg that exposes a REST API for some data available there",
    lifespan=lifespan,
)
app.add_middleware(GZipMiddleware, minimum_size=500)  # type: ignore[arg-type]
exceptions.register_exception_handlers(app)

_HOSTNAME = socket.gethostname()


@app.middleware("http")
async def add_server_name_header(request: Request, call_next: Callable) -> Response:
    response = await call_next(request)
    response.headers["X-Server"] = _HOSTNAME
    return response


app.middleware("http")(i18n.localize_response)


app.include_router(media_router)

for extension in extensions.loaded():
    if extension.router is not None:
        router.include_router(extension.router)

if settings.API_KEYS:
    print("Got API keys", settings.API_KEYS.keys())
    app.include_router(router, prefix="/api/v1", dependencies=[Depends(deps.verify_token)])
    app.include_router(api_v2_router, prefix="/api/v2", dependencies=[Depends(deps.verify_token)])
else:
    app.include_router(router, prefix="/api/v1")
    app.include_router(api_v2_router, prefix="/api/v2")
    sentry_sdk.set_tag("api_key", "Unauthenticated")

if settings.ENABLE_LIVE_PUSH and settings.VIDEO_TOKEN_FILE:
    app.include_router(video_router, prefix="/api/v1/video", dependencies=[Depends(deps.verify_video_token)])

if settings.ENABLE_ID_MAPPING:
    app.include_router(internal_router, prefix="/api/v1/internal", dependencies=[Depends(deps.verify_internal_token)])

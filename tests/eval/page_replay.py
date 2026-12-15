"""Record and replay of upstream page requests, so an eval run never loads the scraped site.

Every real request of the HTTP library passes ``AsyncHTTPTransport.handle_async_request``; this module
replaces it for the page host only. ``replay`` serves saved responses and fails a URL it does not hold.
``record`` fetches a missing URL once, throttled and capped, and saves it.

Saved pages are committed: ``index.json`` maps each URL to its status, headers, and gzipped body file.
The log of live requests and the stop marker are local state and are not.
"""

import asyncio
import contextlib
import contextvars
import gzip
import hashlib
import json
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from unittest.mock import patch

import httpx2

PAGE_HOST = "vlr.gg"
DEFAULT_DIRECTORY = Path(__file__).parent / "fixtures" / "pages"
DEFAULT_STATE_DIRECTORY = Path(__file__).parent / ".recording"
MIN_INTERVAL_SECONDS = 3.0
MAX_LIVE_REQUESTS = 80
# A redirect is an answer, not a refusal; anything else ends the recording.
ACCEPTED_STATUSES = {200, 301, 302, 307, 308}
_KEPT_HEADERS = ("content-type", "location")


class Mode(StrEnum):
    """How page requests are answered."""

    REPLAY = "replay"
    RECORD = "record"


class ReplayMissError(Exception):
    """A page was requested in replay mode that the recording does not hold."""


class RecordingStoppedError(Exception):
    """Recording may not send another request: the cap is reached or the site refused one."""


@dataclass
class PageUse:
    """The page requests of one case."""

    live: int = 0
    replayed: int = 0
    missing: list[str] = field(default_factory=list)


current_use: contextvars.ContextVar[PageUse | None] = contextvars.ContextVar("eval_page_use", default=None)


_THREAD = b'<div class="post-container"'
_DIV_TAG = re.compile(rb"<(/?)div\b[^>]*>")


def _key(url: str) -> str:
    """Give the key a URL is recorded under; the site's search ignores case, so its recordings do too.

    :param url: Requested URL.
    :return: Recording key.
    """
    return url.lower() if httpx2.URL(url).path == "/search" else url


def without_comments(body: bytes) -> bytes:
    """Cut a match page's forum thread, which names site users and is never parsed.

    :param body: Page HTML.
    :return: The page without its ``post-container`` element, or unchanged if it has none.
    """
    start = body.find(_THREAD)
    if start == -1:
        return body
    depth, at = 0, start
    for tag in _DIV_TAG.finditer(body, start):
        depth += -1 if tag.group(1) else 1
        at = tag.end()
        if depth == 0:
            break
    return body[:start] + body[at:]


class PageStore:
    """Saved page responses keyed by URL, with the log of every live request ever sent for them."""

    def __init__(
        self,
        directory: Path = DEFAULT_DIRECTORY,
        state_directory: Path = DEFAULT_STATE_DIRECTORY,
        mode: Mode = Mode.REPLAY,
        min_interval: float = MIN_INTERVAL_SECONDS,
        max_live_requests: int = MAX_LIVE_REQUESTS,
    ) -> None:
        self.directory = directory
        self.mode = mode
        self.min_interval = min_interval
        self.max_live_requests = max_live_requests
        self._gate = asyncio.Lock()
        # live requests this store sent, for a run to prove it sent none
        self.live_requests_sent = 0
        self._index_path = directory / "index.json"
        saved = json.loads(self._index_path.read_text()) if self._index_path.exists() else {}
        self._index: dict[str, dict] = {_key(url): entry for url, entry in saved.items()}
        self._log = state_directory / "live_requests.jsonl"
        self._stop = state_directory / "STOPPED"

    def urls(self) -> list[str]:
        """List the URLs the recording holds.

        :return: Recorded URLs.
        """
        return sorted(self._index)

    def live_requests(self) -> list[dict]:
        """Read every live request sent while recording into this directory.

        :return: One entry per request, oldest first.
        """
        if not self._log.exists():
            return []
        return [json.loads(line) for line in self._log.read_text().splitlines() if line]

    def _saved(self, request: httpx2.Request) -> httpx2.Response | None:
        saved = self._index.get(_key(str(request.url)))
        if saved is None:
            return None
        body = gzip.decompress((self.directory / saved["file"]).read_bytes())
        return httpx2.Response(saved["status"], headers=saved["headers"], content=body, request=request)

    def _save(self, url: str, status: int, headers: dict[str, str], body: bytes) -> None:
        name = f"{hashlib.sha256(url.encode()).hexdigest()[:20]}.html.gz"
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / name).open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as packed:
            packed.write(body)
        self._index[_key(url)] = {"file": name, "status": status, "headers": headers}
        self._index_path.write_text(json.dumps(dict(sorted(self._index.items())), indent=1) + "\n")

    async def _fetch(self, send, transport, request: httpx2.Request) -> httpx2.Response:
        """Send one live request, at most one at a time and no sooner than the interval after the last.

        :param send: The transport's real request method.
        :param transport: The transport the request was made on.
        :param request: Outgoing page request.
        :return: The response, saved for replay.
        :raises RecordingStoppedError: If the cap is reached or the site answered with a refusal.
        """
        url = str(request.url)
        async with self._gate:
            # Another request for this page may have saved it while this one waited.
            if (saved := self._saved(request)) is not None:
                return saved
            sent = self.live_requests()
            if self._stop.exists():
                raise RecordingStoppedError(f"recording stopped earlier: {self._stop.read_text().strip()}")
            if len(sent) >= self.max_live_requests:
                raise RecordingStoppedError(f"live request cap of {self.max_live_requests} reached")
            if sent and (wait := sent[-1]["at"] + self.min_interval - time.time()) > 0:
                await asyncio.sleep(wait)
            self._log.parent.mkdir(parents=True, exist_ok=True)
            try:
                response = await send(transport, request)
                body = await response.aread()
                await response.aclose()
            except httpx2.HTTPError as error:
                self._stop.write_text(f"{type(error).__name__} on {url}\n")
                with self._log.open("a") as log:
                    log.write(json.dumps({"at": time.time(), "url": url, "status": type(error).__name__}) + "\n")
                raise RecordingStoppedError(f"{type(error).__name__} on {url}") from error
            with self._log.open("a") as log:
                log.write(json.dumps({"at": time.time(), "url": url, "status": response.status_code}) + "\n")
            if response.status_code not in ACCEPTED_STATUSES:
                self._stop.write_text(f"status {response.status_code} on {url}\n")
                raise RecordingStoppedError(f"status {response.status_code} on {url}")
            headers = {name: response.headers[name] for name in _KEPT_HEADERS if name in response.headers}
            body = without_comments(body)
            self._save(url, response.status_code, headers, body)
            self.live_requests_sent += 1
        return httpx2.Response(response.status_code, headers=headers, content=body, request=request)

    async def answer(self, send, transport, request: httpx2.Request) -> httpx2.Response:
        """Answer one request of the HTTP library.

        :param send: The transport's real request method.
        :param transport: The transport the request was made on.
        :param request: Outgoing request.
        :return: The saved, recorded, or (for other hosts) real response.
        :raises ReplayMissError: In replay mode, for a page the recording does not hold.
        :raises RecordingStoppedError: In record mode, when no further live request may be sent.
        """
        if not request.url.host.endswith(PAGE_HOST):
            return await send(transport, request)
        use = current_use.get()
        if (saved := self._saved(request)) is not None:
            if use is not None:
                use.replayed += 1
            return saved
        if self.mode is Mode.REPLAY:
            if use is not None:
                use.missing.append(str(request.url))
            raise ReplayMissError(f"not in the recording: {request.url}")
        try:
            response = await self._fetch(send, transport, request)
        except RecordingStoppedError:
            if use is not None:
                use.missing.append(str(request.url))
            raise
        if use is not None:
            use.live += 1
        return response


@contextlib.contextmanager
def page_requests(store: PageStore) -> Iterator[None]:
    """Route every page request of the process through a store while the block runs.

    :param store: Recording to answer from.
    :return: Context manager.
    """
    send = httpx2.AsyncHTTPTransport.handle_async_request

    async def handle_async_request(self, request):
        return await store.answer(send, self, request)

    def handle_request(self, request):
        # The app fetches pages asynchronously; a synchronous page request would bypass the store.
        if request.url.host.endswith(PAGE_HOST):
            raise ReplayMissError(f"synchronous page request: {request.url}")
        return sync_send(self, request)

    sync_send = httpx2.HTTPTransport.handle_request
    with (
        patch.object(httpx2.AsyncHTTPTransport, "handle_async_request", handle_async_request),
        patch.object(httpx2.HTTPTransport, "handle_request", handle_request),
    ):
        yield

"""HTTP access shared by every remote adapter: timeouts, retries with backoff, clear errors.

Public data services in Brazil answer slowly or briefly fail more often than
commercial APIs, so every request goes through :class:`HttpClient`, which:

* retries connection errors, timeouts and HTTP 429/500/502/503/504 with
  exponential backoff, honouring ``Retry-After`` when the server sends it;
* fails fast on the other 4xx answers, which retrying cannot fix;
* turns every final failure into :class:`~geosuite.exceptions.DataSourceError`
  with the URL and the reason, so the CLI prints one ``[ERRO]`` line.

A server with unusual needs gets its own transport for its origin only
(``mounts``): the SICAR GeoServer, for example, needs a TLS cipher suite that
Python leaves out by default (:mod:`geosuite.adapters.sicar.geoserver`), and
every other host keeps the defaults.

Example:
    >>> from geosuite.adapters.http import HttpClient
    >>> with HttpClient(timeout_s=10) as http:  # doctest: +SKIP
    ...     records = http.get_json("https://servicodados.ibge.gov.br/api/v1/localidades/regioes")
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from types import TracebackType
from typing import Any, Protocol, Self

import httpx

from geosuite import __version__
from geosuite.exceptions import DataSourceError
from geosuite.log import get_logger

log = get_logger(__name__)

USER_AGENT = (
    f"geosuite/{__version__} (+https://github.com/PedroLuizskt/Geospatial-Automation-Suite)"
)
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER_S = 60.0
MAX_CONNECT_TIMEOUT_S = 10.0

type QueryParams = Mapping[str, str | int | float]


class HttpGetter(Protocol):
    """What the data adapters need from an HTTP client (lets tests pass a fake)."""

    def get_bytes(self, url: str, *, params: QueryParams | None = None) -> bytes:
        """Return the body of a successful ``GET``."""
        ...


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """How many times to retry and how long to wait between attempts.

    The wait doubles at each attempt (``base``, ``2 * base``, ``4 * base``...) up
    to ``max_delay_s``. It is deterministic on purpose: one user runs one CLI,
    so there is no crowd of clients to de-synchronize with random jitter.

    Attributes:
        retries: Extra attempts after the first one (0 disables retries).
        base_delay_s: Wait before the first retry, in seconds.
        max_delay_s: Upper bound for any single wait, in seconds.
    """

    retries: int = 3
    base_delay_s: float = 0.5
    max_delay_s: float = 8.0

    def __post_init__(self) -> None:
        """Reject negative counts and delays."""
        if self.retries < 0 or self.base_delay_s < 0 or self.max_delay_s < 0:
            raise ValueError("Retry counts and delays must not be negative")

    def delay(self, attempt: int, retry_after_s: float | None = None) -> float:
        """Return how long to wait after failed attempt number ``attempt`` (1-based).

        Args:
            attempt: The attempt that just failed, starting at 1.
            retry_after_s: Wait requested by the server, if any; it takes
                precedence and is capped at :data:`MAX_RETRY_AFTER_S`.

        Returns:
            The wait in seconds.
        """
        if retry_after_s is not None:
            return min(max(retry_after_s, 0.0), MAX_RETRY_AFTER_S)
        exponential: float = self.base_delay_s * 2 ** (attempt - 1)
        return min(exponential, self.max_delay_s)


def _retry_after_seconds(response: httpx.Response, now: datetime | None = None) -> float | None:
    """Read ``Retry-After`` as seconds; it may be a number or an HTTP date."""
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    raw = raw.strip()
    try:
        return float(raw)
    except ValueError:
        pass
    try:
        moment = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return (moment - (now or datetime.now(UTC))).total_seconds()


class HttpClient:
    """Synchronous HTTP client with timeouts, retries and ``DataSourceError`` on failure."""

    def __init__(  # noqa: PLR0913 - one argument per setting of the client
        self,
        *,
        timeout_s: float = 30.0,
        retry: RetryPolicy | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        user_agent: str = USER_AGENT,
        mounts: Mapping[str, httpx.BaseTransport] | None = None,
    ) -> None:
        """Open a connection pool.

        Args:
            timeout_s: Read timeout per attempt, in seconds. The connect timeout is
                the smaller of this value and 10 s.
            retry: Retry policy; ``RetryPolicy()`` retries three times.
            transport: Custom httpx transport. Only tests should need it.
            sleep: Function used to wait between attempts (tests pass a recorder).
            user_agent: ``User-Agent`` header; identifies the project to data providers.
            mounts: Transports for some origins only (``"https://host"`` -> transport);
                the others use ``transport`` or the default.
        """
        self._retry = retry if retry is not None else RetryPolicy()
        self._sleep = sleep
        self._client = httpx.Client(
            headers={"User-Agent": user_agent},
            timeout=httpx.Timeout(timeout_s, connect=min(timeout_s, MAX_CONNECT_TIMEOUT_S)),
            follow_redirects=True,
            transport=transport,
            mounts=dict(mounts) if mounts else None,
        )

    @property
    def retry(self) -> RetryPolicy:
        """The retry policy in use."""
        return self._retry

    def get(self, url: str, *, params: QueryParams | None = None) -> httpx.Response:
        """Send a ``GET`` and return the successful response.

        Args:
            url: Absolute URL.
            params: Query parameters appended to the URL.

        Returns:
            A response with a 2xx status.

        Raises:
            DataSourceError: After the last attempt fails, or at once for a 4xx
                answer that retrying cannot fix (400, 401, 403, 404...).
        """
        attempts = self._retry.retries + 1
        target = str(httpx.URL(url, params=dict(params) if params else None))
        for attempt in range(1, attempts + 1):
            try:
                response = self._client.get(url, params=dict(params) if params else None)
            except httpx.TransportError as exc:
                reason = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                if attempt == attempts:
                    raise DataSourceError(
                        f"GET {target} failed after {attempts} attempt(s): {reason}"
                    ) from exc
                self._wait(target, reason, attempt, attempts, None)
                continue
            if response.status_code in RETRYABLE_STATUS and attempt < attempts:
                reason = f"HTTP {response.status_code}"
                self._wait(target, reason, attempt, attempts, _retry_after_seconds(response))
                continue
            if response.is_error:
                raise DataSourceError(
                    f"GET {target} answered HTTP {response.status_code} "
                    f"{response.reason_phrase}".rstrip()
                    + (f" after {attempt} attempt(s)" if attempt > 1 else "")
                )
            return response
        raise AssertionError("unreachable: the loop returns or raises")  # pragma: no cover

    def get_bytes(self, url: str, *, params: QueryParams | None = None) -> bytes:
        """Return the body of a successful ``GET`` (see :meth:`get`)."""
        return self.get(url, params=params).content

    def get_json(self, url: str, *, params: QueryParams | None = None) -> Any:
        """Return the decoded JSON body of a successful ``GET``.

        Raises:
            DataSourceError: If the request fails or the body is not valid JSON.
        """
        response = self.get(url, params=params)
        try:
            return json.loads(response.content)
        except ValueError as exc:
            raise DataSourceError(f"GET {response.url} answered invalid JSON: {exc}") from exc

    def close(self) -> None:
        """Close the connection pool."""
        self._client.close()

    def __enter__(self) -> Self:
        """Use the client as a context manager that closes the pool on exit."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the connection pool."""
        self.close()

    def _wait(
        self,
        target: str,
        reason: str,
        attempt: int,
        attempts: int,
        retry_after_s: float | None,
    ) -> None:
        delay = self._retry.delay(attempt, retry_after_s)
        log.warning(
            "GET %s failed (%s); retry %d/%d in %.1f s",
            target,
            reason,
            attempt,
            attempts - 1,
            delay,
        )
        self._sleep(delay)

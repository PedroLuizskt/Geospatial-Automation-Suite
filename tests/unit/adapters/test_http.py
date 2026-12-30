from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest
import respx

from geosuite import __version__
from geosuite.adapters.http import (
    MAX_RETRY_AFTER_S,
    HttpClient,
    RetryPolicy,
    _retry_after_seconds,
)
from geosuite.exceptions import DataSourceError

URL = "https://api.example.test/data"


class SleepRecorder:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def sleeps() -> SleepRecorder:
    return SleepRecorder()


def _client(sleeps: SleepRecorder, retries: int = 3) -> HttpClient:
    return HttpClient(timeout_s=5, retry=RetryPolicy(retries=retries), sleep=sleeps)


# --- retry policy -------------------------------------------------------------
def test_backoff_doubles_up_to_the_cap() -> None:
    policy = RetryPolicy(retries=6, base_delay_s=0.5, max_delay_s=3.0)
    assert [policy.delay(attempt) for attempt in range(1, 6)] == [0.5, 1.0, 2.0, 3.0, 3.0]


def test_retry_after_wins_and_is_capped() -> None:
    policy = RetryPolicy()
    assert policy.delay(1, retry_after_s=7.0) == 7.0
    assert policy.delay(1, retry_after_s=-3.0) == 0.0
    assert policy.delay(1, retry_after_s=3600.0) == MAX_RETRY_AFTER_S


def test_negative_policy_values_are_rejected() -> None:
    with pytest.raises(ValueError, match="must not be negative"):
        RetryPolicy(retries=-1)


@pytest.mark.parametrize(
    ("header", "expected"),
    [("12", 12.0), ("1.5", 1.5), ("soon", None)],
)
def test_retry_after_header_in_seconds(header: str, expected: float | None) -> None:
    response = httpx.Response(503, headers={"Retry-After": header})
    assert _retry_after_seconds(response) == expected


def test_retry_after_header_as_http_date() -> None:
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    later = format_datetime(now + timedelta(seconds=30), usegmt=True)
    response = httpx.Response(503, headers={"Retry-After": later})
    assert _retry_after_seconds(response, now=now) == pytest.approx(30.0)


def test_naive_http_date_is_read_as_utc() -> None:
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    response = httpx.Response(503, headers={"Retry-After": "Wed, 02 Dec 2026 12:00:20 -0000"})
    assert _retry_after_seconds(response, now=now) == pytest.approx(20.0)


def test_missing_retry_after_header() -> None:
    assert _retry_after_seconds(httpx.Response(503)) is None


# --- requests -------------------------------------------------------------------
@respx.mock
def test_success_returns_the_body_and_identifies_the_project(sleeps: SleepRecorder) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, json={"ok": True}))
    with _client(sleeps) as http:
        assert http.get_json(URL) == {"ok": True}
        assert http.get_bytes(URL) == b'{"ok":true}'
    assert route.calls[0].request.headers["User-Agent"].startswith(f"geosuite/{__version__}")
    assert sleeps.calls == []


@respx.mock
def test_query_parameters_are_sent(sleeps: SleepRecorder) -> None:
    route = respx.get(URL, params={"formato": "x", "qualidade": "maxima"}).mock(
        return_value=httpx.Response(200, text="ok")
    )
    with _client(sleeps) as http:
        assert http.get_bytes(URL, params={"formato": "x", "qualidade": "maxima"}) == b"ok"
    assert route.called


@respx.mock
def test_server_errors_are_retried_with_backoff(
    sleeps: SleepRecorder, caplog: pytest.LogCaptureFixture
) -> None:
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(502), httpx.Response(200, text="ok")]
    )
    with caplog.at_level(logging.WARNING, logger="geosuite"), _client(sleeps) as http:
        assert http.get_bytes(URL) == b"ok"
    assert route.call_count == 3
    assert sleeps.calls == [0.5, 1.0]
    assert "retry 1/3" in caplog.text
    assert "HTTP 503" in caplog.text


@respx.mock
def test_retry_after_is_honoured(sleeps: SleepRecorder) -> None:
    respx.get(URL).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200)]
    )
    with _client(sleeps) as http:
        http.get(URL)
    assert sleeps.calls == [7.0]


@respx.mock
def test_exhausted_retries_raise_data_source_error(sleeps: SleepRecorder) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    with _client(sleeps, retries=2) as http, pytest.raises(DataSourceError) as excinfo:
        http.get(URL)
    assert route.call_count == 3
    assert "HTTP 503" in str(excinfo.value)
    assert "after 3 attempt(s)" in str(excinfo.value)


@respx.mock
def test_client_errors_fail_fast(sleeps: SleepRecorder) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(404))
    with _client(sleeps) as http, pytest.raises(DataSourceError, match="HTTP 404 Not Found"):
        http.get(URL, params={"id": 9})
    assert route.call_count == 1
    assert sleeps.calls == []


@respx.mock
def test_connection_errors_are_retried_then_reported(sleeps: SleepRecorder) -> None:
    route = respx.get(URL).mock(side_effect=httpx.ConnectError("name not resolved"))
    with _client(sleeps, retries=1) as http, pytest.raises(DataSourceError) as excinfo:
        http.get(URL)
    assert route.call_count == 2
    assert sleeps.calls == [0.5]
    message = str(excinfo.value)
    assert "failed after 2 attempt(s)" in message
    assert "ConnectError: name not resolved" in message


@respx.mock
def test_timeouts_without_message_are_named(sleeps: SleepRecorder) -> None:
    respx.get(URL).mock(side_effect=httpx.ReadTimeout(""))
    with _client(sleeps, retries=0) as http, pytest.raises(DataSourceError, match=r"ReadTimeout$"):
        http.get(URL)
    assert sleeps.calls == []


@respx.mock
def test_invalid_json_is_a_data_source_error(sleeps: SleepRecorder) -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, text="<html>maintenance</html>"))
    with _client(sleeps) as http, pytest.raises(DataSourceError, match="invalid JSON"):
        http.get_json(URL)


def test_retry_policy_is_exposed(sleeps: SleepRecorder) -> None:
    with _client(sleeps, retries=5) as http:
        assert http.retry.retries == 5


# --- transports per origin ----------------------------------------------------
def test_a_mounted_transport_serves_only_its_origin(sleeps: SleepRecorder) -> None:
    def special(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"mounted:" + request.url.path.encode())

    def default(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, content=b"default")

    with HttpClient(
        retry=RetryPolicy(retries=0),
        sleep=sleeps,
        transport=httpx.MockTransport(default),
        mounts={"https://special.example.test": httpx.MockTransport(special)},
    ) as http:
        assert http.get_bytes("https://special.example.test/ows") == b"mounted:/ows"
        assert http.get_bytes(URL) == b"default"

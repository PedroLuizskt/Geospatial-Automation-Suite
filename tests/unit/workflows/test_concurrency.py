from __future__ import annotations

import threading
import time
from collections.abc import Callable

import pytest

from geosuite.exceptions import DataSourceError
from geosuite.workflows.concurrency import THREAD_PREFIX, Outcome, run_all


def after(seconds: float, value: str) -> Callable[[], str]:
    def task() -> str:
        time.sleep(seconds)
        return value

    return task


def failing(error: Exception) -> Callable[[], str]:
    def task() -> str:
        raise error

    return task


def test_outcomes_keep_the_order_of_the_tasks() -> None:
    tasks = [("slow", after(0.05, "a")), ("quick", after(0.0, "b")), ("mid", after(0.02, "c"))]
    outcomes = run_all(tasks, workers=3)
    assert [(item.key, item.value) for item in outcomes] == [
        ("slow", "a"),
        ("quick", "b"),
        ("mid", "c"),
    ]
    assert all(item.ok for item in outcomes)
    assert outcomes[0].seconds >= 0.04


def test_expected_failures_stay_in_their_outcome() -> None:
    down = DataSourceError("WFS down")
    period = ValueError("no clear scene")
    outcomes = run_all(
        [("a", failing(down)), ("b", after(0.0, "ok")), ("c", failing(period))], workers=2
    )
    assert [item.error for item in outcomes] == [down, None, period]
    assert [item.ok for item in outcomes] == [False, True, False]
    assert outcomes[0].value is None


@pytest.mark.parametrize("workers", [1, 3])
def test_strict_raises_the_first_failure(workers: int) -> None:
    tasks = [("a", after(0.0, "a")), ("b", failing(DataSourceError("b failed")))]
    with pytest.raises(DataSourceError, match="b failed"):
        run_all([*tasks, ("c", after(0.0, "c"))], workers=workers, strict=True)


@pytest.mark.parametrize("workers", [1, 2])
def test_bugs_are_raised_as_they_are(workers: int) -> None:
    with pytest.raises(RuntimeError, match="bug"):
        run_all([("a", failing(RuntimeError("bug"))), ("b", after(0.0, "b"))], workers=workers)


def test_one_worker_runs_in_this_thread_and_more_in_named_threads() -> None:
    def where() -> str:
        return threading.current_thread().name

    alone = run_all([("a", where), ("b", where)], workers=1)
    assert {item.value for item in alone} == {threading.current_thread().name}
    single = run_all([("a", where)], workers=4)
    assert single[0].value == threading.current_thread().name
    pooled = run_all([("a", where), ("b", where)], workers=2)
    assert all(str(item.value).startswith(THREAD_PREFIX) for item in pooled)
    assert run_all([], workers=4) == []


def test_outcome_defaults() -> None:
    outcome: Outcome[int] = Outcome("x")
    assert outcome.ok
    assert outcome.value is None
    assert outcome.seconds == 0.0

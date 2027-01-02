"""Run independent tasks at the same time, in a stable order, each failure kept apart.

The analyses of a dossier wait on the network (Earth Engine, the IBGE and ANA
feature services, the SICAR), not on the processor, so a few threads measure
several themes in the time of one. :func:`run_all` runs tasks in a thread
pool and returns one :class:`Outcome` per task, in the order given whatever
order they finish in. An expected failure (a
:class:`~geosuite.exceptions.GeoSuiteError`, or a ``ValueError`` such as a month
without a clear scene) stays inside its outcome, so one theme that fails does
not stop the others; ``strict=True`` raises the first one instead. Anything
else is a bug and is raised as is. With one worker the tasks run one after the
other in the calling thread, which keeps tracebacks and logs simple.

Drawing is not a task for this module: matplotlib is not thread-safe, so
pages are drawn on one thread from the measured results.

Example:
    >>> outcomes = run_all([("a", lambda: 1), ("b", lambda: int("x"))], workers=2)
    >>> [(item.key, item.value, type(item.error).__name__) for item in outcomes]
    [('a', 1, 'NoneType'), ('b', None, 'ValueError')]
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Final

from geosuite.exceptions import GeoSuiteError

THREAD_PREFIX: Final = "geosuite"

type Failure = GeoSuiteError | ValueError
"""A failure a task may end with without stopping the others."""


@dataclass(frozen=True, slots=True)
class Outcome[T]:
    """How one task ended.

    Attributes:
        key: Name of the task.
        value: What it returned; ``None`` when it failed.
        error: Why it failed; ``None`` when it succeeded.
        seconds: How long it ran.
    """

    key: str
    value: T | None = None
    error: Failure | None = None
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        """The task returned a value."""
        return self.error is None


def _timed[T](key: str, task: Callable[[], T]) -> Outcome[T]:
    """Run ``task``, keeping an expected failure and the time it took."""
    start = time.perf_counter()
    try:
        value = task()
    except (GeoSuiteError, ValueError) as exc:
        return Outcome(key, error=exc, seconds=time.perf_counter() - start)
    return Outcome(key, value=value, seconds=time.perf_counter() - start)


def run_all[T](
    tasks: Sequence[tuple[str, Callable[[], T]]], *, workers: int = 4, strict: bool = False
) -> list[Outcome[T]]:
    """Run every task, up to ``workers`` at a time, and return their outcomes in order.

    Args:
        tasks: ``(key, task)`` pairs; a task takes no argument.
        workers: Threads at most; 1 runs the tasks one by one in this thread.
        strict: Raise the first expected failure (tasks not yet started are
            cancelled) instead of keeping it in its outcome.

    Returns:
        One outcome per task, in the order of ``tasks``.

    Raises:
        GeoSuiteError: With ``strict``, the first failure.
        ValueError: With ``strict``, the first failure.
        Exception: Whatever unexpected error a task raised.
    """
    if workers <= 1 or len(tasks) <= 1:
        outcomes: list[Outcome[T]] = []
        for key, task in tasks:
            outcome = _timed(key, task)
            if strict and outcome.error is not None:
                raise outcome.error
            outcomes.append(outcome)
        return outcomes
    executor = ThreadPoolExecutor(
        max_workers=min(workers, len(tasks)), thread_name_prefix=THREAD_PREFIX
    )
    futures: list[Future[Outcome[T]]] = [executor.submit(_timed, key, task) for key, task in tasks]
    try:
        outcomes = []
        for future in futures:
            outcome = future.result()
            if strict and outcome.error is not None:
                raise outcome.error
            outcomes.append(outcome)
        return outcomes
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

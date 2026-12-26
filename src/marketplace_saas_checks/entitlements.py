"""Bounded re-read for a value that can lag the notification announcing it.

An entitlement read made about a second after an ``entitlement-updated``
notification has been seen to return the previous value. The notification is
published once, so an early read that is taken at face value loses the change.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Generic, Iterable, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class ReadResult(Generic[T]):
    value: T
    changed: bool
    attempts: int


def read_until_changed(
    fetch: Callable[[], T],
    current_value: T,
    delays: Iterable[float] = (2, 4, 8),
    sleep: Callable[[float], None] = time.sleep,
) -> ReadResult[T]:
    """Call ``fetch`` until it returns something other than ``current_value``.

    Reads once immediately, then once after each delay, and stops at the first
    value that differs. If every read equals ``current_value`` the last value
    is returned with ``changed=False``. That outcome is normal: a renewal
    notifies with an unchanged value.

    This narrows the window, it does not close it. Run a periodic
    reconciliation of every stored value as the real safety net. Keep the sum
    of ``delays`` well inside the Lambda timeout.

    Exceptions from ``fetch`` propagate.
    """
    value = fetch()
    attempts = 1
    if value != current_value:
        return ReadResult(value, True, attempts)
    for delay in delays:
        sleep(delay)
        value = fetch()
        attempts += 1
        if value != current_value:
            return ReadResult(value, True, attempts)
    return ReadResult(value, False, attempts)

"""Test helper: wait in real time until a condition is true."""

import asyncio
from collections.abc import Callable


async def wait_until(condition: Callable[[], bool], timeout: float = 5) -> None:
    """Wait until `condition()` is true. Fail with TimeoutError after `timeout` seconds.

    For background work that the test cannot await (a task, a thread, a cleanup).
    """
    async with asyncio.timeout(timeout):
        while not condition():  # noqa: ASYNC110  (the one real poll loop)
            await asyncio.sleep(0.01)  # noqa: TID251  (a real wait)

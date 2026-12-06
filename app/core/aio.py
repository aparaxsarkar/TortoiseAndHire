"""Run a coroutine from ordinary (synchronous) code, wherever it is called from.

`asyncio.run` refuses to start inside a running event loop - and the apply worker is always
inside one: the sync Playwright API keeps a loop running for as long as the browser is
connected (a scheduled run found this out: reading forms and drafting answers failed with
`RuntimeError`). In that case the coroutine runs in a short-lived thread of its own, with its
own loop; otherwise this is `asyncio.run`.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
from collections.abc import Coroutine
from typing import Any


def run_sync[T](coroutine: Coroutine[Any, Any, T]) -> T:
    try:
        asyncio.get_running_loop()
    except RuntimeError:  # no loop here: the ordinary case
        return asyncio.run(coroutine)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coroutine).result()

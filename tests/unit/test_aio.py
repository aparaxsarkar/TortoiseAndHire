"""`run_sync` works with and without a running event loop (the worker is always inside one)."""

from __future__ import annotations

import asyncio

from app.core.aio import run_sync


async def _answer() -> int:
    await asyncio.sleep(0)
    return 42


def test_it_runs_a_coroutine_with_no_loop_running() -> None:
    assert run_sync(_answer()) == 42


def test_it_runs_a_coroutine_from_inside_a_running_loop() -> None:
    async def inside() -> int:
        return run_sync(_answer())  # asyncio.run would raise RuntimeError here

    assert asyncio.run(inside()) == 42

"""Shared Hypothesis helpers for the ledger unit tests."""

from hypothesis import strategies as st


def partition(draw: st.DrawFn, total: int, parts: int, minimum: int) -> list[int]:
    """``parts`` random integers, each at least ``minimum``, adding up to ``total``."""
    spare = total - parts * minimum
    cuts = sorted(draw(st.lists(st.integers(0, spare), min_size=parts - 1, max_size=parts - 1)))
    bounds = [0, *cuts, spare]
    return [bounds[i + 1] - bounds[i] + minimum for i in range(parts)]

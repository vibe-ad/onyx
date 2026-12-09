"""Which prunes the delete limits hold, and when an admin's confirmation lets
a prune run past them."""

import pytest

from onyx.background.celery.tasks.pruning import tasks as pruning_tasks
from onyx.background.celery.tasks.pruning.tasks import (
    _prune_hold_reason,
    prune_delete_limit_exceeded,
)


def set_limits(
    monkeypatch: pytest.MonkeyPatch,
    count: int | None = None,
    ratio: float | None = None,
    min_count: int | None = None,
) -> None:
    monkeypatch.setattr(pruning_tasks, "PRUNE_MAX_DELETE_COUNT", count)
    monkeypatch.setattr(pruning_tasks, "PRUNE_MAX_DELETE_RATIO", ratio)
    monkeypatch.setattr(pruning_tasks, "PRUNE_HOLD_MIN_COUNT", min_count)


def test_no_limit_set_never_holds(monkeypatch: pytest.MonkeyPatch) -> None:
    set_limits(monkeypatch)
    assert prune_delete_limit_exceeded(1_000_000, 1_000_000) is None


@pytest.mark.parametrize(
    ("delete_count", "indexed_count", "exceeded"),
    [(100, 1000, False), (101, 1000, True), (101, 0, True)],
)
def test_count_limit(
    monkeypatch: pytest.MonkeyPatch,
    delete_count: int,
    indexed_count: int,
    exceeded: bool,
) -> None:
    set_limits(monkeypatch, count=100)
    reason = prune_delete_limit_exceeded(delete_count, indexed_count)
    assert (reason is not None) is exceeded


@pytest.mark.parametrize(
    ("delete_count", "indexed_count", "min_count", "exceeded"),
    [
        (50, 100, None, False),
        (51, 100, None, True),
        (51, 100, 52, False),
        (52, 100, 52, True),
        (0, 0, None, False),
    ],
)
def test_ratio_limit(
    monkeypatch: pytest.MonkeyPatch,
    delete_count: int,
    indexed_count: int,
    min_count: int | None,
    exceeded: bool,
) -> None:
    set_limits(monkeypatch, ratio=0.5, min_count=min_count)
    reason = prune_delete_limit_exceeded(delete_count, indexed_count)
    assert (reason is not None) is exceeded


@pytest.mark.parametrize(
    ("delete_count", "confirmed", "held"),
    [
        (500, None, True),
        (500, 500, False),
        (550, 500, False),
        (551, 500, True),
        (100, 500, False),
    ],
)
def test_confirmation_allows_up_to_ten_percent_growth(
    monkeypatch: pytest.MonkeyPatch,
    delete_count: int,
    confirmed: int | None,
    held: bool,
) -> None:
    set_limits(monkeypatch, count=10)
    reason = _prune_hold_reason(delete_count, 1000, confirmed)
    assert (reason is not None) is held
    if reason is not None and confirmed is not None:
        assert f"more than the {confirmed} an admin confirmed" in reason

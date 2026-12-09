from datetime import datetime, timedelta, timezone

import pytest

from onyx.background.indexing.checkpointing_utils import continues_same_full_reindex
from onyx.db.enums import IndexingStatus
from onyx.db.models import IndexAttempt

_REQUESTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
_HASH = "config-hash"


def _attempt(
    *,
    from_beginning: bool = True,
    status: IndexingStatus = IndexingStatus.FAILED,
    config_hash: str | None = _HASH,
    full_reindex_requested_at: datetime | None = None,
    prune_after_reindex_requested_at: datetime | None = _REQUESTED_AT,
) -> IndexAttempt:
    return IndexAttempt(
        from_beginning=from_beginning,
        status=status,
        connector_config_hash=config_hash,
        full_reindex_requested_at=full_reindex_requested_at,
        prune_after_reindex_requested_at=prune_after_reindex_requested_at,
    )


def test_retry_of_the_same_request_continues() -> None:
    assert continues_same_full_reindex(_attempt(), _attempt(), _HASH)


def test_retry_of_the_same_full_reindex_request_continues() -> None:
    def full_reindex() -> IndexAttempt:
        return _attempt(
            full_reindex_requested_at=_REQUESTED_AT,
            prune_after_reindex_requested_at=None,
        )

    assert continues_same_full_reindex(full_reindex(), full_reindex(), _HASH)


def test_previous_attempt_without_config_hash_continues() -> None:
    assert continues_same_full_reindex(_attempt(), _attempt(config_hash=None), _HASH)


@pytest.mark.parametrize(
    "status",
    [IndexingStatus.FAILED, IndexingStatus.CANCELED, IndexingStatus.INTERRUPTED],
)
def test_unfinished_statuses_continue(status: IndexingStatus) -> None:
    assert continues_same_full_reindex(_attempt(), _attempt(status=status), _HASH)


def test_no_previous_attempt_starts_fresh() -> None:
    assert not continues_same_full_reindex(_attempt(), None, _HASH)


@pytest.mark.parametrize(
    "status", [IndexingStatus.SUCCESS, IndexingStatus.COMPLETED_WITH_ERRORS]
)
def test_finished_previous_attempt_starts_fresh(status: IndexingStatus) -> None:
    assert not continues_same_full_reindex(_attempt(), _attempt(status=status), _HASH)


def test_incremental_attempts_start_fresh() -> None:
    assert not continues_same_full_reindex(
        _attempt(from_beginning=False), _attempt(), _HASH
    )
    assert not continues_same_full_reindex(
        _attempt(), _attempt(from_beginning=False), _HASH
    )


def test_config_change_starts_fresh() -> None:
    assert not continues_same_full_reindex(
        _attempt(), _attempt(config_hash="other-hash"), _HASH
    )


def test_newer_request_starts_fresh() -> None:
    newer = _attempt(prune_after_reindex_requested_at=_REQUESTED_AT + timedelta(1))
    assert not continues_same_full_reindex(newer, _attempt(), _HASH)


def test_new_request_of_another_kind_starts_fresh() -> None:
    both = _attempt(full_reindex_requested_at=_REQUESTED_AT + timedelta(1))
    assert not continues_same_full_reindex(both, _attempt(), _HASH)


def test_from_beginning_without_a_request_starts_fresh() -> None:
    def manual() -> IndexAttempt:
        return _attempt(prune_after_reindex_requested_at=None)

    assert not continues_same_full_reindex(manual(), manual(), _HASH)

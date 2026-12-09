"""A prune that would delete more than the configured delete limits allow is
held before it deletes anything: no cleanup task, no hierarchy-node pruning.
The hold records why, keeps the beat from running the prune again, and waits
for an admin to confirm or dismiss it. A confirmed prune runs once without
the limits, unless its delete set grew by more than 10%."""

from collections.abc import Generator
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from onyx.background.celery.tasks.pruning import tasks as pruning_tasks
from onyx.configs.constants import OnyxRedisSignals
from onyx.db.connector_edit_requests import request_prune__no_commit
from onyx.db.enums import SyncStatus, SyncType
from onyx.db.models import ConnectorCredentialPair, User
from onyx.db.sync_record import fetch_latest_sync_record
from onyx.error_handling.exceptions import OnyxError
from onyx.redis.redis_connector import RedisConnector
from onyx.redis.redis_connector_prune import RedisConnectorPruneHold
from onyx.redis.redis_pool import get_redis_client
from onyx.server.documents import cc_pair as cc_pair_api
from onyx.server.documents.cc_pair import (
    confirm_held_cc_pair_prune,
    dismiss_held_cc_pair_prune,
    get_held_cc_pair_prune,
)
from shared_configs.contextvars import get_current_tenant_id
from tests.external_dependency_unit.celery.prune_helpers import (
    FanOut,
    cc_pair_with_prune_cleanup,
    prune_status,
    queue_prune,
    run_generator,
)
from tests.external_dependency_unit.conftest import create_test_user, delete_test_user
from tests.external_dependency_unit.indexing_helpers import seed_cc_pair_documents

DOC_COUNT = 20


@pytest.fixture
def cc_pair(
    db_session: Session,
    tenant_context: None,  # noqa: ARG001
) -> Generator[ConnectorCredentialPair, None, None]:
    yield from cc_pair_with_prune_cleanup(db_session)


@pytest.fixture
def doc_ids(db_session: Session, cc_pair: ConnectorCredentialPair) -> list[str]:
    return seed_cc_pair_documents(
        db_session, cc_pair, DOC_COUNT, prefix="prune-hold-", unique=True
    )


@pytest.fixture
def admin(db_session: Session) -> Generator[User, None, None]:
    user = create_test_user(db_session, "prune_hold_admin", is_admin=True)
    yield user
    delete_test_user(db_session, user)
    db_session.commit()


@pytest.fixture
def fan_out(monkeypatch: pytest.MonkeyPatch) -> FanOut:
    return FanOut(monkeypatch)


@pytest.fixture
def held_counter(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    counter = MagicMock()
    monkeypatch.setattr(pruning_tasks, "inc_pruning_held", counter)
    return counter


@pytest.fixture
def hierarchy_pruning(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    prune_nodes = MagicMock()
    monkeypatch.setattr(pruning_tasks, "_prune_hierarchy_nodes", prune_nodes)
    return prune_nodes


def set_limits(
    monkeypatch: pytest.MonkeyPatch,
    *,
    count: int | None = None,
    ratio: float | None = None,
    min_count: int | None = None,
) -> None:
    monkeypatch.setattr(pruning_tasks, "PRUNE_MAX_DELETE_COUNT", count)
    monkeypatch.setattr(pruning_tasks, "PRUNE_MAX_DELETE_RATIO", ratio)
    monkeypatch.setattr(pruning_tasks, "PRUNE_HOLD_MIN_COUNT", min_count)


def listing_without(doc_ids: list[str], removed: int) -> frozenset[str]:
    return frozenset(doc_ids[removed:])


def test_limits_off_never_hold(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    doc_ids: list[str],
    fan_out: FanOut,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_limits(monkeypatch)
    redis_connector = queue_prune(db_session, cc_pair)

    run_generator(cc_pair, monkeypatch)

    assert len(fan_out.sent_kwargs) == len(doc_ids)
    assert not redis_connector.prune.held


@pytest.mark.parametrize(
    ("count", "ratio", "min_count", "removed", "held"),
    [
        (5, None, None, 6, True),
        (5, None, None, 5, False),
        (None, 0.5, None, 11, True),
        (None, 0.5, None, 10, False),
        # The share limit leaves a prune below the minimum count alone.
        (None, 0.5, 12, 11, False),
        (None, 0.5, 11, 11, True),
    ],
)
def test_limits_decide_the_hold(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    doc_ids: list[str],
    fan_out: FanOut,
    hierarchy_pruning: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    count: int | None,
    ratio: float | None,
    min_count: int | None,
    removed: int,
    held: bool,
) -> None:
    set_limits(monkeypatch, count=count, ratio=ratio, min_count=min_count)
    redis_connector = queue_prune(db_session, cc_pair)

    run_generator(cc_pair, monkeypatch, listed_ids=listing_without(doc_ids, removed))

    assert redis_connector.prune.held is held
    assert len(fan_out.sent_kwargs) == (0 if held else removed)
    assert hierarchy_pruning.called is not held


def test_held_prune_deletes_nothing_and_records_why(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    doc_ids: list[str],
    fan_out: FanOut,
    held_counter: MagicMock,
    hierarchy_pruning: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_limits(monkeypatch, count=5)
    request_prune__no_commit(db_session, cc_pair.id)
    db_session.commit()
    db_session.refresh(cc_pair)
    redis_connector = queue_prune(
        db_session, cc_pair, prune_requested_at=cc_pair.prune_requested_at
    )

    run_generator(cc_pair, monkeypatch)

    fan_out.app.send_task.assert_not_called()
    hierarchy_pruning.assert_not_called()
    assert not redis_connector.prune.fenced
    hold = redis_connector.prune.hold
    assert hold is not None
    assert (hold.delete_count, hold.indexed_count) == (DOC_COUNT, DOC_COUNT)
    assert hold.sample_document_ids == sorted(doc_ids)[:10]
    db_session.expire_all()
    record = fetch_latest_sync_record(db_session, cc_pair.id, SyncType.PRUNING)
    assert record is not None
    assert record.sync_status == SyncStatus.FAILED
    assert record.error_message is not None
    assert f"would delete {DOC_COUNT} of {DOC_COUNT}" in record.error_message
    assert min(doc_ids) in record.error_message
    db_session.refresh(cc_pair)
    assert cc_pair.prune_requested_at is None
    assert cc_pair.last_pruned is None
    held_counter.assert_called_once()


def test_held_pair_is_skipped_by_the_beat(
    cc_pair: ConnectorCredentialPair,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis_connector = RedisConnector(get_current_tenant_id(), cc_pair.id)
    redis_connector.prune.set_hold(
        RedisConnectorPruneHold(
            delete_count=1,
            indexed_count=1,
            sample_document_ids=[],
            held_at=datetime.now(timezone.utc),
        )
    )
    dispatched: list[int] = []
    monkeypatch.setattr(pruning_tasks, "_is_pruning_due", lambda _cc_pair: True)
    monkeypatch.setattr(
        pruning_tasks,
        "try_creating_prune_generator_task",
        lambda _app, pair, *_args, **_kwargs: dispatched.append(pair.id),
    )
    r = get_redis_client()
    r.delete(OnyxRedisSignals.BLOCK_PRUNING)
    r.set(OnyxRedisSignals.BLOCK_VALIDATE_PRUNING_FENCES, 1, ex=60)

    pruning_tasks.check_for_pruning.apply(kwargs={"tenant_id": get_current_tenant_id()})
    r.delete(OnyxRedisSignals.BLOCK_PRUNING)

    assert cc_pair.id not in dispatched
    redis_connector.prune.clear_hold()
    pruning_tasks.check_for_pruning.apply(kwargs={"tenant_id": get_current_tenant_id()})
    r.delete(OnyxRedisSignals.BLOCK_PRUNING)
    r.delete(OnyxRedisSignals.BLOCK_VALIDATE_PRUNING_FENCES)
    assert cc_pair.id in dispatched


@pytest.mark.parametrize(("removed", "held"), [(DOC_COUNT, False), (11, True)])
def test_confirmed_prune_runs_unless_its_delete_set_grew(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    doc_ids: list[str],
    fan_out: FanOut,
    monkeypatch: pytest.MonkeyPatch,
    removed: int,
    held: bool,
) -> None:
    set_limits(monkeypatch, count=5)
    # 20 deletions are within 10% over 19 confirmed; 11 are not within 9.
    confirmed = 19 if not held else 9
    redis_connector = queue_prune(db_session, cc_pair, confirmed_delete_count=confirmed)

    run_generator(cc_pair, monkeypatch, listed_ids=listing_without(doc_ids, removed))

    assert redis_connector.prune.held is held
    assert len(fan_out.sent_kwargs) == (0 if held else removed)
    if held:
        assert prune_status(db_session, cc_pair) == SyncStatus.FAILED
        db_session.expire_all()
        record = fetch_latest_sync_record(db_session, cc_pair.id, SyncType.PRUNING)
        assert record is not None and record.error_message is not None
        assert "more than the 9 an admin confirmed" in record.error_message


def _hold(redis_connector: RedisConnector, delete_count: int = 15) -> None:
    redis_connector.prune.set_hold(
        RedisConnectorPruneHold(
            delete_count=delete_count,
            indexed_count=DOC_COUNT,
            sample_document_ids=["doc-a", "doc-b"],
            held_at=datetime.now(timezone.utc),
        )
    )


def test_admin_reads_and_confirms_a_held_prune(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    admin: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis_connector = RedisConnector(get_current_tenant_id(), cc_pair.id)
    assert get_held_cc_pair_prune(cc_pair.id, user=admin, db_session=db_session) is None
    _hold(redis_connector)

    info = get_held_cc_pair_prune(cc_pair.id, user=admin, db_session=db_session)
    assert info is not None
    assert (info.delete_count, info.sample_document_ids) == (15, ["doc-a", "doc-b"])

    create_task = MagicMock(return_value="payload")
    monkeypatch.setattr(cc_pair_api, "try_creating_prune_generator_task", create_task)
    response = confirm_held_cc_pair_prune(cc_pair.id, user=admin, db_session=db_session)

    assert response.success
    assert create_task.call_args.kwargs["confirmed_delete_count"] == 15
    assert not redis_connector.prune.held


def test_confirm_keeps_the_hold_when_the_prune_is_not_queued(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    admin: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis_connector = RedisConnector(get_current_tenant_id(), cc_pair.id)
    _hold(redis_connector)
    monkeypatch.setattr(
        cc_pair_api, "try_creating_prune_generator_task", MagicMock(return_value=None)
    )

    with pytest.raises(OnyxError):
        confirm_held_cc_pair_prune(cc_pair.id, user=admin, db_session=db_session)

    hold = redis_connector.prune.hold
    assert hold is not None and hold.delete_count == 15


def test_confirmed_prune_queues_with_the_confirmed_count(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    admin: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis_connector = RedisConnector(get_current_tenant_id(), cc_pair.id)
    _hold(redis_connector)
    client_app = MagicMock()
    client_app.send_task.return_value.id = "prune-task"
    monkeypatch.setattr(cc_pair_api, "client_app", client_app)

    confirm_held_cc_pair_prune(cc_pair.id, user=admin, db_session=db_session)

    payload = redis_connector.prune.payload
    assert payload is not None
    assert payload.confirmed_delete_count == 15


def test_dismiss_drops_the_hold(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    admin: User,
) -> None:
    redis_connector = RedisConnector(get_current_tenant_id(), cc_pair.id)
    with pytest.raises(OnyxError):
        dismiss_held_cc_pair_prune(cc_pair.id, user=admin, db_session=db_session)
    _hold(redis_connector)

    response = dismiss_held_cc_pair_prune(cc_pair.id, user=admin, db_session=db_session)

    assert response.success
    assert not redis_connector.prune.held
    assert not redis_connector.prune.fenced
    db_session.expire_all()
    assert (
        db_session.scalar(
            select(ConnectorCredentialPair.last_pruned).where(
                ConnectorCredentialPair.id == cc_pair.id
            )
        )
        is None
    )

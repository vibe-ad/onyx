"""A pause or a cancel stops a prune that already started. The generator
checks again right before it deletes anything, and stops its fan-out when a
stop signal shows up. The cleanup tasks of a stopped or replaced prune skip
their document. The monitor records a stopped prune CANCELED, without
marking the pair pruned, and a resume does not restart the deletions."""

from collections.abc import Callable, Generator
from datetime import datetime, timezone
from typing import Any
from unittest.mock import MagicMock

import pytest
from celery import Celery
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from onyx.background.celery.celery_utils import SlimConnectorExtractionResult
from onyx.background.celery.tasks.pruning import tasks as pruning_tasks
from onyx.background.celery.tasks.pruning.tasks import monitor_ccpair_pruning_taskset
from onyx.background.celery.tasks.shared import tasks as shared_tasks
from onyx.background.celery.tasks.shared.tasks import document_by_cc_pair_cleanup_task
from onyx.db.connector_edit_requests import request_prune__no_commit
from onyx.db.enums import ConnectorCredentialPairStatus, SyncStatus, SyncType
from onyx.db.models import (
    ConnectorCredentialPair,
    DocumentByConnectorCredentialPair,
    SyncRecord,
    User,
)
from onyx.db.sync_record import fetch_latest_sync_record, insert_sync_record
from onyx.redis.redis_connector import RedisConnector
from onyx.redis.redis_connector_prune import (
    RedisConnectorPrune,
    RedisConnectorPrunePayload,
)
from onyx.redis.redis_pool import get_redis_client
from onyx.server.documents import cc_pair as cc_pair_api
from onyx.server.documents.cc_pair import cancel_cc_pair_prune, update_cc_pair_status
from onyx.server.documents.models import CCStatusUpdateRequest
from shared_configs.contextvars import get_current_tenant_id
from tests.external_dependency_unit.conftest import create_test_user, delete_test_user
from tests.external_dependency_unit.indexing_helpers import (
    cleanup_cc_pair,
    make_cc_pair,
    seed_cc_pair_documents,
)

PRUNE_TASK_ID = "prune-stop-test-task"
PRUNE_PAYLOAD_ID = "prune-stop-test"
DOC_COUNT = 5


@pytest.fixture
def cc_pair(
    db_session: Session,
    tenant_context: None,  # noqa: ARG001
) -> Generator[ConnectorCredentialPair, None, None]:
    pair = make_cc_pair(db_session)
    redis_connector = RedisConnector(get_current_tenant_id(), pair.id)
    yield pair
    redis_connector.prune.reset()
    redis_connector.prune.clear_failure_backoff()
    redis_connector.stop.set_fence(False)
    db_session.rollback()
    db_session.execute(delete(SyncRecord).where(SyncRecord.entity_id == pair.id))
    db_session.commit()
    cleanup_cc_pair(db_session, pair)


@pytest.fixture
def doc_ids(db_session: Session, cc_pair: ConnectorCredentialPair) -> list[str]:
    return seed_cc_pair_documents(
        db_session, cc_pair, DOC_COUNT, prefix="prune-stop-", unique=True
    )


@pytest.fixture
def admin(db_session: Session) -> Generator[User, None, None]:
    user = create_test_user(db_session, "prune_stop_admin", is_admin=True)
    yield user
    delete_test_user(db_session, user)
    db_session.commit()


class FanOut:
    """Records the cleanup tasks the generator enqueues, without a broker."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = MagicMock()
        original = RedisConnectorPrune.generate_tasks

        def generate_tasks(
            prune: RedisConnectorPrune,
            documents_to_prune: set[str],
            celery_app: Celery,  # noqa: ARG001
            db_session: Session,
            lock: Any,
            **kwargs: Any,
        ) -> int | None:
            return original(
                prune, documents_to_prune, self.app, db_session, lock, **kwargs
            )

        monkeypatch.setattr(RedisConnectorPrune, "generate_tasks", generate_tasks)

    @property
    def sent_kwargs(self) -> list[dict[str, Any]]:
        return [call.kwargs["kwargs"] for call in self.app.send_task.call_args_list]


@pytest.fixture
def fan_out(monkeypatch: pytest.MonkeyPatch) -> FanOut:
    return FanOut(monkeypatch)


def queue_prune(
    db_session: Session, pair: ConnectorCredentialPair, *, started: bool = False
) -> RedisConnector:
    """Mirrors try_creating_prune_generator_task."""
    insert_sync_record(db_session, pair.id, SyncType.PRUNING)
    redis_connector = RedisConnector(get_current_tenant_id(), pair.id)
    redis_connector.prune.generator_clear()
    redis_connector.prune.set_fence(
        RedisConnectorPrunePayload(
            id=PRUNE_PAYLOAD_ID,
            submitted=datetime.now(timezone.utc),
            started=datetime.now(timezone.utc) if started else None,
            celery_task_id=PRUNE_TASK_ID,
        )
    )
    return redis_connector


def run_generator(
    pair: ConnectorCredentialPair,
    monkeypatch: pytest.MonkeyPatch,
    *,
    during_listing: Callable[[], None] = lambda: None,
) -> None:
    """Runs the generator with a listing that returns nothing, so every
    indexed document is to be removed. ``during_listing`` runs while it lists,
    after the last stop check of the listing."""
    monkeypatch.setattr(
        pruning_tasks, "instantiate_connector", lambda *_args, **_kwargs: MagicMock()
    )

    def extract(*_args: Any, **_kwargs: Any) -> SlimConnectorExtractionResult:
        during_listing()
        return SlimConnectorExtractionResult(
            raw_id_to_parent={}, hierarchy_nodes=[], id_to_created_at={}
        )

    monkeypatch.setattr(pruning_tasks, "extract_ids_from_runnable_connector", extract)
    result = pruning_tasks.connector_pruning_generator_task.apply(
        kwargs={
            "cc_pair_id": pair.id,
            "connector_id": pair.connector_id,
            "credential_id": pair.credential_id,
            "tenant_id": get_current_tenant_id(),
        },
        task_id=PRUNE_TASK_ID,
    )
    assert result.successful(), result.traceback


def prune_status(db_session: Session, pair: ConnectorCredentialPair) -> SyncStatus:
    db_session.expire_all()
    record = fetch_latest_sync_record(db_session, pair.id, SyncType.PRUNING)
    assert record is not None
    return record.sync_status


def finish_prune(db_session: Session, redis_connector: RedisConnector) -> None:
    """Drains the taskset, as the workers would, then runs the monitor."""
    redis_connector.prune.taskset_clear()
    monitor_ccpair_pruning_taskset(
        get_current_tenant_id(),
        redis_connector.prune.fence_key.encode(),
        get_redis_client(),
        db_session,
    )
    db_session.expire_all()


def test_unstopped_prune_fans_out_every_document(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    doc_ids: list[str],
    fan_out: FanOut,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis_connector = queue_prune(db_session, cc_pair)

    run_generator(cc_pair, monkeypatch)

    assert sorted(kwargs["document_id"] for kwargs in fan_out.sent_kwargs) == doc_ids
    assert {kwargs["prune_payload_id"] for kwargs in fan_out.sent_kwargs} == {
        PRUNE_PAYLOAD_ID
    }
    assert redis_connector.prune.generator_complete == DOC_COUNT


@pytest.mark.parametrize("stop", ["stop_fence", "prune_stop", "paused"])
def test_stop_after_listing_deletes_nothing(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    doc_ids: list[str],  # noqa: ARG001
    fan_out: FanOut,
    monkeypatch: pytest.MonkeyPatch,
    stop: str,
) -> None:
    redis_connector = queue_prune(db_session, cc_pair)

    def during_listing() -> None:
        if stop == "stop_fence":
            redis_connector.stop.set_fence(True)
        elif stop == "prune_stop":
            redis_connector.prune.set_stop()
        else:
            db_session.execute(
                update(ConnectorCredentialPair)
                .where(ConnectorCredentialPair.id == cc_pair.id)
                .values(status=ConnectorCredentialPairStatus.PAUSED)
            )
            db_session.commit()

    run_generator(cc_pair, monkeypatch, during_listing=during_listing)

    fan_out.app.send_task.assert_not_called()
    assert not redis_connector.prune.fenced
    assert prune_status(db_session, cc_pair) == SyncStatus.CANCELED


def test_stop_during_the_fan_out_ends_it_and_the_prune_is_canceled(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    doc_ids: list[str],  # noqa: ARG001
    fan_out: FanOut,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request_prune__no_commit(db_session, cc_pair.id)
    db_session.commit()
    redis_connector = queue_prune(db_session, cc_pair)
    monkeypatch.setattr(RedisConnectorPrune, "STOP_CHECK_INTERVAL", 1)
    # A pause lands after the first task is enqueued.
    fan_out.app.send_task.side_effect = lambda *_args, **_kwargs: (
        redis_connector.stop.set_fence(True)
    )

    run_generator(cc_pair, monkeypatch)

    assert fan_out.app.send_task.call_count == 1
    assert redis_connector.prune.generator_complete == 1
    assert redis_connector.prune.stop_requested
    assert redis_connector.prune.fenced

    finish_prune(db_session, redis_connector)

    assert prune_status(db_session, cc_pair) == SyncStatus.CANCELED
    assert not redis_connector.prune.fenced
    assert not redis_connector.prune.stop_requested
    assert redis_connector.prune.in_failure_backoff
    db_session.refresh(cc_pair)
    assert cc_pair.last_pruned is None
    assert cc_pair.prune_requested_at is not None


def test_pause_stops_a_started_prune_and_clears_its_request(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    admin: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cc_pair_api, "client_app", MagicMock())
    request_prune__no_commit(db_session, cc_pair.id)
    db_session.commit()
    redis_connector = queue_prune(db_session, cc_pair, started=True)

    update_cc_pair_status(
        cc_pair.id,
        CCStatusUpdateRequest(status=ConnectorCredentialPairStatus.PAUSED),
        user=admin,
        db_session=db_session,
    )

    assert redis_connector.prune.stop_requested
    assert redis_connector.prune.fenced
    db_session.refresh(cc_pair)
    assert cc_pair.prune_requested_at is None

    # The resume clears the stop fence, not the prune's stop.
    update_cc_pair_status(
        cc_pair.id,
        CCStatusUpdateRequest(status=ConnectorCredentialPairStatus.ACTIVE),
        user=admin,
        db_session=db_session,
    )
    assert not redis_connector.stop.fenced
    assert redis_connector.prune.stop_requested


def test_cancel_stops_a_started_prune(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    admin: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_app = MagicMock()
    monkeypatch.setattr(cc_pair_api, "client_app", client_app)
    redis_connector = queue_prune(db_session, cc_pair, started=True)

    response = cancel_cc_pair_prune(cc_pair.id, user=admin, db_session=db_session)

    assert response.success
    assert redis_connector.prune.stop_requested
    assert redis_connector.prune.fenced
    assert not redis_connector.stop.fenced
    client_app.control.revoke.assert_not_called()


def _run_cleanup(
    pair: ConnectorCredentialPair, document_id: str, prune_payload_id: str | None
) -> bool:
    result = document_by_cc_pair_cleanup_task.apply(
        kwargs={
            "document_id": document_id,
            "connector_id": pair.connector_id,
            "credential_id": pair.credential_id,
            "tenant_id": get_current_tenant_id(),
            "prune_cc_pair_id": pair.id,
            "prune_payload_id": prune_payload_id,
        }
    )
    assert result.successful(), result.traceback
    assert isinstance(result.result, bool)
    return result.result


def _document_is_linked(
    db_session: Session, pair: ConnectorCredentialPair, document_id: str
) -> bool:
    db_session.expire_all()
    return (
        db_session.scalar(
            select(DocumentByConnectorCredentialPair.id).where(
                DocumentByConnectorCredentialPair.id == document_id,
                DocumentByConnectorCredentialPair.connector_id == pair.connector_id,
                DocumentByConnectorCredentialPair.credential_id == pair.credential_id,
            )
        )
        is not None
    )


@pytest.mark.parametrize(
    "state", ["stop_fence", "prune_stop", "other_payload", "no_fence", "redis_error"]
)
def test_cleanup_task_of_a_stopped_prune_skips_its_document(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    doc_ids: list[str],
    monkeypatch: pytest.MonkeyPatch,
    state: str,
) -> None:
    redis_connector = queue_prune(db_session, cc_pair, started=True)
    if state == "stop_fence":
        redis_connector.stop.set_fence(True)
    elif state == "prune_stop":
        redis_connector.prune.set_stop()
    elif state == "no_fence":
        redis_connector.prune.reset()
    elif state == "redis_error":
        monkeypatch.setattr(
            shared_tasks, "RedisConnector", MagicMock(side_effect=ConnectionError())
        )
    get_document = MagicMock(return_value=None)
    monkeypatch.setattr(shared_tasks, "get_document_for_update", get_document)
    payload_id = "a-newer-prune" if state == "other_payload" else PRUNE_PAYLOAD_ID

    assert _run_cleanup(cc_pair, doc_ids[0], payload_id) is False
    get_document.assert_not_called()
    assert _document_is_linked(db_session, cc_pair, doc_ids[0])


def test_cleanup_task_queued_without_a_payload_id_runs_as_before(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    doc_ids: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis_connector = queue_prune(db_session, cc_pair, started=True)
    redis_connector.prune.set_stop()
    skip_check = MagicMock(return_value=None)
    monkeypatch.setattr(shared_tasks, "_stopped_prune_skip_reason", skip_check)
    get_document = MagicMock(return_value=None)
    monkeypatch.setattr(shared_tasks, "get_document_for_update", get_document)

    _run_cleanup(cc_pair, doc_ids[0], None)

    skip_check.assert_not_called()
    get_document.assert_called_once()

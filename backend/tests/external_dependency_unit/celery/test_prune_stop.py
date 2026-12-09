"""A pause or a cancel stops a prune that already started. The generator
checks again right before it deletes anything, and stops its fan-out when a
stop signal shows up. The cleanup tasks of a stopped or replaced prune skip
their document. The monitor records a stopped prune CANCELED, without
marking the pair pruned, and a resume does not restart the deletions."""

from collections.abc import Generator
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from onyx.background.celery.tasks.shared import tasks as shared_tasks
from onyx.background.celery.tasks.shared.tasks import document_by_cc_pair_cleanup_task
from onyx.db.connector_edit_requests import request_prune__no_commit
from onyx.db.enums import ConnectorCredentialPairStatus, SyncStatus
from onyx.db.models import (
    ConnectorCredentialPair,
    DocumentByConnectorCredentialPair,
    User,
)
from onyx.redis.redis_connector_prune import (
    RedisConnectorPrune,
)
from onyx.server.documents import cc_pair as cc_pair_api
from onyx.server.documents.cc_pair import cancel_cc_pair_prune, update_cc_pair_status
from onyx.server.documents.models import CCStatusUpdateRequest
from shared_configs.contextvars import get_current_tenant_id
from tests.external_dependency_unit.celery.prune_helpers import (
    PRUNE_PAYLOAD_ID,
    FanOut,
    cc_pair_with_prune_cleanup,
    finish_prune,
    prune_status,
    queue_prune,
    run_generator,
)
from tests.external_dependency_unit.conftest import create_test_user, delete_test_user
from tests.external_dependency_unit.indexing_helpers import (
    seed_cc_pair_documents,
)

DOC_COUNT = 5


@pytest.fixture
def cc_pair(
    db_session: Session,
    tenant_context: None,  # noqa: ARG001
) -> Generator[ConnectorCredentialPair, None, None]:
    yield from cc_pair_with_prune_cleanup(db_session)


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


@pytest.fixture
def fan_out(monkeypatch: pytest.MonkeyPatch) -> FanOut:
    return FanOut(monkeypatch)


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

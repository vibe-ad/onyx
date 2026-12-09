"""An admin sees a pair's pending prune requests and can cancel them. The
cancel drops a queued prune with a CANCELED sync record, keeps the full
re-index of a prune-after-reindex request, and refuses when nothing is
pending."""

from collections.abc import Generator
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from onyx.db.connector_edit_requests import (
    request_prune__no_commit,
    request_prune_after_reindex__no_commit,
)
from onyx.db.enums import SyncStatus, SyncType
from onyx.db.models import ConnectorCredentialPair, SyncRecord, User
from onyx.db.sync_record import fetch_latest_sync_record, insert_sync_record
from onyx.error_handling.error_codes import OnyxErrorCode
from onyx.error_handling.exceptions import OnyxError
from onyx.redis.redis_connector import RedisConnector
from onyx.redis.redis_connector_prune import RedisConnectorPrunePayload
from onyx.server.documents import cc_pair as cc_pair_api
from onyx.server.documents.cc_pair import cancel_cc_pair_prune, get_cc_pair_full_info
from shared_configs.contextvars import get_current_tenant_id
from tests.external_dependency_unit.conftest import create_test_user, delete_test_user
from tests.external_dependency_unit.indexing_helpers import (
    cleanup_cc_pair,
    make_cc_pair,
)

_PRUNE_TASK_ID = "prune-request-cancel-test-task"


@pytest.fixture
def cc_pair(
    db_session: Session,
    tenant_context: None,  # noqa: ARG001
) -> Generator[ConnectorCredentialPair, None, None]:
    pair = make_cc_pair(db_session)
    redis_connector = RedisConnector(get_current_tenant_id(), pair.id)
    yield pair
    redis_connector.prune.reset()
    db_session.rollback()
    db_session.execute(delete(SyncRecord).where(SyncRecord.entity_id == pair.id))
    db_session.commit()
    cleanup_cc_pair(db_session, pair)


@pytest.fixture
def admin(db_session: Session) -> Generator[User, None, None]:
    user = create_test_user(db_session, "prune_request_cancel_admin", is_admin=True)
    yield user
    delete_test_user(db_session, user)
    db_session.commit()


@pytest.fixture
def client_app(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    app = MagicMock()
    monkeypatch.setattr(cc_pair_api, "client_app", app)
    return app


def _set_prune_fence(pair: ConnectorCredentialPair, *, started: bool) -> RedisConnector:
    redis_connector = RedisConnector(get_current_tenant_id(), pair.id)
    redis_connector.prune.set_fence(
        RedisConnectorPrunePayload(
            id="prune-request-cancel-test",
            submitted=datetime.now(timezone.utc),
            started=datetime.now(timezone.utc) if started else None,
            celery_task_id=_PRUNE_TASK_ID,
        )
    )
    return redis_connector


def test_full_info_shows_pending_prunes(
    db_session: Session, cc_pair: ConnectorCredentialPair, admin: User
) -> None:
    info = get_cc_pair_full_info(cc_pair.id, user=admin, db_session=db_session)
    assert info.prune_requested_at is None
    assert info.prune_after_reindex_requested_at is None

    request_prune__no_commit(db_session, cc_pair.id)
    request_prune_after_reindex__no_commit(db_session, cc_pair.id)
    db_session.commit()

    info = get_cc_pair_full_info(cc_pair.id, user=admin, db_session=db_session)
    assert info.prune_requested_at is not None
    assert info.prune_after_reindex_requested_at is not None


def test_cancel_drops_the_requests_and_a_queued_prune(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    admin: User,
    client_app: MagicMock,
) -> None:
    request_prune__no_commit(db_session, cc_pair.id)
    request_prune_after_reindex__no_commit(db_session, cc_pair.id)
    db_session.commit()
    insert_sync_record(db_session, cc_pair.id, SyncType.PRUNING)
    redis_connector = _set_prune_fence(cc_pair, started=False)

    response = cancel_cc_pair_prune(cc_pair.id, user=admin, db_session=db_session)

    assert response.success
    db_session.expire_all()
    db_session.refresh(cc_pair)
    assert cc_pair.prune_requested_at is None
    assert cc_pair.prune_after_reindex_requested_at is None
    assert cc_pair.full_reindex_requested_at is not None
    assert not redis_connector.prune.fenced
    record = fetch_latest_sync_record(db_session, cc_pair.id, SyncType.PRUNING)
    assert record is not None
    assert record.sync_status == SyncStatus.CANCELED
    client_app.control.revoke.assert_called_once_with(_PRUNE_TASK_ID)


def test_cancel_leaves_a_started_prune_running(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    admin: User,
    client_app: MagicMock,
) -> None:
    request_prune__no_commit(db_session, cc_pair.id)
    db_session.commit()
    redis_connector = _set_prune_fence(cc_pair, started=True)

    response = cancel_cc_pair_prune(cc_pair.id, user=admin, db_session=db_session)

    assert "not stopped" in (response.message or "")
    db_session.refresh(cc_pair)
    assert cc_pair.prune_requested_at is None
    assert redis_connector.prune.fenced
    client_app.control.revoke.assert_not_called()


def test_cancel_refuses_when_nothing_is_pending(
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    admin: User,
    client_app: MagicMock,  # noqa: ARG001
) -> None:
    with pytest.raises(OnyxError) as exc:
        cancel_cc_pair_prune(cc_pair.id, user=admin, db_session=db_session)

    assert exc.value.error_code == OnyxErrorCode.INVALID_INPUT

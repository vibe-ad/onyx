"""Shared setup for the prune generator tests: a cc_pair with indexed
documents, a queued prune, and a generator run against a fake listing."""

from collections.abc import Callable, Generator
from datetime import datetime, timezone
from typing import Any
from unittest.mock import MagicMock

import pytest
from celery import Celery
from sqlalchemy import delete
from sqlalchemy.orm import Session

from onyx.background.celery.celery_utils import SlimConnectorExtractionResult
from onyx.background.celery.tasks.pruning import tasks as pruning_tasks
from onyx.background.celery.tasks.pruning.tasks import monitor_ccpair_pruning_taskset
from onyx.db.enums import SyncStatus, SyncType
from onyx.db.models import ConnectorCredentialPair, SyncRecord
from onyx.db.sync_record import fetch_latest_sync_record, insert_sync_record
from onyx.redis.redis_connector import RedisConnector
from onyx.redis.redis_connector_prune import (
    RedisConnectorPrune,
    RedisConnectorPrunePayload,
)
from onyx.redis.redis_pool import get_redis_client
from shared_configs.contextvars import get_current_tenant_id
from tests.external_dependency_unit.indexing_helpers import (
    cleanup_cc_pair,
    make_cc_pair,
)

PRUNE_TASK_ID = "prune-test-task"
PRUNE_PAYLOAD_ID = "prune-test"


def cc_pair_with_prune_cleanup(
    db_session: Session,
) -> Generator[ConnectorCredentialPair, None, None]:
    """A cc_pair whose prune state, sync records and rows are removed after
    the test."""
    pair = make_cc_pair(db_session)
    redis_connector = RedisConnector(get_current_tenant_id(), pair.id)
    yield pair
    redis_connector.prune.reset()
    redis_connector.prune.clear_failure_backoff()
    redis_connector.prune.clear_hold()
    redis_connector.stop.set_fence(False)
    db_session.rollback()
    db_session.execute(delete(SyncRecord).where(SyncRecord.entity_id == pair.id))
    db_session.commit()
    cleanup_cc_pair(db_session, pair)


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


def queue_prune(
    db_session: Session,
    pair: ConnectorCredentialPair,
    *,
    started: bool = False,
    prune_requested_at: datetime | None = None,
    confirmed_delete_count: int | None = None,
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
            prune_requested_at=prune_requested_at,
            confirmed_delete_count=confirmed_delete_count,
        )
    )
    return redis_connector


def run_generator(
    pair: ConnectorCredentialPair,
    monkeypatch: pytest.MonkeyPatch,
    *,
    listed_ids: frozenset[str] = frozenset(),
    during_listing: Callable[[], None] = lambda: None,
) -> None:
    """Runs the generator with a listing that returns ``listed_ids``, so every
    other indexed document is to be removed. ``during_listing`` runs while it
    lists, after the last stop check of the listing."""
    monkeypatch.setattr(
        pruning_tasks, "instantiate_connector", lambda *_args, **_kwargs: MagicMock()
    )

    def extract(*_args: Any, **_kwargs: Any) -> SlimConnectorExtractionResult:
        during_listing()
        return SlimConnectorExtractionResult(
            raw_id_to_parent=dict.fromkeys(listed_ids),
            hierarchy_nodes=[],
            id_to_created_at={},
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

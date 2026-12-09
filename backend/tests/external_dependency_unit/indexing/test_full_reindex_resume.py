"""While a full re-index or prune-after-reindex request is pending, every new
attempt runs from the beginning. A retry of the same request resumes the
checkpoint and batches of the attempt that failed, instead of crawling from
scratch again. A newer request, a config change, or a from-beginning run that
serves no request starts fresh. Success serves the request as before."""

from collections.abc import Generator
from datetime import datetime, timezone
from enum import Enum
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from onyx.background.celery.tasks.docprocessing.tasks import check_indexing_completion
from onyx.background.indexing.run_docfetching import connector_document_extraction
from onyx.connectors.interfaces import CheckpointedConnector
from onyx.connectors.models import ConnectorCheckpoint
from onyx.db.connector_edit_requests import (
    request_full_reindex__no_commit,
    request_prune_after_reindex__no_commit,
)
from onyx.db.enums import IndexingStatus
from onyx.db.index_attempt import create_index_attempt__no_commit
from onyx.db.indexing_coordination import CoordinationStatus
from onyx.db.models import ConnectorCredentialPair, IndexAttempt
from onyx.db.search_settings import get_current_search_settings
from shared_configs.configs import POSTGRES_DEFAULT_SCHEMA_STANDARD_VALUE
from shared_configs.contextvars import get_current_tenant_id
from tests.external_dependency_unit.indexing_helpers import (
    cleanup_cc_pair,
    make_cc_pair,
)

_RUN_DOCFETCHING = "onyx.background.indexing.run_docfetching"
_WINDOW_START = datetime.fromtimestamp(0, tz=timezone.utc)
_WINDOW_END = datetime(2026, 1, 2, tzinfo=timezone.utc)
_COMPLETED = CoordinationStatus(
    found=True,
    total_batches=0,
    completed_batches=0,
    total_failures=0,
    total_docs=0,
    total_chunks=0,
)


class _Request(str, Enum):
    FULL_REINDEX = "full_reindex"
    PRUNE_AFTER_REINDEX = "prune_after_reindex"
    NONE = "none"


class _Change(str, Enum):
    NONE = "none"
    NEWER_REQUEST = "newer_request"
    CONFIG = "config"


@pytest.fixture
def cc_pair(
    db_session: Session,
    tenant_context: None,  # noqa: ARG001
) -> Generator[ConnectorCredentialPair, None, None]:
    pair = make_cc_pair(db_session)
    try:
        yield pair
    finally:
        db_session.rollback()
        db_session.execute(
            delete(IndexAttempt).where(
                IndexAttempt.connector_credential_pair_id == pair.id
            )
        )
        db_session.commit()
        cleanup_cc_pair(db_session, pair)


def _request(db_session: Session, cc_pair_id: int, request: _Request) -> None:
    if request == _Request.FULL_REINDEX:
        request_full_reindex__no_commit(db_session, cc_pair_id)
    elif request == _Request.PRUNE_AFTER_REINDEX:
        request_prune_after_reindex__no_commit(db_session, cc_pair_id)
    db_session.commit()


def _new_full_attempt(
    db_session: Session, cc_pair_id: int, search_settings_id: int
) -> IndexAttempt:
    attempt = create_index_attempt__no_commit(
        connector_credential_pair_id=cc_pair_id,
        search_settings_id=search_settings_id,
        db_session=db_session,
        from_beginning=True,
        celery_task_id=f"test_full_reindex_{uuid4().hex[:8]}",
    )
    db_session.commit()
    return attempt


def _fail_mid_crawl(db_session: Session, attempt: IndexAttempt) -> None:
    attempt.status = IndexingStatus.FAILED
    attempt.poll_range_start = _WINDOW_START
    attempt.poll_range_end = _WINDOW_END
    attempt.checkpoint_pointer = f"checkpoint_test_{uuid4().hex[:8]}.json"
    attempt.completed_batches = 2
    db_session.commit()


@pytest.mark.parametrize(
    "request_kind,change,expect_resume",
    [
        (_Request.PRUNE_AFTER_REINDEX, _Change.NONE, True),
        (_Request.FULL_REINDEX, _Change.NONE, True),
        (_Request.PRUNE_AFTER_REINDEX, _Change.NEWER_REQUEST, False),
        (_Request.FULL_REINDEX, _Change.NEWER_REQUEST, False),
        (_Request.PRUNE_AFTER_REINDEX, _Change.CONFIG, False),
        # The manual "re-index from beginning" stamps no request.
        (_Request.NONE, _Change.NONE, False),
    ],
)
@patch(f"{_RUN_DOCFETCHING}.reissue_old_batches", return_value=5)
@patch(f"{_RUN_DOCFETCHING}.get_document_batch_storage")
@patch(f"{_RUN_DOCFETCHING}.MemoryTracer")
@patch(f"{_RUN_DOCFETCHING}._get_connector_runner")
@patch(f"{_RUN_DOCFETCHING}.strip_null_characters", side_effect=lambda batch: batch)
@patch(f"{_RUN_DOCFETCHING}.save_checkpoint")
@patch("onyx.background.indexing.checkpointing_utils.load_checkpoint")
@patch(f"{_RUN_DOCFETCHING}.get_redis_client")
@patch(f"{_RUN_DOCFETCHING}.ensure_source_node_exists")
@patch(f"{_RUN_DOCFETCHING}.get_source_node_id_from_cache")
@patch(f"{_RUN_DOCFETCHING}.get_node_id_from_raw_id")
@patch(f"{_RUN_DOCFETCHING}.cache_hierarchy_nodes_batch")
def test_failed_full_reindex_resumes_only_the_same_request(
    mock_cache_hierarchy_nodes_batch: MagicMock,  # noqa: ARG001
    mock_get_node_id_from_raw_id: MagicMock,
    mock_get_source_node_id_from_cache: MagicMock,
    mock_ensure_source_node_exists: MagicMock,
    mock_get_redis_client: MagicMock,
    mock_load_checkpoint: MagicMock,
    mock_save_checkpoint: MagicMock,  # noqa: ARG001
    mock_strip_null_characters: MagicMock,  # noqa: ARG001
    mock_get_connector_runner: MagicMock,
    mock_memory_tracer_class: MagicMock,  # noqa: ARG001
    mock_get_batch_storage: MagicMock,
    mock_reissue_old_batches: MagicMock,
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
    request_kind: _Request,
    change: _Change,
    expect_resume: bool,
) -> None:
    search_settings_id = get_current_search_settings(db_session).id
    _request(db_session, cc_pair.id, request_kind)
    failed = _new_full_attempt(db_session, cc_pair.id, search_settings_id)
    _fail_mid_crawl(db_session, failed)

    if change == _Change.NEWER_REQUEST:
        _request(db_session, cc_pair.id, request_kind)
    elif change == _Change.CONFIG:
        cc_pair.connector.connector_specific_config = {"repositories": ["widgets"]}
        db_session.commit()

    retry = _new_full_attempt(db_session, cc_pair.id, search_settings_id)
    retry.status = IndexingStatus.IN_PROGRESS
    db_session.commit()

    batch_storage = MagicMock()
    mock_get_batch_storage.return_value = batch_storage
    mock_get_redis_client.return_value = MagicMock()
    mock_ensure_source_node_exists.return_value = 1
    mock_get_source_node_id_from_cache.return_value = 1
    mock_get_node_id_from_raw_id.return_value = (None, False)
    saved_checkpoint = ConnectorCheckpoint(has_more=True)
    mock_load_checkpoint.return_value = saved_checkpoint

    connector_runner = MagicMock()
    connector_runner.connector = MagicMock(spec=CheckpointedConnector)
    connector_runner.connector.build_dummy_checkpoint.return_value = (
        ConnectorCheckpoint(has_more=True)
    )
    connector_runner.run.return_value = iter(
        [([], None, None, ConnectorCheckpoint(has_more=False))]
    )
    mock_get_connector_runner.return_value = connector_runner

    connector_document_extraction(
        app=MagicMock(),
        index_attempt_id=retry.id,
        cc_pair_id=cc_pair.id,
        search_settings_id=search_settings_id,
        tenant_id=POSTGRES_DEFAULT_SCHEMA_STANDARD_VALUE,
        callback=None,
    )

    db_session.expire_all()
    refreshed = db_session.get(IndexAttempt, retry.id)
    assert refreshed is not None
    assert refreshed.from_beginning
    assert refreshed.poll_range_start == _WINDOW_START
    if expect_resume:
        assert refreshed.poll_range_end == _WINDOW_END
        assert mock_load_checkpoint.call_args.kwargs["index_attempt_id"] == failed.id
        mock_reissue_old_batches.assert_called_once()
        batch_storage.cleanup_all_batches.assert_not_called()
        connector_runner.connector.build_dummy_checkpoint.assert_called_once()
        assert connector_runner.run.call_args.args[0] is saved_checkpoint
    else:
        mock_load_checkpoint.assert_not_called()
        mock_reissue_old_batches.assert_not_called()
        batch_storage.cleanup_all_batches.assert_called_once()
        assert connector_runner.run.call_args.args[0] is not saved_checkpoint


@patch(f"{_RUN_DOCFETCHING}.reissue_old_batches", return_value=0)
@patch(f"{_RUN_DOCFETCHING}.get_document_batch_storage")
@patch(f"{_RUN_DOCFETCHING}.MemoryTracer")
@patch(f"{_RUN_DOCFETCHING}._get_connector_runner")
@patch(f"{_RUN_DOCFETCHING}.strip_null_characters", side_effect=lambda batch: batch)
@patch(f"{_RUN_DOCFETCHING}.save_checkpoint")
@patch("onyx.background.indexing.checkpointing_utils.load_checkpoint")
@patch(f"{_RUN_DOCFETCHING}.get_redis_client")
@patch(f"{_RUN_DOCFETCHING}.ensure_source_node_exists")
@patch(f"{_RUN_DOCFETCHING}.get_source_node_id_from_cache")
@patch(f"{_RUN_DOCFETCHING}.get_node_id_from_raw_id")
@patch(f"{_RUN_DOCFETCHING}.cache_hierarchy_nodes_batch")
def test_resumed_full_reindex_promotes_the_request_on_success(
    mock_cache_hierarchy_nodes_batch: MagicMock,  # noqa: ARG001
    mock_get_node_id_from_raw_id: MagicMock,
    mock_get_source_node_id_from_cache: MagicMock,
    mock_ensure_source_node_exists: MagicMock,
    mock_get_redis_client: MagicMock,
    mock_load_checkpoint: MagicMock,
    mock_save_checkpoint: MagicMock,  # noqa: ARG001
    mock_strip_null_characters: MagicMock,  # noqa: ARG001
    mock_get_connector_runner: MagicMock,
    mock_memory_tracer_class: MagicMock,  # noqa: ARG001
    mock_get_batch_storage: MagicMock,
    mock_reissue_old_batches: MagicMock,
    db_session: Session,
    cc_pair: ConnectorCredentialPair,
) -> None:
    search_settings_id = get_current_search_settings(db_session).id
    _request(db_session, cc_pair.id, _Request.PRUNE_AFTER_REINDEX)
    failed = _new_full_attempt(db_session, cc_pair.id, search_settings_id)
    _fail_mid_crawl(db_session, failed)
    retry = _new_full_attempt(db_session, cc_pair.id, search_settings_id)
    retry.status = IndexingStatus.IN_PROGRESS
    retry.time_started = datetime.now(tz=timezone.utc)
    db_session.commit()

    mock_get_batch_storage.return_value = MagicMock()
    mock_get_redis_client.return_value = MagicMock()
    mock_ensure_source_node_exists.return_value = 1
    mock_get_source_node_id_from_cache.return_value = 1
    mock_get_node_id_from_raw_id.return_value = (None, False)
    mock_load_checkpoint.return_value = ConnectorCheckpoint(has_more=True)
    connector_runner = MagicMock()
    connector_runner.connector = MagicMock(spec=CheckpointedConnector)
    connector_runner.connector.build_dummy_checkpoint.return_value = (
        ConnectorCheckpoint(has_more=True)
    )
    connector_runner.run.return_value = iter(
        [([], None, None, ConnectorCheckpoint(has_more=False))]
    )
    mock_get_connector_runner.return_value = connector_runner

    connector_document_extraction(
        app=MagicMock(),
        index_attempt_id=retry.id,
        cc_pair_id=cc_pair.id,
        search_settings_id=search_settings_id,
        tenant_id=POSTGRES_DEFAULT_SCHEMA_STANDARD_VALUE,
        callback=None,
    )
    mock_reissue_old_batches.assert_called_once()

    check_indexing_completion(
        retry.id, _COMPLETED, MagicMock(), get_current_tenant_id()
    )
    db_session.expire_all()
    db_session.refresh(cc_pair)
    refreshed = db_session.get(IndexAttempt, retry.id)
    assert refreshed is not None
    assert refreshed.status.is_successful()
    assert cc_pair.prune_after_reindex_requested_at is None
    assert cc_pair.prune_requested_at is not None

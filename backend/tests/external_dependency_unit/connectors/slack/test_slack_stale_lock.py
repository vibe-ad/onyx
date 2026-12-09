"""The per-credential Slack lock against a real Redis: a lock left by a dead
holder expires after the short TTL, and a live holder keeps it while it waits
out a Retry-After."""

import threading
import time
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from onyx.connectors.slack import source_operations as slack_ops
from onyx.connectors.slack.source_operations import (
    OnyxSlackWebClient,
    SlackLockTimeoutError,
    make_credential_prefix,
    make_delay_key,
    make_delay_lock,
)
from onyx.redis.redis_pool import get_redis_client
from onyx.redis.tenant_redis_client import TenantRedisClient

_TTL = 1.0


@pytest.fixture
def redis() -> Iterator[TenantRedisClient]:
    yield get_redis_client(tenant_id=f"tenant_test_{uuid4().hex[:12]}")


@pytest.fixture
def prefix(redis: TenantRedisClient) -> Iterator[str]:
    prefix = make_credential_prefix(uuid4().hex)
    yield prefix
    redis.delete(make_delay_lock(prefix), make_delay_key(prefix))


@pytest.fixture(autouse=True)
def _short_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slack_ops, "ONYX_SLACK_LOCK_TTL", _TTL)
    monkeypatch.setattr(slack_ops, "ONYX_SLACK_LOCK_TOTAL_BLOCKING_TIMEOUT", 10.0)


def _client(redis: TenantRedisClient, prefix: str) -> OnyxSlackWebClient:
    return OnyxSlackWebClient(
        delay_lock=make_delay_lock(prefix), delay_key=make_delay_key(prefix), r=redis
    )


def _call(client: OnyxSlackWebClient) -> None:
    """One Slack call through the lock and the shared delay, without HTTP."""

    def request(_self: object, *, url: str, args: Any) -> dict:  # noqa: ARG001
        return client._perform_urllib_http_request_internal(url, MagicMock())

    with (
        patch.object(slack_ops.WebClient, "_perform_urllib_http_request", request),
        patch.object(
            slack_ops.WebClient,
            "_perform_urllib_http_request_internal",
            return_value={},
        ),
    ):
        client._perform_urllib_http_request(url="https://x", args={})


def test_lock_of_a_dead_holder_expires_after_the_ttl(
    redis: TenantRedisClient, prefix: str
) -> None:
    dead_holder = redis.lock(make_delay_lock(prefix), timeout=_TTL)
    assert dead_holder.acquire(blocking=False)

    start = time.monotonic()
    _call(_client(redis, prefix))

    assert time.monotonic() - start < _TTL + 2


def test_waiter_gives_up_after_the_total_timeout(
    redis: TenantRedisClient, prefix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(slack_ops, "ONYX_SLACK_LOCK_TOTAL_BLOCKING_TIMEOUT", 1.0)
    other_holder = redis.lock(make_delay_lock(prefix), timeout=30)
    assert other_holder.acquire(blocking=False)

    start = time.monotonic()
    with pytest.raises(SlackLockTimeoutError):
        _call(_client(redis, prefix))

    assert time.monotonic() - start < 3
    other_holder.release()


def test_live_holder_keeps_the_lock_through_a_long_delay(
    redis: TenantRedisClient, prefix: str
) -> None:
    redis.set(make_delay_key(prefix), "1", px=int(3 * _TTL * 1000))
    holder = threading.Thread(target=_call, args=(_client(redis, prefix),))
    holder.start()
    try:
        deadline = time.monotonic() + 2
        while not redis.exists(make_delay_lock(prefix)):
            assert time.monotonic() < deadline
            time.sleep(0.05)

        # Past the TTL the holder set at acquire, the lock is still held.
        time.sleep(2 * _TTL)
        other = redis.lock(make_delay_lock(prefix), timeout=_TTL)
        assert not other.acquire(blocking=False)
    finally:
        holder.join(timeout=10)
    assert not holder.is_alive()
    assert not redis.exists(make_delay_lock(prefix))

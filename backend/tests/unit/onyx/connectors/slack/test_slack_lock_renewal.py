"""The per-credential Slack lock: bounded waits and renewal by its holder."""

from unittest.mock import MagicMock, patch

import pytest
from redis.exceptions import LockNotOwnedError

from onyx.connectors.slack import source_operations as slack_ops
from onyx.connectors.slack.source_operations import (
    OnyxSlackWebClient,
    SlackLockTimeoutError,
)

_TTL = 120.0


class _FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _client(redis: MagicMock) -> OnyxSlackWebClient:
    return OnyxSlackWebClient(delay_lock="lock", delay_key="delay", r=redis)


@pytest.fixture(autouse=True)
def _short_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slack_ops, "ONYX_SLACK_LOCK_TTL", _TTL)
    monkeypatch.setattr(slack_ops, "ONYX_SLACK_LOCK_TOTAL_BLOCKING_TIMEOUT", 600.0)


def test_lock_wait_is_bounded_by_the_total_timeout() -> None:
    redis = MagicMock()
    lock = redis.lock.return_value
    lock.acquire.return_value = False
    parent = MagicMock()

    with (
        patch.object(slack_ops.WebClient, "_perform_urllib_http_request", parent),
        pytest.raises(SlackLockTimeoutError),
    ):
        _client(redis)._perform_urllib_http_request(url="https://x", args={})

    redis.lock.assert_called_once_with("lock", timeout=_TTL)
    lock.acquire.assert_called_once_with(blocking_timeout=600.0)
    parent.assert_not_called()


def test_holder_renews_the_lock_through_a_long_retry_after_wait() -> None:
    redis = MagicMock()
    redis.pttl.return_value = int(5 * _TTL * 1000)
    lock = redis.lock.return_value
    lock.acquire.return_value = True
    clock = _FakeClock()
    client = _client(redis)

    def request(_self: object, *, url: str, args: dict) -> dict:  # noqa: ARG001
        return client._perform_urllib_http_request_internal(url, MagicMock())

    with (
        patch.object(slack_ops.time, "monotonic", clock.monotonic),
        patch.object(slack_ops.time, "sleep", clock.sleep),
        patch.object(slack_ops.WebClient, "_perform_urllib_http_request", request),
        patch.object(
            slack_ops.WebClient, "_perform_urllib_http_request_internal"
        ) as send,
    ):
        send.return_value = {}
        client._perform_urllib_http_request(url="https://x", args={})

    assert sum(clock.sleeps) == pytest.approx(5 * _TTL)
    # No single sleep outlasts the TTL the holder last set.
    assert max(clock.sleeps) < _TTL
    # One renewal before each sleep step, one before the request.
    assert lock.extend.call_count == len(clock.sleeps) + 1
    for call in lock.extend.call_args_list:
        assert call.args == (_TTL,)
        assert call.kwargs == {"replace_ttl": True}
    lock.release.assert_called_once()


def test_lost_lock_does_not_fail_the_request() -> None:
    redis = MagicMock()
    redis.pttl.return_value = -2
    lock = redis.lock.return_value
    lock.acquire.return_value = True
    lock.extend.side_effect = LockNotOwnedError("expired")
    lock.owned.return_value = False
    client = _client(redis)

    def request(_self: object, *, url: str, args: dict) -> dict:  # noqa: ARG001
        return client._perform_urllib_http_request_internal(url, MagicMock())

    with (
        patch.object(slack_ops.WebClient, "_perform_urllib_http_request", request),
        patch.object(
            slack_ops.WebClient, "_perform_urllib_http_request_internal"
        ) as send,
    ):
        send.return_value = {"ok": True}
        result = client._perform_urllib_http_request(url="https://x", args={})

    assert result == {"ok": True}
    lock.release.assert_not_called()

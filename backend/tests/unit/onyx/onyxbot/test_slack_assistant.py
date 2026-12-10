from typing import Any
from unittest.mock import MagicMock

import pytest
from slack_sdk.errors import SlackApiError

from onyx.configs.onyxbot_configs import (
    _DEFAULT_ASSISTANT_PROMPTS,
    _load_assistant_prompts,
)
from onyx.onyxbot.slack import assistant
from onyx.onyxbot.slack.handlers.handle_message import send_msg_ack_to_user
from onyx.onyxbot.slack.models import SlackMessageInfo, ThreadMessage


def _details(
    is_bot_dm: bool,
    msg_ts: str = "200.000",
    thread_ts: str | None = "100.000",
    is_slash_command: bool = False,
) -> SlackMessageInfo:
    return SlackMessageInfo(
        thread_messages=[ThreadMessage(message="question?", sender="User")],
        channel_to_respond="D123",
        msg_to_respond=msg_ts,
        thread_to_respond=thread_ts or msg_ts,
        sender_id="U123",
        email="user@test.com",
        bypass_filters=False,
        is_slash_command=is_slash_command,
        is_bot_dm=is_bot_dm,
    )


def _started_event(**thread: Any) -> dict[str, Any]:
    return {
        "type": "assistant_thread_started",
        "assistant_thread": {"channel_id": "D123", "thread_ts": "100.000", **thread},
    }


def test_prompts_default_when_unset() -> None:
    assert _load_assistant_prompts(None) == _DEFAULT_ASSISTANT_PROMPTS
    assert _load_assistant_prompts("  ") == _DEFAULT_ASSISTANT_PROMPTS


def test_prompts_empty_list_shows_none() -> None:
    assert _load_assistant_prompts("[]") == []


def test_prompts_invalid_values_show_none() -> None:
    assert _load_assistant_prompts("not json") is None
    assert _load_assistant_prompts('{"title": "a", "message": "b"}') is None
    assert _load_assistant_prompts('[{"title": "a"}]') is None


def test_prompts_capped_at_slack_limit() -> None:
    raw = (
        "["
        + ",".join(f'{{"title": "t{i}", "message": "m{i}"}}' for i in range(6))
        + "]"
    )

    prompts = _load_assistant_prompts(raw)

    assert prompts is not None
    assert [prompt["title"] for prompt in prompts] == ["t0", "t1", "t2", "t3"]


def test_thread_started_sets_suggested_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    prompts = [{"title": "Catch me up", "message": "What happened?"}]
    monkeypatch.setattr(assistant, "ONYX_BOT_ASSISTANT_PROMPTS", prompts)
    client = MagicMock()

    assistant.handle_assistant_thread_event(_started_event(), client)

    client.api_call.assert_called_once_with(
        "assistant.threads.setSuggestedPrompts",
        json={"channel_id": "D123", "thread_ts": "100.000", "prompts": prompts},
    )


@pytest.mark.parametrize(
    "event",
    [
        {"type": "assistant_thread_context_changed", "assistant_thread": {}},
        _started_event(channel_id=None),
    ],
)
def test_other_or_incomplete_events_call_nothing(event: dict[str, Any]) -> None:
    client = MagicMock()

    assistant.handle_assistant_thread_event(event, client)

    client.api_call.assert_not_called()


def test_no_prompts_configured_calls_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(assistant, "ONYX_BOT_ASSISTANT_PROMPTS", [])
    client = MagicMock()

    assistant.handle_assistant_thread_event(_started_event(), client)

    client.api_call.assert_not_called()


def test_missing_scope_fails_quietly() -> None:
    client = MagicMock()
    client.api_call.side_effect = SlackApiError(
        "missing_scope", {"error": "missing_scope"}
    )

    assistant.set_assistant_status(client, "D123", "100.000", assistant.THINKING_STATUS)

    client.api_call.assert_called_once()


@pytest.mark.parametrize(
    ("details", "expected"),
    [
        (_details(is_bot_dm=True), True),
        (_details(is_bot_dm=True, thread_ts=None), False),
        (_details(is_bot_dm=False), False),
        (_details(is_bot_dm=True, is_slash_command=True), False),
    ],
)
def test_is_assistant_thread_message(details: SlackMessageInfo, expected: bool) -> None:
    assert assistant.is_assistant_thread_message(details) is expected


def test_ack_sets_thinking_status_in_assistant_thread() -> None:
    client = MagicMock()

    send_msg_ack_to_user(_details(is_bot_dm=True), client)

    client.reactions_add.assert_called_once()
    client.api_call.assert_called_once_with(
        "assistant.threads.setStatus",
        json={
            "channel_id": "D123",
            "thread_ts": "100.000",
            "status": assistant.THINKING_STATUS,
        },
    )


def test_ack_sets_no_status_for_a_top_level_dm() -> None:
    client = MagicMock()

    send_msg_ack_to_user(_details(is_bot_dm=True, thread_ts=None), client)

    client.reactions_add.assert_called_once()
    client.api_call.assert_not_called()

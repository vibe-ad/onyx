"""Slack agent mode ("Agents & AI Apps"): suggested prompts and a working status in the
assistant pane. Optional: without the assistant:write scope these calls fail quietly."""

from typing import Any

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from onyx.configs.onyxbot_configs import ONYX_BOT_ASSISTANT_PROMPTS
from onyx.onyxbot.slack.models import SlackMessageInfo
from onyx.utils.logger import setup_logger

logger = setup_logger()

ASSISTANT_THREAD_STARTED = "assistant_thread_started"
ASSISTANT_THREAD_CONTEXT_CHANGED = "assistant_thread_context_changed"
THINKING_STATUS = "is thinking..."


def is_assistant_thread_event(event: dict[str, Any]) -> bool:
    return event.get("type") in (
        ASSISTANT_THREAD_STARTED,
        ASSISTANT_THREAD_CONTEXT_CHANGED,
    )


def is_assistant_thread_message(details: SlackMessageInfo) -> bool:
    # In agent mode every question is a reply in a DM thread Slack opened, while a
    # plain DM question is top-level. A threaded reply in a plain DM also matches;
    # the status call then fails quietly.
    return (
        details.is_bot_dm
        and not details.is_slash_command
        and details.thread_to_respond is not None
        and details.thread_to_respond != details.msg_to_respond
    )


def _call_assistant_api(
    client: WebClient, method: str, payload: dict[str, Any]
) -> None:
    try:
        client.api_call(method, json=payload)
    except SlackApiError as e:
        logger.debug("%s failed: %s", method, e.response.get("error"))


def set_assistant_status(
    client: WebClient, channel: str, thread_ts: str, status: str
) -> None:
    """An empty status clears it. Slack also clears it when the bot replies in the thread."""
    _call_assistant_api(
        client,
        "assistant.threads.setStatus",
        {"channel_id": channel, "thread_ts": thread_ts, "status": status},
    )


def handle_assistant_thread_event(event: dict[str, Any], client: WebClient) -> None:
    if event.get("type") != ASSISTANT_THREAD_STARTED or not ONYX_BOT_ASSISTANT_PROMPTS:
        return

    thread = event.get("assistant_thread") or {}
    channel = thread.get("channel_id")
    thread_ts = thread.get("thread_ts")
    if not channel or not thread_ts:
        logger.warning("assistant_thread_started without a channel or thread")
        return

    _call_assistant_api(
        client,
        "assistant.threads.setSuggestedPrompts",
        {
            "channel_id": channel,
            "thread_ts": thread_ts,
            "prompts": ONYX_BOT_ASSISTANT_PROMPTS,
        },
    )

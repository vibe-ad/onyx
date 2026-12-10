import json
import os

from onyx.utils.logger import setup_logger

logger = setup_logger()

#####
# Onyx Slack Bot Configs
#####
ONYX_BOT_NUM_RETRIES = int(os.environ.get("ONYX_BOT_NUM_RETRIES", "5"))
# Number of docs to display in "Reference Documents"
ONYX_BOT_NUM_DOCS_TO_DISPLAY = int(os.environ.get("ONYX_BOT_NUM_DOCS_TO_DISPLAY", "5"))
# The "Sources" list at the end of an answer. Off leaves only the inline citation links.
ONYX_BOT_SHOW_SOURCES = os.environ.get("ONYX_BOT_SHOW_SOURCES", "").lower() != "false"
# Prompts Slack suggests when someone opens a conversation with the bot in agent mode
# ("Agents & AI Apps"). A JSON list of {"title": ..., "message": ...}, at most 4; "[]" shows none.
_DEFAULT_ASSISTANT_PROMPTS = [
    {
        "title": "Catch me up",
        "message": "What were the main updates and decisions this week?",
    },
    {
        "title": "What can you do?",
        "message": "What can you help me with, and which sources can you search?",
    },
]
_MAX_ASSISTANT_PROMPTS = 4


def _load_assistant_prompts(raw: str | None) -> list[dict[str, str]] | None:
    if raw is None or not raw.strip():
        return _DEFAULT_ASSISTANT_PROMPTS
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning(
            "ONYX_BOT_ASSISTANT_PROMPTS is not valid JSON; showing no prompts"
        )
        return None
    if not isinstance(parsed, list) or not all(
        isinstance(prompt, dict)
        and isinstance(prompt.get("title"), str)
        and isinstance(prompt.get("message"), str)
        for prompt in parsed
    ):
        logger.warning(
            "ONYX_BOT_ASSISTANT_PROMPTS must be a list of {title, message}; showing no prompts"
        )
        return None
    if len(parsed) > _MAX_ASSISTANT_PROMPTS:
        logger.warning(
            "ONYX_BOT_ASSISTANT_PROMPTS has %d prompts; Slack shows at most %d",
            len(parsed),
            _MAX_ASSISTANT_PROMPTS,
        )
    return [
        {"title": prompt["title"], "message": prompt["message"]}
        for prompt in parsed[:_MAX_ASSISTANT_PROMPTS]
    ]


ONYX_BOT_ASSISTANT_PROMPTS = _load_assistant_prompts(
    os.environ.get("ONYX_BOT_ASSISTANT_PROMPTS")
)
# If the LLM fails to answer, Onyx can still show the "Reference Documents"
ONYX_BOT_DISABLE_DOCS_ONLY_ANSWER = os.environ.get(
    "ONYX_BOT_DISABLE_DOCS_ONLY_ANSWER", ""
).lower() not in ["false", ""]
# When Onyx is considering a message, what emoji does it react with
ONYX_BOT_REACT_EMOJI = os.environ.get("ONYX_BOT_REACT_EMOJI") or "eyes"
# When User needs more help, what should the emoji be
ONYX_BOT_FOLLOWUP_EMOJI = os.environ.get("ONYX_BOT_FOLLOWUP_EMOJI") or "sos"
# What kind of message should be shown when someone gives an AI answer feedback to OnyxBot
# Defaults to Private if not provided or invalid
# Private: Only visible to user clicking the feedback
# Anonymous: Public but anonymous
# Public: Visible with the user name who submitted the feedback
ONYX_BOT_FEEDBACK_VISIBILITY = (
    os.environ.get("ONYX_BOT_FEEDBACK_VISIBILITY") or "private"
)
# Should OnyxBot send an apology message if it's not able to find an answer
# That way the user isn't confused as to why OnyxBot reacted but then said nothing
# Off by default to be less intrusive (don't want to give a notif that just says we couldnt help)
NOTIFY_SLACKBOT_NO_ANSWER = (
    os.environ.get("NOTIFY_SLACKBOT_NO_ANSWER", "").lower() == "true"
)
# Mostly for debugging purposes but it's for explaining what went wrong
# if OnyxBot couldn't find an answer
ONYX_BOT_DISPLAY_ERROR_MSGS = os.environ.get(
    "ONYX_BOT_DISPLAY_ERROR_MSGS", ""
).lower() not in [
    "false",
    "",
]

# Maximum Questions Per Minute, Default Uncapped
ONYX_BOT_MAX_QPM = int(os.environ.get("ONYX_BOT_MAX_QPM") or 0) or None
# Maximum time to wait when a question is queued
ONYX_BOT_MAX_WAIT_TIME = int(os.environ.get("ONYX_BOT_MAX_WAIT_TIME") or 180)

# Time (in minutes) after which a Slack message is sent to the user to remind him to give feedback.
# Set to 0 to disable it (default)
ONYX_BOT_FEEDBACK_REMINDER = int(os.environ.get("ONYX_BOT_FEEDBACK_REMINDER") or 0)

# ONYX_BOT_RESPONSE_LIMIT_PER_TIME_PERIOD is the number of
# responses OnyxBot can send in a given time period.
# Set to 0 to disable the limit.
ONYX_BOT_RESPONSE_LIMIT_PER_TIME_PERIOD = int(
    os.environ.get("ONYX_BOT_RESPONSE_LIMIT_PER_TIME_PERIOD", "5000")
)
# ONYX_BOT_RESPONSE_LIMIT_TIME_PERIOD_SECONDS is the number
# of seconds until the response limit is reset.
ONYX_BOT_RESPONSE_LIMIT_TIME_PERIOD_SECONDS = int(
    os.environ.get("ONYX_BOT_RESPONSE_LIMIT_TIME_PERIOD_SECONDS", "86400")
)

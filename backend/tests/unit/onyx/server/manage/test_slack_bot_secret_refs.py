"""Slack bot tokens accept secret references: admins only, checked with Slack
using the secrets they point at, and resolved when the bot reads them."""

import os
from collections.abc import Generator
from unittest.mock import MagicMock, patch

import pytest

from onyx.db.models import SlackBot as SlackBotModel
from onyx.error_handling.error_codes import OnyxErrorCode
from onyx.error_handling.exceptions import OnyxError
from onyx.server.manage import slack_bot as slack_bot_api
from onyx.server.manage.models import SlackBotCreationRequest
from onyx.utils import secret_refs

_BOT_SECRET = "xoxb-bot-secret-0123456789"
_APP_SECRET = "xapp-app-secret-0123456789"
_BOT_REF = "secretref:env:ONYX_SECRET_REF_TEST_SLACK_BOT"
_APP_REF = "secretref:env:ONYX_SECRET_REF_TEST_SLACK_APP"


@pytest.fixture(autouse=True)
def secrets() -> Generator[None, None, None]:
    with (
        patch.object(secret_refs, "ENABLE_SECRET_REFS", True),
        patch.dict(
            os.environ,
            {
                "ONYX_SECRET_REF_TEST_SLACK_BOT": _BOT_SECRET,
                "ONYX_SECRET_REF_TEST_SLACK_APP": _APP_SECRET,
            },
        ),
    ):
        yield


@pytest.fixture
def slack_validators() -> Generator[dict[str, MagicMock], None, None]:
    with (
        patch.object(slack_bot_api, "validate_bot_token") as bot,
        patch.object(slack_bot_api, "validate_app_token") as app,
        patch.object(slack_bot_api, "validate_user_token") as user,
    ):
        yield {"bot": bot, "app": app, "user": user}


def _request(bot_token: str, app_token: str) -> SlackBotCreationRequest:
    return SlackBotCreationRequest(
        name="onyx", enabled=True, bot_token=bot_token, app_token=app_token
    )


def _admin(is_admin: bool):  # noqa: ANN202
    return patch("onyx.auth.secret_refs.has_global_permission", return_value=is_admin)


def test_admin_ref_is_validated_with_the_secret(
    slack_validators: dict[str, MagicMock],
) -> None:
    with _admin(True):
        slack_bot_api._validate_bot_tokens(MagicMock(), _request(_BOT_REF, _APP_REF))
    slack_validators["bot"].assert_called_once_with(_BOT_SECRET)
    slack_validators["app"].assert_called_once_with(_APP_SECRET)
    slack_validators["user"].assert_called_once_with(None)


def test_non_admin_cannot_add_a_ref(slack_validators: dict[str, MagicMock]) -> None:
    with _admin(False), pytest.raises(OnyxError) as error:
        slack_bot_api._validate_bot_tokens(MagicMock(), _request(_BOT_REF, _APP_REF))
    assert error.value.error_code is OnyxErrorCode.ADMIN_ONLY
    slack_validators["bot"].assert_not_called()


def test_non_admin_may_send_back_a_stored_ref(
    slack_validators: dict[str, MagicMock],
) -> None:
    stored = SlackBotModel(name="onyx", bot_token=_BOT_REF, app_token=_APP_REF)
    with _admin(False):
        slack_bot_api._validate_bot_tokens(
            MagicMock(), _request(_BOT_REF, _APP_REF), stored
        )
    slack_validators["bot"].assert_called_once_with(_BOT_SECRET)


def test_plain_tokens_are_unchanged(slack_validators: dict[str, MagicMock]) -> None:
    with _admin(False):
        slack_bot_api._validate_bot_tokens(
            MagicMock(), _request(_BOT_SECRET, _APP_SECRET)
        )
    slack_validators["bot"].assert_called_once_with(_BOT_SECRET)
    slack_validators["app"].assert_called_once_with(_APP_SECRET)


def test_unreadable_ref_is_invalid_input(
    slack_validators: dict[str, MagicMock],
) -> None:
    missing = "secretref:env:ONYX_SECRET_REF_TEST_SLACK_MISSING"
    with _admin(True), pytest.raises(OnyxError) as error:
        slack_bot_api._validate_bot_tokens(MagicMock(), _request(missing, _APP_REF))
    assert error.value.error_code is OnyxErrorCode.INVALID_INPUT
    slack_validators["bot"].assert_not_called()


def test_model_resolves_the_ref_and_masks_the_stored_value() -> None:
    bot = SlackBotModel(name="onyx", bot_token=_BOT_REF, app_token=_APP_REF)
    assert bot.bot_token is not None and bot.app_token is not None
    assert bot.bot_token.get_value(apply_mask=False) == _BOT_SECRET
    assert bot.app_token.get_value(apply_mask=False) == _APP_SECRET
    assert bot.bot_token.get_stored_value() == _BOT_REF
    assert _BOT_SECRET not in bot.bot_token.get_value(apply_mask=True)

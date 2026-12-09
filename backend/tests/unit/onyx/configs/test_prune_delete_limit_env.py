"""The prune delete limits: a positive value turns a limit on; unset, empty or
invalid values turn it off, and a set invalid value logs a warning."""

import logging

import pytest

from onyx.configs.app_configs import (
    _optional_positive_float_env,
    _optional_positive_int_env,
)

NAME = "PRUNE_TEST_LIMIT"


@pytest.mark.parametrize("raw", [None, ""])
def test_unset_is_off_quietly(
    raw: str | None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    if raw is None:
        monkeypatch.delenv(NAME, raising=False)
    else:
        monkeypatch.setenv(NAME, raw)
    with caplog.at_level(logging.WARNING):
        assert _optional_positive_int_env(NAME) is None
        assert _optional_positive_float_env(NAME) is None
    assert NAME not in caplog.text


def test_positive_values_turn_the_limit_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(NAME, "500")
    assert _optional_positive_int_env(NAME) == 500
    monkeypatch.setenv(NAME, "0.25")
    assert _optional_positive_float_env(NAME) == 0.25


@pytest.mark.parametrize("raw", ["0", "-3", "abc", "nan"])
def test_invalid_values_turn_the_limit_off_loudly(
    raw: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(NAME, raw)
    with caplog.at_level(logging.WARNING):
        assert _optional_positive_float_env(NAME) is None
    assert NAME in caplog.text


def test_a_fraction_is_not_a_count(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(NAME, "1.5")
    with caplog.at_level(logging.WARNING):
        assert _optional_positive_int_env(NAME) is None
    assert NAME in caplog.text

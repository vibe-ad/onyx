"""Reading each pull request and issue on its own, for the fields a listing
leaves out, when GitHub cannot answer that read."""

import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from requests.exceptions import RetryError
from urllib3.exceptions import MaxRetryError, ResponseError

from onyx.connectors.github.connector import (
    GithubConnector,
    _convert_pr_to_document,
    _keeps_listing_data,
)
from onyx.connectors.github.models import (
    GitHubIssue,
    GitHubPullRequest,
    GitHubRepository,
)
from onyx.connectors.github.source_operations import (
    GitHubApiError,
    GitHubRateLimitError,
)
from onyx.connectors.models import ConnectorFailure, Document
from tests.unit.onyx.connectors.github.github_check_helpers import api_error
from tests.unit.onyx.connectors.utils import load_everything_from_checkpoint_connector

_SLEEP = "onyx.connectors.github.connector.sleep_after_rate_limit_exception"


def _retries_exhausted(status: int) -> RetryError:
    """What requests raises once BoundedGithubRetry gives up on a status."""
    return RetryError(
        MaxRetryError(
            None,  # ty: ignore[invalid-argument-type]
            "/repos/acme/widgets/pulls/2",
            ResponseError(ResponseError.SPECIFIC_ERROR.format(status_code=status)),
        )
    )


def _documents(outputs: list[Any]) -> list[Document]:
    return [
        item
        for output in outputs
        for item in output.items
        if isinstance(item, Document)
    ]


def _failures(outputs: list[Any]) -> list[ConnectorFailure]:
    return [
        item
        for output in outputs
        for item in output.items
        if isinstance(item, ConnectorFailure)
    ]


@pytest.mark.parametrize(
    "error",
    [
        api_error(
            422, "The request could not be processed because too many files changed"
        ),
        api_error(422, "Validation Failed"),
        api_error(502, "Server Error"),
        _retries_exhausted(502),
    ],
    ids=["too-many-files", "other-422", "502", "5xx-retries-exhausted"],
)
def test_an_undetailable_pull_request_keeps_its_listing_fields(
    build_github_connector: Callable[..., GithubConnector],
    mock_source_operations: MagicMock,
    create_repo: Callable[..., GitHubRepository],
    create_pr: Callable[..., GitHubPullRequest],
    error: Exception,
) -> None:
    """One pull request GitHub will not read on its own must not fail the run:
    it is indexed from the listing, and the rest of the page is indexed too."""
    github_connector = build_github_connector(include_issues=False)
    mock_source_operations.get_repository.return_value = create_repo()
    listed = [create_pr(number=number) for number in (1, 2, 3)]

    def get_pull_request(
        *,
        repo_full_name: str,  # noqa: ARG001
        number: int,
    ) -> GitHubPullRequest:
        if number == 2:
            raise error
        return listed[number - 1].model_copy(
            update={"detailed": True, "commits": number}
        )

    mock_source_operations.get_pull_request.side_effect = get_pull_request
    mock_source_operations.list_pull_requests.side_effect = [listed, []]

    outputs = load_everything_from_checkpoint_connector(
        github_connector, 0, time.time()
    )

    assert not _failures(outputs)
    docs = _documents(outputs)
    assert [doc.id for doc in docs] == [pr.html_url for pr in listed]
    assert [doc.metadata.get("num_commits") for doc in docs] == ["1", None, "3"]
    assert mock_source_operations.get_pull_request.call_count == 3


@pytest.mark.parametrize(
    "error",
    [
        api_error(401, "Bad credentials"),
        api_error(403, "Resource protected by organization SAML", sso_required=True),
    ],
    ids=["401", "sso"],
)
def test_a_credential_error_on_a_pull_request_fails_the_run(
    build_github_connector: Callable[..., GithubConnector],
    mock_source_operations: MagicMock,
    create_repo: Callable[..., GitHubRepository],
    create_pr: Callable[..., GitHubPullRequest],
    error: GitHubApiError,
) -> None:
    """Every later read would fail the same way."""
    github_connector = build_github_connector(include_issues=False)
    mock_source_operations.get_repository.return_value = create_repo()
    mock_source_operations.list_pull_requests.side_effect = [[create_pr()], []]
    mock_source_operations.get_pull_request.side_effect = error

    with pytest.raises(GitHubApiError) as raised:
        load_everything_from_checkpoint_connector(github_connector, 0, time.time())
    assert raised.value is error


def test_an_issue_github_will_not_read_keeps_its_listing_fields(
    build_github_connector: Callable[..., GithubConnector],
    mock_source_operations: MagicMock,
    create_repo: Callable[..., GitHubRepository],
    create_issue: Callable[..., GitHubIssue],
) -> None:
    github_connector = build_github_connector(include_prs=False)
    mock_source_operations.get_repository.return_value = create_repo()
    listed = [create_issue(number=1), create_issue(number=2)]
    mock_source_operations.list_issues.side_effect = [listed, []]
    mock_source_operations.get_issue.side_effect = api_error(502, "Server Error")

    outputs = load_everything_from_checkpoint_connector(
        github_connector, 0, time.time()
    )

    assert not _failures(outputs)
    assert [doc.id for doc in _documents(outputs)] == [
        issue.html_url for issue in listed
    ]


def test_a_page_older_than_the_window_reads_no_item(
    build_github_connector: Callable[..., GithubConnector],
    mock_source_operations: MagicMock,
    create_repo: Callable[..., GitHubRepository],
    create_pr: Callable[..., GitHubPullRequest],
    create_issue: Callable[..., GitHubIssue],
) -> None:
    """An incremental run stops at the first item older than the window,
    before it reads any item on its own."""
    github_connector = build_github_connector()
    mock_source_operations.get_repository.return_value = create_repo()
    old = datetime(2023, 1, 1, tzinfo=timezone.utc)
    mock_source_operations.list_pull_requests.side_effect = [
        [create_pr(number=number, updated_at=old) for number in (1, 2, 3)]
    ]
    mock_source_operations.list_issues.side_effect = [
        [create_issue(number=number, updated_at=old) for number in (4, 5)]
    ]

    outputs = load_everything_from_checkpoint_connector(
        github_connector,
        datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp(),
        time.time(),
    )

    assert not _documents(outputs)
    mock_source_operations.get_pull_request.assert_not_called()
    mock_source_operations.get_issue.assert_not_called()


def test_a_rate_limit_on_a_pull_request_waits_and_retries(
    build_github_connector: Callable[..., GithubConnector],
    mock_source_operations: MagicMock,
    create_repo: Callable[..., GitHubRepository],
    create_pr: Callable[..., GitHubPullRequest],
) -> None:
    github_connector = build_github_connector(include_issues=False)
    mock_source_operations.get_repository.return_value = create_repo()
    listed = create_pr(number=1)
    mock_source_operations.list_pull_requests.side_effect = [[listed], []]
    mock_source_operations.get_pull_request.side_effect = [
        GitHubRateLimitError("403 rate limited", status_code=403, secondary=False),
        listed.model_copy(update={"detailed": True, "commits": 7}),
    ]

    with patch(_SLEEP) as mock_sleep:
        outputs = load_everything_from_checkpoint_connector(
            github_connector, 0, time.time()
        )

    assert mock_sleep.call_count == 1
    assert not _failures(outputs)
    assert [doc.metadata["num_commits"] for doc in _documents(outputs)] == ["7"]


def test_a_rate_limit_that_outlasts_the_retries_fails_the_run(
    build_github_connector: Callable[..., GithubConnector],
    mock_source_operations: MagicMock,
    create_repo: Callable[..., GitHubRepository],
    create_pr: Callable[..., GitHubPullRequest],
) -> None:
    github_connector = build_github_connector(include_issues=False)
    mock_source_operations.get_repository.return_value = create_repo()
    mock_source_operations.list_pull_requests.side_effect = [[create_pr()], []]
    mock_source_operations.get_pull_request.side_effect = GitHubRateLimitError(
        "403 rate limited", status_code=403, secondary=False
    )

    with patch(_SLEEP), pytest.raises(GitHubRateLimitError):
        load_everything_from_checkpoint_connector(github_connector, 0, time.time())


@pytest.mark.parametrize(
    "error,keeps",
    [
        (api_error(422, "too many files changed"), True),
        (api_error(504, "Gateway Timeout"), True),
        (_retries_exhausted(503), True),
        (_retries_exhausted(403), False),
        (api_error(404, "Not Found"), False),
        (api_error(403, "Resource not accessible"), False),
        (GitHubRateLimitError("rate limited", status_code=429, secondary=False), False),
        (RuntimeError("boom"), False),
    ],
)
def test_which_errors_keep_the_listing_fields(error: Exception, keeps: bool) -> None:
    assert _keeps_listing_data(error) is keeps


def test_a_listing_pull_request_has_no_none_strings_in_metadata() -> None:
    listed = GitHubPullRequest.from_raw(
        {
            "number": 1,
            "title": "Add widgets",
            "state": "closed",
            "html_url": "https://github.com/acme/widgets/pull/1",
            "created_at": "2024-01-01T00:00:00Z",
            "updated_at": "2024-01-02T00:00:00Z",
            "closed_at": "2024-01-02T00:00:00Z",
            "merged_at": "2024-01-02T00:00:00Z",
            "base": {"repo": {"full_name": "acme/widgets"}},
        },
        detailed=False,
    )

    document = _convert_pr_to_document(listed, None, lambda _login: None)

    metadata = document.metadata
    assert "None" not in metadata.values()
    assert "num_commits" not in metadata
    assert "num_files_changed" not in metadata
    assert "merged_by" not in metadata
    assert metadata["merged"] == "True"


def test_an_open_listing_pull_request_is_not_merged() -> None:
    listed = GitHubPullRequest.from_raw(
        {
            "number": 1,
            "title": "Add widgets",
            "state": "open",
            "html_url": "https://github.com/acme/widgets/pull/1",
            "base": {"repo": {"full_name": "acme/widgets"}},
        },
        detailed=False,
    )

    document = _convert_pr_to_document(listed, None, lambda _login: None)

    assert document.metadata["merged"] == "False"
    assert "closed_at" not in document.metadata
    assert "merged_at" not in document.metadata

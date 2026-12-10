import pytest
from slack_sdk.models.blocks import ContextBlock, DividerBlock, SectionBlock

from onyx.chat.models import ChatBasicResponse
from onyx.configs.constants import DocumentSource
from onyx.context.search.models import SearchDoc
from onyx.onyxbot.slack import blocks
from onyx.onyxbot.slack.models import SlackMessageInfo, ThreadMessage
from onyx.server.query_and_chat.streaming_models import CitationInfo


def _answer() -> ChatBasicResponse:
    doc = SearchDoc(
        document_id="doc-1",
        chunk_ind=0,
        semantic_identifier="Example Doc",
        link="https://example.com/doc",
        blurb="Some blurb",
        source_type=DocumentSource.FILE,
        boost=0,
        hidden=False,
        metadata={},
        score=0.0,
        match_highlights=[],
        updated_at=None,
        primary_owners=None,
        secondary_owners=None,
        is_internet=False,
    )
    return ChatBasicResponse(
        answer="The answer [[1]](https://example.com/doc).",
        answer_citationless="The answer.",
        top_documents=[doc],
        error_msg=None,
        message_id=1,
        citation_info=[CitationInfo(citation_number=1, document_id="doc-1")],
    )


def _message_info() -> SlackMessageInfo:
    return SlackMessageInfo(
        thread_messages=[ThreadMessage(message="question?", sender="User")],
        channel_to_respond="C123",
        msg_to_respond="111.222",
        thread_to_respond="111.222",
        sender_id="U123",
        email="user@test.com",
        bypass_filters=True,
        is_slash_command=False,
        is_bot_dm=False,
    )


def _build() -> list:
    return blocks.build_slack_response_blocks(
        answer=_answer(),
        message_info=_message_info(),
        channel_conf=None,
        feedback_reminder_id=None,
        skip_ai_feedback=True,
        skip_restated_question=True,
    )


def _has_sources(built: list) -> bool:
    return any(
        isinstance(block, SectionBlock)
        and block.text is not None
        and block.text.text == "*Sources:*"
        for block in built
    )


def test_sources_list_shown_by_default() -> None:
    built = _build()

    assert _has_sources(built)
    assert any(isinstance(block, ContextBlock) for block in built)


def test_sources_list_hidden_keeps_inline_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(blocks, "ONYX_BOT_SHOW_SOURCES", False)

    built = _build()

    assert not _has_sources(built)
    assert not any(isinstance(block, (ContextBlock, DividerBlock)) for block in built)
    answer_text = " ".join(
        block.text.text
        for block in built
        if isinstance(block, SectionBlock) and block.text is not None
    )
    assert "<https://example.com/doc|[1]>" in answer_text

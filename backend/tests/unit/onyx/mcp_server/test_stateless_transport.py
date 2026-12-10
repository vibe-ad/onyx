"""The MCP server keeps no session state, so a client survives a server restart.

A session id issued by a replaced pod must not make later requests fail.
"""

import httpx
import pytest

from onyx.mcp_server import api as mcp_api

_HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}
_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}
_LIST_TOOLS = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}


@pytest.mark.asyncio
async def test_unknown_session_id_does_not_fail_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mcp_api.mcp_server, "auth", None)
    # Other tests build this app too, and Prometheus collectors register once
    # per process.
    monkeypatch.setattr(mcp_api, "expose_prometheus_metrics", lambda *_: None)
    app = mcp_api.create_mcp_fastapi_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://mcp"
        ) as client:
            initialized = await client.post("/", json=_INITIALIZE, headers=_HEADERS)
            listed = await client.post(
                "/",
                json=_LIST_TOOLS,
                headers={**_HEADERS, "mcp-session-id": "issued-by-a-replaced-pod"},
            )

    assert initialized.status_code == 200
    assert "mcp-session-id" not in initialized.headers
    assert listed.status_code == 200
    assert "search_indexed_documents" in listed.text

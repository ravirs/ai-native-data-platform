import asyncio
import json
import socket
import threading
import time

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from platform_app.mcp_server import make_server


@pytest.fixture(scope="module")
def url(service, tokens):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = make_server(service).streamable_http_app(stateless_http=True, json_response=True)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp"
    server.should_exit = True


def call(url, token, tool, args=None):
    async def go():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http:
            async with Client(streamable_http_client(url, http_client=http)) as c:
                if tool is None:
                    return c.protocol_version, (await c.list_tools()).tools
                return await c.call_tool(tool, args or {})
    return asyncio.run(go())


def data(result):
    assert not result.is_error, result.content
    return result.structured_content or json.loads(result.content[0].text)


def test_tools_are_read_only_and_none_takes_sql(url, tokens):
    version, tools = call(url, tokens["ana"], None)
    assert version == "2026-07-28"
    assert {t.name for t in tools} == {"list_metrics", "describe_metric", "query_metrics"}
    for t in tools:
        assert t.annotations.read_only_hint
        assert "sql" not in json.dumps(t.input_schema).lower()


def test_each_token_gets_its_own_access(url, tokens, service):
    q = {"metrics": ["net_revenue"], "group_by": ["store__region"], "question": "Revenue by region"}
    everyone, north = data(call(url, tokens["ana"], "query_metrics", q)), data(call(url, tokens["rosa"], "query_metrics", q))
    assert len(everyone["rows"]) == 4 and [r[0] for r in north["rows"]] == ["North"]
    assert north["rows"][0] in everyone["rows"]
    assert "Covers only the North region." in north["notes"]
    e = service.audit.read(1)[0]
    assert (e["user"], e["client"], e["question"]) == ("rosa", "mcp", "Revenue by region")


def test_restricted_metrics_are_hidden_and_refused(url, tokens):
    assert "gross_profit" not in {m["name"] for m in data(call(url, tokens["ana"], "list_metrics"))["metrics"]}
    assert call(url, tokens["ana"], "describe_metric", {"name": "gross_profit"}).is_error
    r = call(url, tokens["ana"], "query_metrics", {"metrics": ["gross_profit"]})
    assert r.is_error and "may not use" in r.content[0].text


def test_no_or_wrong_token_is_turned_away(url):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    head = {"Accept": "application/json, text/event-stream"}
    for h in ({}, {"Authorization": "Bearer nope"}):
        assert httpx2.post(url, json=body, headers={**head, **h}).status_code == 401


def test_page_and_agent_get_the_same_number(url, tokens, service, user):
    from platform_app.ask import ask
    from platform_app.planner import KeywordPlanner
    page = ask(service, KeywordPlanner(), user("ana"), "What was net revenue in 2026?").result.rows
    agent = data(call(url, tokens["ana"], "query_metrics", {"metrics": ["net_revenue"], "start_date": "2026-01-01", "end_date": "2026-12-31"}))
    assert agent["rows"] == page
    assert [e["client"] for e in service.audit.read(2)] == ["mcp", "web"]

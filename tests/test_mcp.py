"""MCP discovery and credential boundary through the official client."""

import asyncio
import secrets
from unittest.mock import Mock

import jwt
import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from test_access import claims

from knowledgecore import mcp_server
from knowledgecore.access import Principal
from knowledgecore.corpus import Role


def test_mcp_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = secrets.token_hex(32)
    monkeypatch.setenv("KC_JWT_SECRET", secret)
    monkeypatch.delenv("KC_ACCESS_TOKEN", raising=False)
    lookup = Mock(return_value={"matches": []})
    monkeypatch.setattr(mcp_server, "lookup", lookup)

    async def exercise() -> None:
        async with create_connected_server_and_client_session(mcp_server.server) as client:
            tools = (await client.list_tools()).tools
            assert {tool.name for tool in tools} == {"search_knowledge", "get_document"}
            assert all(tool.annotations and tool.annotations.readOnlyHint for tool in tools)
            result = await client.call_tool("get_document", {"doc_id": "oakline-faq"})
            assert result.isError and result.structuredContent == {"error": "unauthorized"}
            monkeypatch.setenv("KC_ACCESS_TOKEN", jwt.encode(claims(), secret, algorithm="HS256"))
            for name, args in [
                ("search_knowledge", {"query": "returns", "tenant": "lale"}),
                ("search_knowledge", {"query": "returns", "k": True}),
                ("get_document", {"doc_id": "oakline-faq", "role": "staff"}),
                ("get_document", {"doc_id": "oakline-faq", "limit": 21}),
            ]:
                result = await client.call_tool(name, args)
                assert result.isError and result.structuredContent == {"error": "invalid_arguments"}
            lookup.assert_not_called()
            result = await client.call_tool("search_knowledge", {"query": "returns"})
            assert not result.isError and result.structuredContent == {"matches": []}
            lookup.assert_called_once_with(Principal("oakline", Role.CUSTOMER), mcp_server.Search(query="returns"))
            lookup.return_value = {"chunks": [{"text": "KC-0123456789"}]}
            result = await client.call_tool("get_document", {"doc_id": "oakline-faq"})
            assert result.isError and result.structuredContent == {"error": "unsafe_content"}

    asyncio.run(exercise())

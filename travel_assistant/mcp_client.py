"""Starts the stdio MCP servers and discovers their tools."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

from .config import MCP_ROOT, ConfigError, server_env

SERVERS = ("airline", "itinerary")


@asynccontextmanager
async def connect(server_python: str, dataset: Path) -> AsyncIterator[list[BaseTool]]:
    """Keep both servers running inside the block and yield every tool they offer."""
    if not Path(server_python).exists():
        raise ConfigError(f"MCP Python not found at {server_python}. Run ./setup.sh first.")
    client = MultiServerMCPClient(
        {
            name: {
                "transport": "stdio",
                "command": server_python,
                "args": [str(MCP_ROOT / "servers" / f"{name}.py")],
                "env": server_env(dataset),
                "cwd": str(MCP_ROOT),
            }
            for name in SERVERS
        }
    )
    async with AsyncExitStack() as stack:
        tools: list[BaseTool] = []
        for name in SERVERS:
            session = await stack.enter_async_context(client.session(name))
            tools += await load_mcp_tools(session, server_name=name)
        yield tools

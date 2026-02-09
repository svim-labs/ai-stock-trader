"""MCP Client for connecting to MCP server via SSE transport"""

import logging
from contextlib import AsyncExitStack
from typing import Any, Optional

from mcp import ClientSession, types
from mcp.client.sse import sse_client

logger = logging.getLogger(__name__)


class MCPClient:
    """Client for connecting to MCP server via SSE"""

    def __init__(self, url: str):
        """
        Initialize MCP client

        Args:
            url: SSE endpoint URL for the MCP server
        """
        self.url = url
        self.session: Optional[ClientSession] = None
        self.exit_stack = AsyncExitStack()
        self._tools: list[types.Tool] = []

    async def connect(self, timeout: float = 30.0, sse_read_timeout: float = 300.0) -> list[types.Tool]:
        """
        Connect to MCP server and discover available tools

        Args:
            timeout: HTTP timeout for regular operations (in seconds)
            sse_read_timeout: Timeout for SSE read operations (in seconds)

        Returns:
            List of available tools from the server
        """
        logger.info(f"Connecting to MCP server at {self.url}")

        # Create SSE client transport with custom timeouts
        sse_transport = await self.exit_stack.enter_async_context(
            sse_client(
                url=self.url,
                timeout=timeout,
                sse_read_timeout=sse_read_timeout,
            )
        )
        read_stream, write_stream = sse_transport

        # Create client session
        self.session = await self.exit_stack.enter_async_context(
            ClientSession(read_stream, write_stream)
        )

        # Initialize the session
        await self.session.initialize()

        # List available tools
        tools_response = await self.session.list_tools()
        self._tools = tools_response.tools

        logger.info(f"Connected successfully. Found {len(self._tools)} tools")
        return self._tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        """
        Call a tool on the MCP server

        Args:
            name: Name of the tool to call
            arguments: Arguments to pass to the tool

        Returns:
            Tool result as string
        """
        if not self.session:
            raise RuntimeError("Not connected to MCP server. Call connect() first.")

        logger.debug(f"Calling tool '{name}' with arguments: {arguments}")

        try:
            result = await self.session.call_tool(name, arguments)
            # Extract text content from result
            if isinstance(result.content, list):
                # MCP returns list of content items
                text_parts = []
                for item in result.content:
                    if isinstance(item, types.TextContent):
                        text_parts.append(item.text)
                    elif isinstance(item, dict) and "text" in item:
                        text_parts.append(item["text"])
                    else:
                        text_parts.append(str(item))
                return "\n".join(text_parts)
            elif isinstance(result.content, str):
                return result.content
            else:
                return str(result.content)
        except Exception as e:
            logger.error(f"Error calling tool '{name}': {e}")
            raise

    def get_tools_for_llm(self) -> list[dict[str, Any]]:
        """
        Convert MCP tools to OpenAI/litellm-compatible format

        Returns:
            List of tools in OpenAI function calling format
        """
        tools = []
        for tool in self._tools:
            tools.append({
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": tool.inputSchema.model_dump() if hasattr(tool.inputSchema, "model_dump") else tool.inputSchema,
                },
            })
        return tools

    @property
    def tools(self) -> list[types.Tool]:
        """Get list of available tools"""
        return self._tools

    async def close(self):
        """Close the connection and cleanup resources"""
        await self.exit_stack.aclose()
        self.session = None
        logger.info("MCP client disconnected")

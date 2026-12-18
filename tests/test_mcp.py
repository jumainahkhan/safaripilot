"""safaripilot starts as an MCP server over stdio and lists its tools."""

import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def test_stdio_lists_tools():
    params = StdioServerParameters(command=sys.executable, args=["-m", "safaripilot", "serve"])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        init = await s.initialize()
        assert init.server_info.name == "safaripilot"
        names = {t.name for t in (await s.list_tools()).tools}
    assert {"list_tabs", "new_tab", "click", "type", "fill_form", "screenshot", "read_page"} <= names
    assert {"click_at", "type_at", "run_js", "paste"} <= names

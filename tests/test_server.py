import asyncio
import os
import sys

import pytest

from blendermcp.server import parse_handlers


def test_handlers_parse():
    specs = parse_handlers()
    names = {s["name"] for s in specs}
    assert len(specs) >= 70
    assert {"camera_orbit", "humanoid_rig", "gn_preset", "render_animation", "exec_python", "bpy_describe"} <= names
    assert all(s["doc"] for s in specs)


def test_mcp_roundtrip():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "blendermcp"], env=dict(os.environ))
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = {t.name: t for t in (await s.list_tools()).tools}
                out = None
                if os.environ.get("BLENDER_BIN") or __import__("shutil").which("blender"):
                    res = await s.call_tool("new_scene", {"preset": "1:1"})
                    out = res
                return tools, out

    tools, out = asyncio.run(go())
    schema = getattr(tools["camera_orbit"], "input_schema", None) or getattr(tools["camera_orbit"], "inputSchema", {})
    assert "camera_orbit" in tools and "properties" in schema
    if out is not None:
        assert not (getattr(out, "isError", None) or getattr(out, "is_error", False))

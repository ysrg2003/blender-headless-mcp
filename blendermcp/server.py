"""MCP server: tools are generated from blendermcp/handlers.py (parsed with ast; never imported here)."""
from __future__ import annotations

import ast
import inspect
import os
import typing
from typing import Any, Optional

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from .bridge import Bridge, BlenderError

HANDLERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "handlers.py")
HOST_HANDLERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "host_handlers.py")
_NS = {"list": list, "dict": dict, "str": str, "int": int, "float": float, "bool": bool, "Any": Any,
       "Optional": Optional, "None": None}
SLOW = {"render_frame": 3600, "render_animation": 14400}


def parse_handlers(path: str = HANDLERS) -> list[dict]:
    """Return [{name, params:[(name, annotation|Any, default|empty)], doc}] for public handlers."""
    tree = ast.parse(open(path, encoding="utf-8").read())
    out = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
            continue
        a = node.args
        pos = a.args
        defaults = [inspect.Parameter.empty] * (len(pos) - len(a.defaults)) + [ast.literal_eval(d) for d in a.defaults]
        params = []
        for arg, d in zip(pos, defaults):
            ann: Any = Any
            if arg.annotation is not None:
                ann = eval(ast.unparse(arg.annotation), {"__builtins__": {}}, _NS)  # noqa: S307  our own file
            params.append((arg.arg, ann, d))
        out.append({"name": node.name, "params": params, "doc": ast.get_docstring(node) or node.name})
    return out


def make_server(bridge: Bridge | None = None):
    bridge = bridge or Bridge()
    mcp = _Server("blender-headless")
    for spec in parse_handlers():
        sig = inspect.Signature([
            inspect.Parameter(n, inspect.Parameter.POSITIONAL_OR_KEYWORD, default=d, annotation=ann)
            for n, ann, d in spec["params"]])

        def make(name, timeout):
            def tool(**kwargs):
                try:
                    res = bridge.call(name, kwargs, timeout=timeout)
                except BlenderError as e:
                    raise ValueError(str(e)) from None
                if name == "photo_to_scene" and isinstance(res, dict) and "camera_distance" in res:
                    # prevention layer: tell the agent the safe camera envelope for this scene, so paths
                    # are planned inside it rather than corrected after artifacts render
                    from .envelope import camera_envelope
                    half_w = res["photo_region"][0] / 2
                    half_h = res["photo_region"][1] / 2
                    res["camera_envelope"] = camera_envelope(
                        half_w, half_h, depth_raise=res["depth_scale"] * res["plane_height"] * 0.15,
                        cam_start=[0.0, 0.0, res["camera_distance"]], margin=res["margin"],
                        lens=res["lens"], res=tuple(res["resolution"]))
                return res
            return tool

        fn = make(spec["name"], SLOW.get(spec["name"], 600))
        fn.__name__ = spec["name"]
        fn.__doc__ = spec["doc"]
        fn.__signature__ = sig
        fn.__annotations__ = {n: ann for n, ann, _ in spec["params"]}
        mcp.tool()(fn)
    # host-side tools run in this process, not in Blender
    import importlib
    host_mod = importlib.import_module(".host_handlers", __package__)
    host_mod._set_bridge(bridge)
    for spec in parse_handlers(HOST_HANDLERS):
        fn = getattr(host_mod, spec["name"])
        fn.__doc__ = spec["doc"]
        mcp.tool()(fn)
    mcp._bridge = bridge  # keep reference
    return mcp


def main() -> None:
    make_server().run()


if __name__ == "__main__":
    main()

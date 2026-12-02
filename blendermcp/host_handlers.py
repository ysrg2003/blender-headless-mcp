"""Host-side MCP tools: these run in the MCP server process (not inside Blender). The server registers them
alongside the Blender handlers parsed from handlers.py."""
from __future__ import annotations


def estimate_depth(image_path: str, out_path: str = "", long_side: int = 768, blur: float = 4.0,
                   gamma: float = 0.5) -> dict:
    """Estimate a depth map for a photo with Depth Anything V2 small (ONNX, CPU; ~94 MB model, downloaded once and
    cached; override the location with the DEPTH_MODEL env var). Returns a 16-bit PNG (brighter = closer) plus its
    size. Feed the result to the photo_to_scene Blender tool to build a parallax scene."""
    from .depth import estimate_depth as _run
    return _run(image_path, out_path or None, long_side=long_side, blur=blur, gamma=gamma)

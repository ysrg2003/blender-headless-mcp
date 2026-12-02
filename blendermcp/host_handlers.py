"""Host-side MCP tools: these run in the MCP server process (not inside Blender). The server registers them
alongside the Blender handlers parsed from handlers.py."""
from __future__ import annotations

_BRIDGE = None


def _set_bridge(bridge) -> None:  # called by server.make_server; not a tool (leading underscore)
    global _BRIDGE
    _BRIDGE = bridge


def estimate_depth(image_path: str, out_path: str = "", long_side: int = 768, blur: float = 4.0,
                   gamma: float = 0.5) -> dict:
    """Estimate a depth map for a photo with Depth Anything V2 small (ONNX, CPU; ~94 MB model, downloaded once and
    cached; override the location with the DEPTH_MODEL env var). Returns a 16-bit PNG (brighter = closer) plus its
    size. Feed the result to the photo_to_scene Blender tool to build a parallax scene."""
    from .depth import estimate_depth as _run
    return _run(image_path, out_path or None, long_side=long_side, blur=blur, gamma=gamma)


def validate_frames(frames: list[int], probe_scale: float = 0.5) -> dict:
    """Self-check backstop for any camera work: render the given frames as probe stills (at probe_scale of the
    render size for speed) and analyze them for the classic parallax artifacts - mirror-fold seams, edge
    exposure (holes/flat bands at frame edges), smeared streaks and blank frames. Returns {clean,
    issues: {frame: [...]}}. Run it after keyframing camera moves, before committing to a full render."""
    import tempfile
    from .flythrough import _probe
    from .qa import analyze_frames
    tmpdir = tempfile.mkdtemp(prefix="validate_frames_")
    paths = _probe(_BRIDGE, [int(f) for f in frames], tmpdir, probe_scale)
    issues = analyze_frames(paths)
    return {"clean": not issues, "issues": {str(f): iss for f, iss in issues.items()}}


def photo_flythrough(image_path: str, moves: list[dict], depth_path: str = "", out: str = "flythrough.mp4",
                     frame_start: int = 1, frame_end: int = 240, width: int = 540, height: int = 960,
                     fps: int = 24, samples: int = 2, depth_scale: float = 0.5, margin: float = 2.0,
                     grid: int = 240, plane_height: float = 2.0, lens: float = 50.0,
                     shake: dict = None, probe_frames: list = None, probe_scale: float = 0.5,
                     max_adjust_rounds: int = 3, render_anyway: bool = False) -> dict:
    """One-call photo -> cinematic 2.5D fly-through with built-in QA. Two layers of protection: (1) PREVENTION -
    the safe camera envelope of the scene is computed from the depth budget and geometry, and every move in
    `moves` (same shape as the camera_move tool: to_location [x,y,z] in metres, optional from_location,
    to_rotation_deg [tilt, pan, roll] in degrees, start_frame/end_frame, easing) is clamped into it before
    rendering, so the margin fold and scene edge stay out of frame by construction; the envelope is returned
    so you can plan inside it. (2) SELF-CHECK - probe frames along the path are rendered and analyzed for
    seams, edge exposure, smears and blank frames; failing poses are pulled back and re-probed up to
    max_adjust_rounds. The mp4 is rendered only when probes are clean (unless render_anyway), then spot-checked
    from the encoded file. depth_path: reuse an estimate_depth result; empty = estimate here. shake: e.g.
    {\"strength\": 0.012, \"speed\": 3} for a gentle handheld float. Returns {video, clean, envelope, clamps,
    attempts, unresolved, mp4_spot_check}."""
    from .flythrough import photo_flythrough as _run
    return _run(_BRIDGE, image_path, moves, depth_path=depth_path, out=out, frame_start=frame_start,
                frame_end=frame_end, width=width, height=height, fps=fps, samples=samples,
                depth_scale=depth_scale, margin=margin, grid=grid, plane_height=plane_height, lens=lens,
                shake=shake, probe_frames=probe_frames, probe_scale=probe_scale,
                max_adjust_rounds=max_adjust_rounds, render_anyway=render_anyway)

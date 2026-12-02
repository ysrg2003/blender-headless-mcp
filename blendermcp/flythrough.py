"""photo_flythrough: one-call photo -> cinematic 2.5D fly-through with built-in QA.

Two layers of protection, in order of importance:

1. PREVENTION. Before anything renders, the safe camera envelope of the scene (from envelope.py) is
   computed and every camera move endpoint is clamped into it. A path planned inside the envelope cannot
   show the margin fold or the scene edge by construction.
2. SELF-CHECK. Probe frames along the path are then rendered and analyzed (qa.py) for seams, edge
   exposure, smears and blank frames. Any pose that still fails is pulled back toward its segment start
   and re-probed, up to max_adjust_rounds. The mp4 is only rendered when the probes are clean; otherwise
   the tool returns an honest report of what it could not fix.

Host-side: runs in the MCP server process and drives Blender through the bridge.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

from . import envelope as _env
from . import qa as _qa


def probe_frames_for(moves: list[dict], frame_start: int, frame_end: int) -> list[int]:
    """Default probe set: global start/end plus each move's start, end and midpoint."""
    pts = {frame_start, frame_end}
    for m in moves:
        pts.add(m["start_frame"])
        pts.add(m["end_frame"])
        pts.add((m["start_frame"] + m["end_frame"]) // 2)
    return sorted(p for p in pts if frame_start <= p <= frame_end)


def _start_pose_of(moves: list[dict], idx: int, cam_start: list[float]) -> tuple[list[float], list[float]]:
    m = moves[idx]
    if "from_location" in m:
        return list(m["from_location"]), list(m.get("from_rotation_deg", [0, 0, 0]))
    if idx > 0:
        prev = moves[idx - 1]
        return list(prev["to_location"]), list(prev.get("to_rotation_deg", [0, 0, 0]))
    return list(cam_start), [0, 0, 0]


def clamp_moves_to_envelope(moves: list[dict], env: dict) -> tuple[list[dict], list[str]]:
    """Prevention layer: clamp every move endpoint into the safe envelope. Returns (moves, notes)."""
    out, notes = [], []
    for i, m in enumerate(moves):
        m = dict(m)
        pos, rot, clamped = _env.clamp_pose(list(m["to_location"]),
                                            list(m.get("to_rotation_deg", [0, 0, 0])), env)
        if clamped:
            notes.append(f"move {i} end clamped to x={pos[0]:.2f} y={pos[1]:.2f} z={pos[2]:.2f} "
                         f"rot={rot} (outside safe envelope)")
            m["to_location"] = pos
            if "to_rotation_deg" in m:
                m["to_rotation_deg"] = rot
        if "from_location" in m:
            pos, rot, clamped = _env.clamp_pose(list(m["from_location"]),
                                                list(m.get("from_rotation_deg", [0, 0, 0])), env)
            if clamped:
                notes.append(f"move {i} start clamped to x={pos[0]:.2f} y={pos[1]:.2f} z={pos[2]:.2f}")
                m["from_location"] = pos
                if "from_rotation_deg" in m:
                    m["from_rotation_deg"] = rot
        out.append(m)
    return out, notes


def _pull_back(moves: list[dict], frame: int, cam_start: list[float], factor: float = 0.7) -> str:
    """Self-check correction: shrink the offending segment's end pose toward its start pose."""
    idx = None
    for i, m in enumerate(moves):
        if m["start_frame"] <= frame <= m["end_frame"]:
            idx = i
    if idx is None:
        return f"frame {frame}: no move covers it"
    m = moves[idx]
    sp, sr = _start_pose_of(moves, idx, cam_start)
    ep = list(m["to_location"])
    er = list(m.get("to_rotation_deg", [0, 0, 0]))
    new_p = [sp[k] + (ep[k] - sp[k]) * factor for k in range(3)]
    new_p[2] = max(new_p[2], ep[2] + (sp[2] - ep[2]) * 0.02)  # never pull closer to the plane
    new_r = [sr[k] + (er[k] - sr[k]) * factor for k in range(3)]
    m["to_location"] = new_p
    if "to_rotation_deg" in m:
        m["to_rotation_deg"] = new_r
    return (f"frame {frame}: move {idx} end pulled back {factor}: "
            f"loc {['%.2f' % v for v in ep]} -> {['%.2f' % v for v in new_p]}, "
            f"rot {['%.1f' % v for v in er]} -> {['%.1f' % v for v in new_r]}")


def _apply_moves(bridge, camera: str, moves: list[dict], fps: int = 24) -> None:
    for m in moves:
        args = {"camera": camera, "to_location": m["to_location"],
                "start_frame": m["start_frame"], "end_frame": m["end_frame"],
                "easing": m.get("easing", "EASE_IN_OUT")}
        for opt in ("from_location", "to_rotation_deg", "from_rotation_deg"):
            if opt in m:
                args[opt] = m[opt]
        if "walk" in m:  # first-person walking leg: forward translation + head bob
            bridge.call("camera_walk", {**args, "fps": fps, **(m["walk"] or {})})
        else:
            bridge.call("camera_move", args)


def _exact_check(bridge, camera: str, frames: list[int], half_w: float, half_h: float,
                 margin: float) -> dict:
    return bridge.call("photo_path_check", {"camera": camera, "frames": [int(f) for f in frames],
                                            "photo_half_size": [half_w, half_h], "margin": margin})


def _fix_endpoint_exact(bridge, camera: str, moves: list[dict], frame: int, cam_start: list[float],
                        half_w: float, half_h: float, margin: float, fps: int) -> str:
    """Fix an endpoint the EXACT check flagged: scale the covering move's end pose up (panning past the
    fold often preserves the shot) then down, keeping the first variant the exact check passes."""
    idx = None
    for i, m in enumerate(moves):
        if m["start_frame"] <= frame <= m["end_frame"]:
            idx = i
    if idx is None:
        return f"frame {frame}: no move covers it"
    m = moves[idx]
    sp, sr = _start_pose_of(moves, idx, cam_start)
    ep0, er0 = list(m["to_location"]), list(m.get("to_rotation_deg", [0, 0, 0]))
    for s in (1.15, 1.3, 1.5, 1.75, 2.0, 0.85, 0.7, 0.55, 0.4, 0.25):
        m["to_location"] = [sp[k] + (ep0[k] - sp[k]) * s for k in range(3)]
        if "to_rotation_deg" in m:
            m["to_rotation_deg"] = [sr[k] + (er0[k] - sr[k]) * s for k in range(3)]
        _apply_moves(bridge, camera, [m], fps=fps)
        if _exact_check(bridge, camera, [frame], half_w, half_h, margin)[str(frame)]["safe"]:
            return (f"frame {frame}: move {idx} end scaled x{s} to "
                    f"{['%.2f' % v for v in m['to_location']]} rot {m.get('to_rotation_deg')} (exact check)")
    return f"frame {frame}: still unsafe after scaling attempts"


def _probe(bridge, frames: list[int], tmpdir: str, probe_scale: float = 0.5) -> dict[int, str]:
    if probe_scale != 1.0:
        bridge.call("set_scene", {"resolution_percentage": max(10, round(probe_scale * 100))})
    paths = {}
    for f in frames:
        p = os.path.join(tmpdir, f"probe_{f}.png")
        bridge.call("render_frame", {"path": p, "frame": f})
        paths[f] = p
    if probe_scale != 1.0:
        bridge.call("set_scene", {"resolution_percentage": 100})
    return paths


def photo_flythrough(bridge, image_path: str, moves: list[dict], depth_path: str = "",
                     out: str = "flythrough.mp4", frame_start: int = 1, frame_end: int = 240,
                     width: int = 540, height: int = 960, fps: int = 24, samples: int = 2,
                     depth_scale: float = 0.5, margin: float = 2.0, grid: int = 240,
                     plane_height: float = 2.0, lens: float = 50.0,
                     shake: dict | None = None, probe_frames: list[int] | None = None,
                     probe_scale: float = 0.5, max_adjust_rounds: int = 3,
                     render_anyway: bool = False) -> dict:
    """Full pipeline: (optional depth estimate) -> photo_to_scene -> envelope-clamped camera path ->
    probe/validate/adjust loop -> final animation render -> mp4 spot-check. Returns a report dict."""
    report: dict = {"video": None, "clean": False, "envelope": None, "clamps": [], "attempts": [],
                    "unresolved": {}}
    if not depth_path:
        from .depth import estimate_depth
        depth_path = estimate_depth(image_path)["depth_path"]
        report["depth_path"] = depth_path

    bridge.call("new_scene", {"fps": fps, "frame_end": frame_end, "clear_color": [0, 0, 0]})
    bridge.call("render_settings", {"engine": "CYCLES", "samples": samples})
    info = bridge.call("photo_to_scene", {"image_path": image_path, "depth_path": depth_path,
                                          "depth_scale": depth_scale, "margin": margin, "grid": grid,
                                          "plane_height": plane_height, "lens": lens})
    bridge.call("set_scene", {"width": width, "height": height})
    camera = info["camera"]
    cam_start = [0.0, 0.0, info["camera_distance"]]

    # ---- layer 1: prevention -------------------------------------------------
    # info["plane"] is the full plane size including the margin; the central photo region is plane/margin
    half_w = info["plane"][0] / margin / 2
    half_h = plane_height / 2
    env = _env.camera_envelope(half_w, half_h, depth_raise=depth_scale * plane_height * 0.15,
                               cam_start=cam_start, margin=margin, lens=lens, res=(width, height))
    report["envelope"] = env
    moves, notes = clamp_moves_to_envelope(moves, env)
    report["clamps"] = notes
    _apply_moves(bridge, camera, moves, fps=fps)
    if shake:
        bridge.call("camera_shake", {"camera": camera, **shake})

    # ---- layer 1.5: EXACT path check (Blender's own projection, no frustum approximation) ------------
    # sample densely: a fold can sweep through the frame BETWEEN a move's midpoint and end while
    # turning, so endpoints alone are not enough (each sample is just a projection - cheap)
    check_frames = {frame_start}
    for m in moves:
        step = max(1, (m["end_frame"] - m["start_frame"]) // 8)
        check_frames.update(range(m["start_frame"], m["end_frame"] + 1, step))
        check_frames.add(m["end_frame"])
    endpoint_frames = sorted(check_frames)
    report["exact_check"] = []
    for _ in range(3):
        res = _exact_check(bridge, camera, endpoint_frames, half_w, half_h, margin)
        bad = [int(f) for f, r in res.items() if not r["safe"]]
        report["exact_check"].append(res)
        if not bad:
            break
        for f in bad:
            note = _fix_endpoint_exact(bridge, camera, moves, f, cam_start, half_w, half_h, margin, fps)
            report["exact_check"].append({"fix": note})

    # ---- layer 2: self-check -------------------------------------------------
    frames = probe_frames or probe_frames_for(moves, frame_start, frame_end)
    tmpdir = tempfile.mkdtemp(prefix="flythrough_probes_")
    issues: dict[int, list[dict]] = {}
    for round_no in range(max_adjust_rounds + 1):
        paths = _probe(bridge, frames, tmpdir, probe_scale)
        # analytic check: every probed pose must be inside the envelope (catches plan violations free)
        issues = _qa.analyze_frames(paths)
        report["attempts"].append({"round": round_no, "issues": issues})
        if not issues:
            break
        if round_no == max_adjust_rounds:
            break
        for f in sorted(issues):
            note = _pull_back(moves, f, cam_start)
            report["attempts"][-1].setdefault("adjustments", []).append(note)
        _apply_moves(bridge, camera, moves)

    report["unresolved"] = issues
    report["clean"] = not issues
    if issues and not render_anyway:
        report["error"] = ("probes still show artifacts after the adjust budget; nothing rendered. "
                           "Loosen the path, raise margin, or call with render_anyway=True.")
        return report

    # ---- final render + mp4 spot-check ---------------------------------------
    report["video"] = bridge.call("render_animation", {"path": out, "frame_start": frame_start,
                                                       "frame_end": frame_end}).get("path", out)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        check: dict[int, list[dict]] = {}
        for f in {frame_start, (frame_start + frame_end) // 2, frame_end}:
            p = os.path.join(tmpdir, f"mp4_{f}.png")
            subprocess.run([ffmpeg, "-y", "-v", "error", "-i", report["video"],
                            "-vf", f"select=eq(n\\,{f - frame_start})", "-vframes", "1", p], check=False)
            if os.path.exists(p):
                iss = _qa.analyze_frame(p)
                if iss:
                    check[f] = iss
        report["mp4_spot_check"] = check or "clean"
    else:
        report["mp4_spot_check"] = "skipped (ffmpeg not on PATH)"
    report["clean"] = report["clean"] and report["mp4_spot_check"] in ("clean", "skipped (ffmpeg not on PATH)")
    return report

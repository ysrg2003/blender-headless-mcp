"""Safe camera-movement envelope for photo_to_scene parallax scenes (the prevention layer).

A photo_to_scene build maps the photo 1:1 onto the central region of a displaced plane and extends the
edges with a mirror fold. Any camera pose whose frustum, intersected with the photo plane, falls outside
the central photo region will show the fold (seams, doubled content) or the scene edge. Instead of
discovering that in renders, compute the safe limits up front from the scene geometry and the depth
budget, so camera paths are planned inside them.

Pure math (numpy-free) so both the Blender worker and host-side tools can use it.
"""
from __future__ import annotations

import math


def _euler_mat(rot_deg: list[float]) -> list[list[float]]:
    """Blender XYZ euler (degrees) -> 3x3 rotation matrix (world = R @ local)."""
    rx, ry, rz = (math.radians(a) for a in rot_deg)
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    # R = Rz @ Ry @ Rx
    return [
        [cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx],
        [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx],
        [-sy, cy * sx, cy * cx],
    ]


def _frustum_tans(lens: float, sensor: float, res_w: int, res_h: int) -> tuple[float, float]:
    """(tan half-horizontal fov, tan half-vertical fov) for Blender's AUTO sensor fit."""
    base = math.atan((sensor / 2.0) / lens)
    if res_h >= res_w:  # portrait: sensor fits vertical
        tanv = math.tan(base)
        return tanv * res_w / res_h, tanv
    tanh = math.tan(base)
    return tanh, tanh * res_h / res_w


def frustum_corners_on_plane(cam_pos: list[float], rot_deg: list[float], lens: float = 50.0,
                             sensor: float = 36.0, res: tuple[int, int] = (540, 960),
                             plane_z: float = 0.0) -> list[tuple[float, float]]:
    """Intersect the four frustum corner rays with the plane z=plane_z; returns the 4 (x, y) points."""
    tanh, tanv = _frustum_tans(lens, sensor, res[0], res[1])
    r = _euler_mat(rot_deg)
    pts = []
    for sx, sy in ((-1.0, 1.0), (1.0, 1.0), (1.0, -1.0), (-1.0, -1.0)):
        dl = (sx * tanh, sy * tanv, -1.0)  # camera looks down local -Z
        d = tuple(r[i][0] * dl[0] + r[i][1] * dl[1] + r[i][2] * dl[2] for i in range(3))
        if d[2] >= -1e-6:
            pts.append((math.inf, math.inf))  # ray parallel/away: never safe
            continue
        t = (plane_z - cam_pos[2]) / d[2]
        pts.append((cam_pos[0] + t * d[0], cam_pos[1] + t * d[1]))
    return pts


def pose_exposure(cam_pos: list[float], rot_deg: list[float], half_w: float, half_h: float,
                  plane_z: float = 0.0, lens: float = 50.0, res: tuple[int, int] = (540, 960)) -> float:
    """Worst fold penetration into the frame, as a fraction of the footprint span (diagnostic)."""
    pts = frustum_corners_on_plane(cam_pos, rot_deg, lens=lens, res=res, plane_z=plane_z)
    if any(math.isinf(px) or math.isinf(py) for px, py in pts):
        return 1.0
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    worst = 0.0
    for lo, hi, half in ((min(xs), max(xs), half_w), (min(ys), max(ys), half_h)):
        span = max(hi - lo, 1e-9)
        for edge in (-half, half):
            if lo < edge < hi:
                worst = max(worst, min((edge - lo) / span, (hi - edge) / span))
    return worst


def _project(cam_pos: list[float], rot_deg: list[float], pt: tuple[float, float, float],
             lens: float, sensor: float, res: tuple[int, int]) -> tuple[float, float] | None:
    """Exact pinhole projection of a world point to NDC (0-1, y up), mirroring Blender's
    world_to_camera_view (camera looks down local -Z, up is local +Y). None when behind the camera."""
    tanh, tanv = _frustum_tans(lens, sensor, res[0], res[1])
    r = _euler_mat(rot_deg)
    d = (pt[0] - cam_pos[0], pt[1] - cam_pos[1], pt[2] - cam_pos[2])
    lx = r[0][0] * d[0] + r[1][0] * d[1] + r[2][0] * d[2]
    ly = r[0][1] * d[0] + r[1][1] * d[1] + r[2][1] * d[2]
    lz = r[0][2] * d[0] + r[1][2] * d[1] + r[2][2] * d[2]
    if lz >= -1e-9:
        return None
    return (0.5 + (lx / -lz) / (2 * tanh), 0.5 + (ly / -lz) / (2 * tanv))


def pose_is_safe(cam_pos: list[float], rot_deg: list[float], half_w: float, half_h: float,
                 margin: float = 1.2, depth_raise: float = 0.0, seam_window: tuple[float, float] = (0.08, 0.9),
                 lens: float = 50.0, res: tuple[int, int] = (540, 960)) -> bool:
    """True when a pose is safe to render, by construction. Uses the SAME exact pinhole projection as the
    photo_path_check tool (Blender's own world_to_camera_view), so the prevention layer and the exact
    check layer never disagree (the earlier footprint-fraction approximation misjudged folds by ~0.17 NDC
    and both missed bad poses and clamped good ones):

    1. HOLE RULE: any margin-extended plane edge midpoint or CORNER that falls behind the camera or inside
       the frame means the camera sees past the geometry (dark slab / world background).
    2. FOLD RULE: the fold line where the mirror extension begins must stay out of the seam_window
       (default: everything except a sliver at the very frame edge). Calibrated on rendered ground truth:
       a fold 18% in from the edge over detailed content (trees) shows an obvious mirrored blob, so only
       the outer ~8-10% is tolerated.

    depth_raise is accepted for call-site compatibility; the exact projection on the plane at z=0 is what
    the authority layer (photo_path_check) verifies, so it is what this layer uses too."""
    hw, hh = half_w, half_h
    edges = {
        "left": [(-hw, -hh), (-hw, 0), (-hw, hh)],
        "right": [(hw, -hh), (hw, 0), (hw, hh)],
        "bottom": [(-hw, -hh), (0, -hh), (hw, -hh)],
        "top": [(-hw, hh), (0, hh), (hw, hh)],
    }
    for side, pts in edges.items():
        ndc = [_project(cam_pos, rot_deg, (x, y, 0.0), lens, 36.0, res) for x, y in pts]
        if side in ("left", "right"):
            inview = [p[0] for p in ndc if p is not None and 0.0 <= p[0] <= 1.0]
        else:
            inview = [p[1] for p in ndc if p is not None and 0.0 <= p[1] <= 1.0]
        if inview and seam_window[0] < inview[0] < seam_window[1]:
            return False
    # hole rule: margin edge midpoints and the four margin corners
    probes = [(hw * margin, 0.0), (-hw * margin, 0.0), (0.0, hh * margin), (0.0, -hh * margin)]
    for x, y in probes:
        p = _project(cam_pos, rot_deg, (x, y, 0.0), lens, 36.0, res)
        if p is None or (0.0 < p[0] < 1.0 and 0.0 < p[1] < 1.0):
            return False
    for cx in (-hw * margin, hw * margin):
        for cy in (-hh * margin, hh * margin):
            p = _project(cam_pos, rot_deg, (cx, cy, 0.0), lens, 36.0, res)
            if p is None or (0.0 < p[0] < 1.0 and 0.0 < p[1] < 1.0):
                return False
    return True


def _first_limit(fn, lo: float, hi: float, steps: int = 60) -> float:
    """Largest t in the FIRST contiguous safe run starting at lo (safety is not monotone in pan/offset: a
    fold can leave the frame again at extreme angles, and we want the conservative first boundary)."""
    last = lo
    for i in range(1, steps + 1):
        t = lo + (hi - lo) * i / steps
        if fn(t):
            last = t
        else:
            break
    return last


def camera_envelope(half_w: float, half_h: float, depth_raise: float, cam_start: list[float],
                    margin: float = 1.2, lens: float = 50.0, res: tuple[int, int] = (540, 960),
                    seam_window: tuple[float, float] = (0.08, 0.9), z_samples: int = 6) -> dict:
    """Safe camera limits for a photo_to_scene build, sampled along the dolly axis (world Z here).

    Returns per-z-sample max lateral offset (x), vertical offset (y), pan angle (y euler deg) and tilt
    angle (x euler deg) that keep the frustum footprint inside the photo region. z_min is the closest
    safe dolly-in distance on the centre axis."""
    kw = dict(half_w=half_w, half_h=half_h, margin=margin, depth_raise=depth_raise,
              seam_window=seam_window, lens=lens, res=res)
    # scan from the start distance toward the plane: the safe dolly range ends at the first unsafe z
    z0 = cam_start[2]
    z = z0
    while z > depth_raise + 0.05 and pose_is_safe([0.0, cam_start[1], z - 0.02], [0, 0, 0], **kw):
        z -= 0.02
    min_z = z
    samples = []
    for i in range(z_samples):
        z = min_z + (z0 - min_z) * i / max(z_samples - 1, 1)
        base = [0.0, cam_start[1], z]
        max_x = _first_limit(lambda x: pose_is_safe([x, base[1], z], [0, 0, 0], **kw), 0.0, half_w * margin)
        max_y = _first_limit(lambda y: pose_is_safe([0.0, base[1] + y, z], [0, 0, 0], **kw), 0.0, half_h * margin)
        max_pan = _first_limit(lambda a: pose_is_safe(base, [0, a, 0], **kw), 0.0, 45.0)
        max_tilt = _first_limit(lambda a: pose_is_safe(base, [a, 0, 0], **kw), 0.0, 45.0)
        samples.append({"z": round(z, 3), "max_x": round(max_x, 3), "max_y": round(max_y, 3),
                        "max_pan_deg": round(max_pan, 2), "max_tilt_deg": round(max_tilt, 2)})
    return {"photo_half_size": [round(half_w, 4), round(half_h, 4)], "depth_raise": depth_raise,
            "seam_window": list(seam_window), "margin": margin, "lens": lens, "resolution": list(res),
            "camera_start": cam_start,
            "min_dolly_z": round(min_z, 3), "limits": samples,
            "note": "Plan camera poses inside these limits: the frustum then never reaches past the "
                    "margin-extended plane (no holes), and the mirror-fold line stays out of the central "
                    "band of the frame (no seams). Offsets are symmetric (+/-); pan is the y euler "
                    "component, tilt the x component. Limits at a z apply to poses at that z; interpolate "
                    "between samples."}


def _limits_at_z(env: dict, z: float) -> dict:
    """Interpolated limits for an arbitrary z (clamped to the sampled range)."""
    lims = env["limits"]
    if z <= lims[0]["z"]:
        return lims[0]
    if z >= lims[-1]["z"]:
        return lims[-1]
    for a, b in zip(lims, lims[1:]):
        if a["z"] <= z <= b["z"]:
            t = (z - a["z"]) / (b["z"] - a["z"])
            return {k: a[k] + (b[k] - a[k]) * t for k in ("max_x", "max_y", "max_pan_deg", "max_tilt_deg")}
    return lims[-1]


def clamp_pose(cam_pos: list[float], rot_deg: list[float], env: dict) -> tuple[list[float], list[float], bool]:
    """Clamp one pose into the envelope. Returns (pos, rot_deg, clamped?).

    First clamps each axis to the per-axis limits, then verifies the COMBINED pose (lateral offset plus
    rotation together are what expose the fold) and shrinks lateral + rotation toward the segment centre
    until the whole frustum footprint is inside the photo region."""
    z = min(max(cam_pos[2], env["min_dolly_z"]), env["camera_start"][2])
    roll = rot_deg[2] if len(rot_deg) > 2 else 0.0
    half_w, half_h = env["photo_half_size"]
    cy = env["camera_start"][1]

    def safe(px, py, tl, pn):
        return pose_is_safe([px, py, z], [tl, pn, roll], half_w, half_h, env.get("margin", 1.2),
                            env["depth_raise"], tuple(env.get("seam_window", [0.08, 0.9])),
                            env["lens"], tuple(env["resolution"]))

    x, y, tilt, pan = cam_pos[0], cam_pos[1], rot_deg[0], rot_deg[1]
    if not safe(x, y, tilt, pan):
        # safety is not monotone: a fold inside the frame's central band is unsafe, but panning a bit
        # FURTHER pushes it out of frame again. Search both directions, preferring the pose closest to
        # the request: shrink first (less content change), then grow.
        found = None
        for s in (0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2, 1.1, 1.25, 1.4):
            cand = (x * s, cy + (y - cy) * s, tilt * s, pan * s)
            if safe(*cand):
                found = cand
                break
        if found is None:
            found = (0.0, cy, 0.0, 0.0)  # centred pose at this z is always safe by construction
        x, y, tilt, pan = found
    clamped = (abs(x - cam_pos[0]) > 1e-6 or abs(z - cam_pos[2]) > 1e-6 or abs(y - cam_pos[1]) > 1e-6
               or abs(tilt - rot_deg[0]) > 1e-6 or abs(pan - rot_deg[1]) > 1e-6)
    return [x, y, z], [tilt, pan, roll], clamped

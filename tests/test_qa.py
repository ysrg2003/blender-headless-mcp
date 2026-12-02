"""Unit tests for the QA detectors (synthetic frames) and the camera envelope / self-correction math."""
import numpy as np
import pytest
from PIL import Image

from blendermcp import envelope as E
from blendermcp.qa import analyze_frame
from blendermcp.flythrough import clamp_moves_to_envelope, _pull_back

rng = np.random.default_rng(7)
W, H = 270, 480


def save(img, path):
    Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)).save(path)


def textured():
    """Busy noise + gradient: stands in for real photo content."""
    x = np.linspace(0, 1, W)[None, :, None]
    y = np.linspace(0, 1, H)[:, None, None]
    return 0.5 + 0.3 * np.sin(20 * x + 30 * y) + 0.15 * rng.random((H, W, 3))


def test_clean_frame_passes(tmp_path):
    p = tmp_path / "clean.png"
    save(textured(), p)
    assert analyze_frame(str(p)) == []


def test_blank_frame_flagged(tmp_path):
    p = tmp_path / "blank.png"
    save(np.full((H, W, 3), 0.4), p)
    assert analyze_frame(str(p)) == [{"type": "blank"}]


def test_mirror_seam_flagged(tmp_path):
    img = textured()
    img[:, W // 2:] = img[:, :W - W // 2][:, ::-1]  # right half mirrors the left
    p = tmp_path / "seam.png"
    save(img, p)
    issues = analyze_frame(str(p))
    assert any(i["type"] == "mirror_seam" for i in issues)


def test_edge_exposure_flagged(tmp_path):
    img = textured()
    img[:, : int(0.25 * W)] = 0.12  # flat dark slab running in from the left edge
    p = tmp_path / "slab.png"
    save(img, p)
    issues = analyze_frame(str(p))
    assert any(i["type"] == "edge_exposure" and i["side"] == "left" for i in issues)


def test_smear_flagged(tmp_path):
    img = textured()
    rows = 0.3 + 0.4 * rng.random((H, 1, 1))  # each row a constant colour: horizontal streaks
    img[:, : int(0.18 * W)] = np.repeat(rows, int(0.18 * W), axis=1)
    p = tmp_path / "smear.png"
    save(img, p)
    issues = analyze_frame(str(p))
    assert any(i["type"] == "smear" and i["side"] == "left" for i in issues)


# ---- envelope (calibrated on the rendered cottage flythrough probes) ------------------------------

HALF_W, HALF_H = 0.5625, 1.0
KW = dict(half_w=HALF_W, half_h=HALF_H, margin=2.2, depth_raise=0.15, lens=50.0, res=(540, 960))


def test_envelope_admits_clean_poses():
    assert E.pose_is_safe([0, 0.05, 2.778], [0, 0, 0], **KW)            # fitted start
    assert E.pose_is_safe([-0.12, 0.05, 1.05], [0, 3, 0], **KW)         # v3 walk arrival: exact check - folds out


def test_envelope_rejects_artifact_poses():
    assert not E.pose_is_safe([-0.22, 0.03, 2.05], [0, 6, 0], **KW)     # rendered: seam at arrival
    assert not E.pose_is_safe([0.22, -0.02, 1.95], [4, -14, 0], **KW)   # rendered: seam line
    # rendered 2026-12-02 (cottage, depth_raise 0.18): right fold at NDC 0.823 over detailed trees
    # showed an obvious mirrored blob + corner smear - near-edge folds over detailed content are NOT
    # safe, which is why the seam window tightened from (0.2, 0.75) to (0.08, 0.9)
    assert not E.pose_is_safe([0.26, -0.02, 1.95], [4, -17, 0], **KW)   # pan past the fold: mirrored strip
    # same class: left fold at NDC 0.18 (old "approved arrival") - 18% in, rejected under the new window
    assert not E.pose_is_safe([-0.14, 0.03, 2.10], [0, 4, 0], **KW)
    assert not E.pose_is_safe([0.30, -0.02, 1.95], [4, -18, 0],         # rendered: dark slab (margin 1.6)
                              **{**KW, "margin": 1.6})


def test_clamp_pose_fixes_unsafe_and_keeps_safe():
    env = E.camera_envelope(HALF_W, HALF_H, 0.15, [0, 0.05, 2.778], margin=2.2)
    pos, rot, clamped = E.clamp_pose([-0.22, 0.03, 2.05], [0, 6, 0], env)
    assert clamped
    assert E.pose_is_safe(pos, rot, **KW)
    pos, rot, clamped = E.clamp_pose([0, 0.05, 2.778], [0, 0, 0], env)
    assert not clamped
    # a pan that would sweep the fold across the frame clamps back to the safe side
    pos, rot, clamped = E.clamp_pose([0.26, -0.02, 1.95], [4, -17, 0], env)
    assert clamped and E.pose_is_safe(pos, rot, **KW)


def test_clamp_moves_reports_changes():
    env = E.camera_envelope(HALF_W, HALF_H, 0.15, [0, 0.05, 2.778], margin=2.2)
    moves = [{"to_location": [-0.22, 0.03, 2.05], "to_rotation_deg": [0, 6, 0],
              "start_frame": 1, "end_frame": 110}]
    out, notes = clamp_moves_to_envelope(moves, env)
    assert notes and E.pose_is_safe(out[0]["to_location"], out[0]["to_rotation_deg"], **KW)


def test_pull_back_shrinks_toward_segment_start():
    moves = [{"to_location": [-0.22, 0.03, 2.05], "to_rotation_deg": [0, 6, 0],
              "start_frame": 1, "end_frame": 110}]
    note = _pull_back(moves, 100, [0.0, 0.0, 2.778], factor=0.7)
    loc = moves[0]["to_location"]
    assert abs(loc[0]) < 0.22 and loc[2] > 2.05  # less lateral, never closer
    assert "pulled back" in note

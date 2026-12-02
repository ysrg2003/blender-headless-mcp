"""Frame QA for rendered stills: the self-check backstop behind validate_frames and photo_flythrough.

Detects the artifact classes that photo parallax scenes actually produce:
  - mirror_seam:    a vertical mirror-fold seam (sharp vertical line with mirrored content on both sides)
  - edge_exposure:  a flat featureless band running in from the left/right frame edge (scene edge / hole)
  - smear:          horizontally streaked bands at the left/right edge (clamped edge pixels stretched)
  - blank:          a frame with no content at all

Detectors are deliberately simple statistics over the rendered pixels; the loop that consumes them
(probe -> adjust -> re-probe) is what makes the system reliable, not any single threshold.
"""
from __future__ import annotations

import numpy as np
from PIL import Image


def _gray(path: str) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.float32).mean(axis=2) / 255.0


def _mirror_seams(gray: np.ndarray, min_corr: float = 0.85, edge_ratio: float = 4.0) -> list[dict]:
    h, w = gray.shape
    win = max(16, w // 11)
    colscore = np.abs(np.diff(gray, axis=1)).mean(axis=0)
    base = float(np.median(colscore)) + 1e-6
    sub = gray[::4]

    def sym_at(c: int) -> float:
        wl = min(win, c, w - 1 - c)
        if wl < 16:
            return 0.0
        left = sub[:, c - wl:c][:, ::-1]
        right = sub[:, c + 1:c + 1 + wl]
        a = left - left.mean(axis=1, keepdims=True)
        b = right - right.mean(axis=1, keepdims=True)
        num = (a * b).sum(axis=1)
        den = np.sqrt((a * a).sum(axis=1) * (b * b).sum(axis=1)) + 1e-9
        return float(np.mean(num / den))

    # a perfect mirror fold has NO gradient line (content is continuous across it) - the tell is the
    # symmetry itself, so scan all columns; keep only strong local maxima
    best: dict[int, float] = {}
    for c in range(win, w - win, 3):
        r = sym_at(c)
        if r >= min_corr:
            best[c] = r
    hits = []
    for c, r in best.items():
        if all(r >= v for c2, v in best.items() if abs(c2 - c) < win // 2):
            hits.append({"type": "mirror_seam", "x": round((c + 0.5) / w, 3),
                         "side": "left" if c < w / 2 else "right", "symmetry": round(r, 3)})
    return hits


def _edge_exposure(gray: np.ndarray, flat_std: float = 0.02, min_frac: float = 0.08) -> list[dict]:
    h, w = gray.shape
    colstd = gray.std(axis=0)

    def run(vals) -> int:
        n = 0
        for v in vals:
            if v < flat_std:
                n += 1
            else:
                break
        return n

    issues = []
    for side, n in (("left", run(colstd)), ("right", run(colstd[::-1]))):
        if n / w >= min_frac:
            issues.append({"type": "edge_exposure", "side": side, "frac": round(n / w, 3)})
    return issues


def _smear(gray: np.ndarray, strip_frac: float = 0.18, ratio: float = 2.5,
           vdiff_min: float = 0.01) -> list[dict]:
    """Horizontal streaks: horizontal variation collapses while row-to-row banding stays strong."""
    h, w = gray.shape
    sw = int(strip_frac * w)
    issues = []
    for side, sl in (("left", gray[:, :sw]), ("right", gray[:, w - sw:])):
        if sl.shape[1] < 8:
            continue
        hvar = float(np.abs(np.diff(sl, axis=1)).mean())
        vdiff = float(np.abs(np.diff(sl, axis=0)).mean())
        if vdiff > vdiff_min and hvar * ratio < vdiff:
            issues.append({"type": "smear", "side": side, "hvar": round(hvar, 4), "vdiff": round(vdiff, 4)})
    return issues


def analyze_frame(path: str) -> list[dict]:
    """Analyze one rendered still; returns a list of issues (empty = clean)."""
    gray = _gray(path)
    if float(gray.std()) < 0.01:
        return [{"type": "blank"}]
    return _mirror_seams(gray) + _edge_exposure(gray) + _smear(gray)


def analyze_frames(paths: dict[int, str]) -> dict[int, list[dict]]:
    """Analyze a {frame: png_path} mapping; only frames with issues get a non-empty entry."""
    return {f: iss for f, p in paths.items() if (iss := analyze_frame(p))}

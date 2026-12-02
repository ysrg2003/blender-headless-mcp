"""Monocular depth estimation with Depth Anything V2 (ONNX, CPU). Runs in the MCP server process, not in Blender.

The model file is downloaded once from Hugging Face (depth_anything_v2_small, ~94 MB) and cached.
Output is a smoothed 16-bit grayscale PNG: brighter = closer to the camera (inverse relative depth).
"""
from __future__ import annotations

import os
import urllib.request

import numpy as np
from PIL import Image, ImageFilter

MODEL_URL = "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model.onnx"
MODEL_SIZE = 99060839
INPUT = 518  # Depth Anything V2 small input size
_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

_session = None


def _box_blur(a: np.ndarray, radius: int, passes: int = 3) -> np.ndarray:
    """Separable box blur (3 passes approximate a gaussian), no scipy needed."""
    if radius < 1:
        return a
    k = np.ones(2 * radius + 1, dtype=np.float32) / (2 * radius + 1)
    pad = ((0, 0), (radius, radius))
    for _ in range(passes):
        a = np.apply_along_axis(lambda r: np.convolve(r, k, mode="same"), 1, np.pad(a, pad, mode="edge"))
        a = np.apply_along_axis(lambda r: np.convolve(r, k, mode="same"), 0, np.pad(a, pad[::-1], mode="edge"))
    return a


def default_model_path() -> str:
    return os.environ.get(
        "DEPTH_MODEL",
        os.path.join(os.path.expanduser("~"), ".cache", "blender-mcp", "depth-anything-v2-small.onnx"))


def ensure_model(path: str | None = None) -> str:
    """Return the local model path, downloading it (~94 MB) on first use."""
    path = path or default_model_path()
    if not os.path.exists(path) or os.path.getsize(path) != MODEL_SIZE:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".part"
        urllib.request.urlretrieve(MODEL_URL, tmp)  # noqa: S310  fixed HF URL
        if os.path.getsize(tmp) != MODEL_SIZE:
            os.remove(tmp)
            raise RuntimeError("model download incomplete")
        os.replace(tmp, path)
    return path


def _get_session(path: str):
    global _session
    if _session is None:
        import onnxruntime as ort
        _session = ort.InferenceSession(ensure_model(path), providers=["CPUExecutionProvider"])
    return _session


def estimate_depth(image_path: str, out_path: str | None = None, model_path: str | None = None,
                   long_side: int = 768, blur: float = 4.0, gamma: float = 0.5) -> dict:
    """Estimate a depth map for an image. Returns {depth_path, width, height, seconds}.

    out_path defaults to <image>_depth.png. long_side caps the depth map resolution (the mesh samples it
    per-vertex, so 768 is plenty). blur smooths the map to reduce mesh tearing at depth edges.
    """
    import time
    t0 = time.time()
    img = Image.open(image_path).convert("RGB")
    ow, oh = img.size
    inp = img.resize((INPUT, INPUT), Image.BICUBIC)
    x = (np.asarray(inp, dtype=np.float32) / 255.0 - _MEAN) / _STD
    x = x.transpose(2, 0, 1)[None]  # NCHW
    sess = _get_session(model_path)
    pred = sess.run(None, {sess.get_inputs()[0].name: x})[0].squeeze().astype(np.float32)
    # raw output is inverse relative depth (higher = closer), right-skewed: normalize by a high percentile and
    # lift mid-tones with a gamma so mid-ground subjects separate from the far background in the mesh
    hi = float(np.percentile(pred, 99.5))
    pred = np.clip(pred / max(hi, 1e-6), 0, 1) ** gamma
    scale = long_side / max(ow, oh)
    dw, dh = max(1, round(ow * scale)), max(1, round(oh * scale))
    pred = np.asarray(Image.fromarray(pred, mode="F").resize((dw, dh), Image.BICUBIC), dtype=np.float32)
    pred = _box_blur(pred, max(1, round(blur)))
    dep = Image.fromarray((np.clip(pred, 0, 1) * 65535).astype(np.uint16))
    out_path = out_path or os.path.splitext(image_path)[0] + "_depth.png"
    dep.save(out_path)
    return {"depth_path": os.path.abspath(out_path), "width": dw, "height": dh,
            "seconds": round(time.time() - t0, 1)}

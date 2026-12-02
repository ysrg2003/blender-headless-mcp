import json
import os
import subprocess

import numpy as np
import pytest
from PIL import Image


@pytest.fixture(scope="session")
def photo_inputs(tmp_path_factory):
    """A synthetic photo (gradient + blob) and its depth map."""
    d = tmp_path_factory.mktemp("photo")
    rng = np.random.default_rng(7)
    yy, xx = np.mgrid[0:96, 0:64]
    photo = np.stack([xx * 4 % 256, yy * 2 + 40, np.full_like(xx, 120)], -1).astype(np.uint8)
    photo[30:60, 20:44] = [200, 80, 40]  # "house" blob
    photo_path = str(d / "photo.png")
    Image.fromarray(photo).save(photo_path)
    depth = (1 - yy / 96.0) * 0.7 + 0.3 * (xx / 64.0)
    depth[30:60, 20:44] += 0.25  # blob is closer
    depth16 = (np.clip(depth, 0, 1) * 65535).astype(np.uint16)
    depth_path = str(d / "depth.png")
    Image.fromarray(depth16).save(depth_path)
    return photo_path, depth_path


def test_photo_to_scene_builds_mesh_and_camera(scene, photo_inputs, tmp_path):
    photo_path, depth_path = photo_inputs
    r = scene.call("photo_to_scene", {"image_path": photo_path, "depth_path": depth_path, "grid": 32})
    assert r["vertices"] == 33 * (round(32 * 96 / 64) + 1)
    assert r["camera"]
    info = scene.call("get_object", {"name": r["mesh"]})
    assert info["faces"] > 1000
    # vertices displaced toward the camera by depth
    zmax = scene.call("exec_python", {"code": "import bpy; result = max(v.co.z for v in bpy.data.objects['%s'].data.vertices)" % r["mesh"]})["result"]
    assert zmax > 0.05
    png = str(tmp_path / "photo.png")
    scene.call("render_frame", {"path": png, "frame": 1, "engine": "CYCLES", "samples": 4})  # EEVEE and Workbench both need a GL context; CI runners have none - Cycles CPU is the only safe headless engine
    assert os.path.getsize(png) > 1000


def test_estimate_depth(tmp_path, photo_inputs):
    pytest.importorskip("onnxruntime")
    from blendermcp.depth import estimate_depth, default_model_path
    if not os.path.exists(default_model_path()):
        pytest.skip("depth model not downloaded")
    out = estimate_depth(photo_inputs[0], str(tmp_path / "d.png"), long_side=128)
    assert os.path.getsize(out["depth_path"]) > 500
    assert out["width"] > 0 and out["seconds"] < 60

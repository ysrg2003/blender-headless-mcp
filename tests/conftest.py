import os
import shutil

import pytest

from blendermcp.bridge import Bridge, find_blender


@pytest.fixture(scope="session")
def bl():
    try:
        find_blender()
    except Exception:
        pytest.skip("Blender not installed (set BLENDER_BIN)")
    b = Bridge()
    b.start()
    yield b
    b.close()


@pytest.fixture
def scene(bl):
    bl.call("new_scene", {"preset": "9:16", "frame_end": 24})
    bl.call("set_scene", {"width": 270, "height": 480})
    return bl

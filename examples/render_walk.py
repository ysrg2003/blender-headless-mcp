"""Render the cottage walk animation efficiently: build the scene ONCE and save it as a .blend,
then render frame chunks from the saved file with plain Blender CLI (fast startup, resumable,
survives the 2-minute shell cap because finished frames stay on disk).

  BLENDER_BIN=/path/to/blender python3 examples/render_walk.py            # build + save the .blend
  blender -b examples/out/cottage3d_walk.blend -o examples/out/walk_frames/frame_ -F PNG -s 1 -e 10 -a
  ffmpeg -framerate 24 -i examples/out/walk_frames/frame_%04d.png -c:v libx264 -pix_fmt yuv420p out.mp4

Quality trade to fit the time budget (per the render-now request): fewer Cycles samples with OIDN
denoise and capped bounces instead of the 8-sample stills settings - a bit of grain, same geometry,
same camera move, motion blur and shake kept.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from demo_scene_cottage import build  # noqa: E402
from blendermcp.bridge import Bridge  # noqa: E402

HERE = os.path.dirname(__file__)
BLEND = os.path.join(HERE, "out", "cottage3d_walk.blend")


def main() -> None:
    b = Bridge()
    try:
        build(b)
        b.call("render_settings", {"engine": "CYCLES",
                                   "samples": int(os.environ.get("WALK_SAMPLES", "2")),
                                   "denoise": True, "motion_blur": True,
                                   "max_bounces": int(os.environ.get("WALK_BOUNCES", "4"))})
        b.call("save_scene", {"path": BLEND})
        print(BLEND)
    finally:
        b.close()


if __name__ == "__main__":
    main()

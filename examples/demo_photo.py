"""Demo 3: photo-to-2.5D fly-through on the user's cottage photo.

Depth is estimated once (host, Depth Anything V2 small on CPU), then Blender builds a displaced,
photo-textured mesh and a tracked camera dollies in with a gentle pan for ~10s of parallax.

Run:  BLENDER_BIN=/path/to/blender DEPTH_MODEL=/downloads/models/depth-anything-v2-small.onnx \
          python3 examples/demo_photo.py [start_frame end_frame out.mp4]
With no arguments it renders the whole 240-frame clip to examples/out/cottage_flythrough.mp4.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from blendermcp.bridge import Bridge

HERE = os.path.dirname(__file__)
OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
PHOTO = os.environ.get("PHOTO", "/downloads/image-b206a449.jpg")
DEPTH = os.path.join(OUT, "cottage_depth.png")
FPS = 24
END = 240

if not os.path.exists(DEPTH):
    from blendermcp.depth import estimate_depth
    print(estimate_depth(PHOTO, DEPTH))

start, end = int(sys.argv[1]) if len(sys.argv) > 1 else 1, int(sys.argv[2]) if len(sys.argv) > 2 else END
mp4 = sys.argv[3] if len(sys.argv) > 3 else os.path.join(OUT, "cottage_flythrough.mp4")

b = Bridge()
try:
    b.call("new_scene", {"preset": "9:16", "fps": FPS, "frame_end": END, "clear_color": [0, 0, 0]})
    b.call("render_settings", {"engine": "CYCLES", "samples": 2})
    info = b.call("photo_to_scene", {"image_path": PHOTO, "depth_path": DEPTH, "depth_scale": 0.5,
                                     "margin": 2.2, "grid": 240})
    b.call("set_scene", {"width": 540, "height": 960})  # photo_to_scene sets a low res; override to delivery res
    print(info)
    d = info["camera_distance"]
    cam = info["camera"]

    # v2 (user direction): slow approach to the cottage (frames 1-110), then a smooth turn toward the view the
    # cottage faces - the lake, trees and mountains - settling on the wide scene. Keyframed rotation, not a
    # track-to constraint (it rolls 90 degrees when the camera looks straight down -Z at the photo plane).
    b.call("camera_move", {"camera": cam, "from_location": [0, 0.05, d], "to_location": [-0.22, 0.03, 2.05],
                           "to_rotation_deg": [0, 6, 0], "start_frame": 1, "end_frame": 110,
                           "easing": "EASE_IN_OUT"})
    b.call("camera_move", {"camera": cam, "to_location": [0.26, -0.02, 1.95], "to_rotation_deg": [4, -17, 0],
                           "start_frame": 110, "end_frame": END, "easing": "EASE_IN_OUT"})
    b.call("camera_shake", {"camera": cam, "strength": 0.012, "speed": 3})
    print(b.call("render_animation", {"path": mp4, "frame_start": start, "frame_end": end}))
    print("demo photo done")
finally:
    b.close()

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
    b.call("render_settings", {"engine": "CYCLES", "samples": 4})
    info = b.call("photo_to_scene", {"image_path": PHOTO, "depth_path": DEPTH, "depth_scale": 0.30})
    print(info)
    d = info["camera_distance"]
    cam = info["camera"]

    # 10s cinematic: slow dolly-in with a gentle pan/tilt (keyframed rotation; a track-to constraint would
    # roll the camera 90 degrees when it looks straight down -Z at the photo plane)
    b.call("camera_move", {"camera": cam, "from_location": [0, 0.04, d], "to_location": [0.10, -0.03, d * 0.85],
                           "to_rotation_deg": [2.0, -3.0, 0],
                           "start_frame": 1, "end_frame": END, "easing": "EASE_IN_OUT"})
    print(b.call("render_animation", {"path": mp4, "frame_start": start, "frame_end": end}))
    print("demo photo done")
finally:
    b.close()

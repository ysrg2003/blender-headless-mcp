"""Demo 3: photo-to-2.5D WALKING fly-through on the user's cottage photo.

The whole video is one photo_flythrough call: depth -> displaced photo scene -> camera path CLAMPED into
the safe envelope (prevention) -> exact fold/hole path check with automatic pose fixing -> probe-render QA
-> mp4 render + spot-check. The camera path below is what an agent would write from the sentence "the
camera slowly walks to the house, and when it arrives in front of the house it turns around and films the
scene the house faces, with professional camera effects" - a first-person camera_walk approach with head
bob, then a smooth turn to the lake. If any pose is unsafe, the tool fixes it and says so in the report.

Run:  BLENDER_BIN=/path/to/blender DEPTH_MODEL=/downloads/models/depth-anything-v2-small.onnx \
          python3 examples/demo_photo.py [start_frame end_frame out.mp4]
With no arguments it renders the whole 240-frame clip to examples/out/cottage_flythrough_v3.mp4.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from blendermcp.bridge import Bridge
from blendermcp.flythrough import photo_flythrough

HERE = os.path.dirname(__file__)
OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
PHOTO = os.environ.get("PHOTO", "/downloads/image-b206a449.jpg")
DEPTH = os.path.join(OUT, "cottage_depth.png")
FPS = 24
END = 240

start, end = int(sys.argv[1]) if len(sys.argv) > 1 else 1, int(sys.argv[2]) if len(sys.argv) > 2 else END
mp4 = sys.argv[3] if len(sys.argv) > 3 else os.path.join(OUT, "cottage_flythrough_v3.mp4")

MOVES = [
    # walk from the original framing to close in front of the cottage, gentle head bob
    {"to_location": [-0.12, 0.05, 1.05], "to_rotation_deg": [0, 3, 0],
     "from_location": [0, 0.05, 2.778], "start_frame": 1, "end_frame": 120,
     "easing": "EASE_IN_OUT", "walk": {"bob_height": 0.015, "step_rate": 1.6}},
    # turn and settle on the lake the cottage faces (the envelope clamps the pan to the safe maximum: one still cannot turn past the fold without showing mirrored content)
    {"to_location": [0.20, 0.03, 1.10], "to_rotation_deg": [3, -16, 0],
     "start_frame": 120, "end_frame": END, "easing": "EASE_IN_OUT"},
]

b = Bridge()
try:
    rep = photo_flythrough(b, PHOTO, MOVES, depth_path=DEPTH, out=mp4, frame_start=start, frame_end=end,
                           width=540, height=960, fps=FPS, samples=2, depth_scale=0.6, margin=2.2,
                           grid=240, shake={"strength": 0.008, "speed": 3})
    fixes = [r["fix"] for r in rep["exact_check"] if isinstance(r, dict) and r.get("fix")]
    print(json.dumps({"clean": rep["clean"], "video": rep["video"], "clamps": rep["clamps"],
                      "fixes": fixes,
                      "unresolved": rep["unresolved"], "spot": rep["mp4_spot_check"]}, indent=1))
finally:
    b.close()

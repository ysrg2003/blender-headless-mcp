"""Demo 2: Geometry Nodes scatter + kinetic typography + camera orbit, Cycles render.

Run: BLENDER_BIN=/path/to/blender python3 examples/demo_text.py
Outputs: examples/out/text_still.png, examples/out/text.mp4
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from blendermcp.bridge import Bridge

OUT = os.path.join(os.path.dirname(__file__), "out")
os.makedirs(OUT, exist_ok=True)

b = Bridge()
try:
    b.call("new_scene", {"preset": "9:16", "fps": 24, "frame_end": 24, "clear_color": [0.03, 0.02, 0.05]})
    b.call("render_settings", {"engine": "CYCLES", "samples": 8})
    b.call("set_scene", {"width": 270, "height": 480})

    # Geometry Nodes: ico spheres scattered over a displaced blob
    b.call("add_primitive", {"kind": "ico_sphere", "name": "Blob", "size": 3.0, "location": [0, 0, 0.2],
                             "smooth": True})
    print(b.call("gn_preset", {"object": "Blob", "preset": "noise_displace", "strength": 0.25, "noise_scale": 1.5}))
    b.call("create_material", {"name": "BlobMat", "base_color": [0.15, 0.2, 0.5], "metallic": 0.6, "roughness": 0.4})
    b.call("assign_material", {"object": "Blob", "material": "BlobMat"})
    b.call("add_primitive", {"kind": "ico_sphere", "name": "Pebble", "size": 0.2, "location": [10, 10, 10]})
    b.call("create_material", {"name": "PebbleMat", "base_color": [1.0, 0.5, 0.1], "metallic": 0.3,
                               "roughness": 0.4})
    b.call("assign_material", {"object": "Pebble", "material": "PebbleMat"})
    print(b.call("gn_preset", {"object": "Blob", "preset": "scatter", "instance_object": "Pebble", "density": 15.0,
                               "scale_min": 0.4, "scale_max": 1.0, "seed": 7}))

    # kinetic typography
    b.call("create_material", {"name": "TextMat", "base_color": [1.0, 0.85, 0.2], "metallic": 0.8,
                               "roughness": 0.25, "emission_color": [1.0, 0.7, 0.1], "emission_strength": 0.6})
    print(b.call("kinetic_text", {"body": "BLENDER", "style": "pop", "start_frame": 1, "frames_per_letter": 2,
                                  "location": [0, 0, 2.2], "size": 0.55, "extrude": 0.08, "material": "TextMat",
                                  "name": "Title"}))

    b.call("three_point_lighting", {"target": [0, 0, 1.0], "strength": 1.2})
    b.call("add_camera", {"name": "Cam", "location": [0, -7, 1.4], "look_at": [0, 0, 1.2], "lens": 40})
    b.call("camera_orbit", {"camera": "Cam", "center": [0, 0, 1.2], "radius": 7, "height": 1.4, "start_frame": 1,
                            "end_frame": 24, "start_angle_deg": 265, "end_angle_deg": 295, "easing": "EASE_IN_OUT"})

    still = os.path.join(OUT, "text_still.png")
    b.call("render_frame", {"path": still, "frame": 20})
    mp4 = os.path.join(OUT, "text.mp4")
    print(b.call("render_animation", {"path": mp4, "frame_end": 24}))
    print("demo text done")
finally:
    b.close()

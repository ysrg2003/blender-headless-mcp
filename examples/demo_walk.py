"""Demo 1: rigged character with IK + walk cycle, keyframed camera dolly, Cycles render.

Run: BLENDER_BIN=/path/to/blender python3 examples/demo_walk.py
Outputs: examples/out/walk_still.png, examples/out/walk.mp4
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from blendermcp.bridge import Bridge

OUT = os.path.join(os.path.dirname(__file__), "out")
os.makedirs(OUT, exist_ok=True)

b = Bridge()
try:
    print(b.call("blender_version"))
    b.call("new_scene", {"preset": "9:16", "fps": 24, "frame_end": 12, "clear_color": [0.02, 0.02, 0.04]})
    b.call("render_settings", {"engine": "CYCLES", "samples": 8})
    b.call("set_scene", {"width": 270, "height": 480})

    # ground
    b.call("add_primitive", {"kind": "plane", "name": "Ground", "size": 30})
    b.call("create_material", {"name": "Floor", "base_color": [0.08, 0.09, 0.12], "roughness": 0.9})
    b.call("assign_material", {"object": "Ground", "material": "Floor"})

    # rig
    b.call("humanoid_rig", {"name": "Hero", "height": 1.8})

    # rigid robot body parts attached to bones
    parts = [
        ("torso", "cylinder", "chest", [0, 0, 1.32], [0.28, 0.2, 0.32]),
        ("hips", "sphere", "hips", [0, 0, 1.0], [0.26, 0.18, 0.18]),
        ("head", "sphere", "head", [0, 0, 1.76], [0.15, 0.14, 0.15]),
        ("armL", "cylinder", "upper_arm.L", [0.42, 0, 1.44], [0.08, 0.08, 0.26]),
        ("armR", "cylinder", "upper_arm.R", [-0.42, 0, 1.44], [0.08, 0.08, 0.26]),
        ("legL", "cylinder", "thigh.L", [0.1, 0, 0.72], [0.11, 0.11, 0.26]),
        ("legR", "cylinder", "thigh.R", [-0.1, 0, 0.72], [0.11, 0.11, 0.26]),
        ("shinL", "cylinder", "shin.L", [0.1, 0, 0.28], [0.08, 0.08, 0.24]),
        ("shinR", "cylinder", "shin.R", [-0.1, 0, 0.28], [0.08, 0.08, 0.24]),
    ]
    for name, kind, bone, loc, scale in parts:
        b.call("add_primitive", {"kind": kind, "name": name, "location": loc, "scale": scale})
        b.call("attach_to_bone", {"object": name, "armature": "Hero", "bone": bone})
    b.call("create_material", {"name": "BodyMat", "base_color": [0.7, 0.75, 0.85], "metallic": 0.9, "roughness": 0.35})
    b.call("create_material", {"name": "Accent", "base_color": [1.0, 0.35, 0.1], "metallic": 0.2, "roughness": 0.5})
    for name, *_ in parts:
        b.call("assign_material", {"object": name, "material": "Accent" if name == "head" else "BodyMat"})

    # IK on arms + walk cycle on legs
    b.call("add_ik", {"armature": "Hero", "bone": "hand.L", "chain_length": 2})
    b.call("add_ik", {"armature": "Hero", "bone": "hand.R", "chain_length": 2})
    print(b.call("walk_cycle", {"armature": "Hero", "frames": 12, "start_frame": 1}))

    # lighting + camera: track-to constraint on the hips, keyframed dolly-in
    b.call("three_point_lighting", {"target": [0, 0, 1.0], "strength": 1.5})
    b.call("add_camera", {"name": "Cam", "location": [0, -7, 1.4], "look_at": [0, 0, 1.0]})
    b.call("camera_look_at", {"camera": "Cam", "target": "hips"})
    b.call("camera_move", {"camera": "Cam", "to_location": [0, -4.5, 1.2], "start_frame": 1, "end_frame": 12,
                           "easing": "EASE_IN_OUT"})

    if os.environ.get("DEMO_DEBUG"):
        r = b.call("exec_python", {"code": """
import bpy
bpy.context.scene.frame_set(6)
result = sorted((o.name, [round(v,2) for v in o.matrix_world.translation],
                 [round(v,2) for v in o.dimensions]) for o in bpy.data.objects if o.type in {'MESH','CAMERA','EMPTY'})
for row in result: print(row)
"""})
        print(r["stdout"])

    still = os.path.join(OUT, "walk_still.png")
    b.call("render_frame", {"path": still, "frame": 6})
    mp4 = os.path.join(OUT, "walk.mp4")
    print(b.call("render_animation", {"path": mp4, "frame_end": 12}))
    print("demo walk done")
finally:
    b.close()

"""Demo 4: the cottage-by-the-lake photo rebuilt as a REAL 3D scene (game-level style), then a
first-person camera_walk through it: far framing on the path -> walk to the cottage front -> turn ->
settle on the lake. No photo displacement: terrain, stone cottage, sapling trees, water with sky
reflections, mountain backdrop, overcast HDRI - all composed from public MCP tools
(build_terrain/build_path/build_cottage/scatter_trees/build_water/build_mountains/set_hdri_world).

Assets (CC0, Poly Haven, downloaded once into examples/assets/):
  sky_overcast_1k.hdr, old_stone_wall_diff_1k.jpg, forest_floor_diff_1k.jpg

Run:
  BLENDER_BIN=/path/to/blender python3 examples/demo_scene_cottage.py stills        # 4 approval stills
  BLENDER_BIN=/path/to/blender python3 examples/demo_scene_cottage.py stills 1      # one still frame
  BLENDER_BIN=/path/to/blender python3 examples/demo_scene_cottage.py 1 240 out.mp4 # animation chunk
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from blendermcp.bridge import Bridge

HERE = os.path.dirname(__file__)
OUT = os.path.join(HERE, "out")
ASSETS = os.path.join(HERE, "assets")
os.makedirs(OUT, exist_ok=True)
FPS = 24
END = 240
W, H = 540, 960

CAM_START = [0.8, -18.0, 1.7]      # far framing on the path, eye height
CAM_END = [0.4, -8.5, 1.7]         # in front of the cottage, far enough to take it in
ROT_START = [90, 0, 11]            # horizontal, angled toward the cottage
ROT_END = [90, 0, 13]              # arrival: cottage fills the left of frame
ROT_SETTLE = [90, 0, -16]          # turned to the open shore on the right


def build(b: Bridge) -> str:
    b.call("new_scene", {"fps": FPS, "frame_end": END, "clear_color": [0.5, 0.6, 0.7]})
    b.call("render_settings", {"engine": "CYCLES", "samples": 8, "denoise": True})
    b.call("set_scene", {"width": W, "height": H})
    b.call("set_hdri_world", {"image_path": os.path.join(ASSETS, "sky_overcast_1k.hdr"), "strength": 0.9})
    b.call("build_terrain", {"shore_y": 8.0, "y_max": 80.0, "far_shore_y": 28.0,
                             "far_land_height": 1.6,
                             "image_path": os.path.join(ASSETS, "forest_floor_diff_1k.jpg"),
                             "tex_scale": 48.0, "subdiv": 96, "mute": 0.35})
    b.call("build_water", {"location": [0, 38, 0.12], "size": 90.0, "color": [0.02, 0.05, 0.07], "roughness": 0.26, "wave": 0.3})
    b.call("build_path", {"points": [[0.5, -18], [0.2, -10], [0.4, -4], [0.0, -2.2]], "width": 0.9,
                          "color": [0.15, 0.10, 0.06],
                          "image_path": os.path.join(ASSETS, "forest_floor_diff_1k.jpg"),
                          "tex_scale": 30.0, "bump": 0.4, "mute": 0.45, "tint": [0.42, 0.32, 0.22]})
    b.call("build_cottage", {"location": [-2.2, 2.0, 0.45],
                             "stone_image": os.path.join(ASSETS, "old_stone_wall_diff_1k.jpg"),
                             "roof_image": os.path.join(ASSETS, "clay_roof_tiles_02_diff_1k.jpg")})
    bark = os.path.join(ASSETS, "bark_brown_02_diff_1k.jpg")
    leaf = os.path.join(ASSETS, "leaf_sprite.png")
    t1 = b.call("scatter_trees", {"name": "CottageTrees", "region": [-9, -1, -3.8, 7], "count": 6,
                                  "seed": 11, "engine": "mtree", "bark_image": bark, "leaf_image": leaf,
                                  "max_blobs": 120, "height": [3.0, 5.0],
                                  "avoid": [[-2.2, 2.0, 3.2], [0.3, -6.0, 2.0]]})
    print("CottageTrees engine:", t1.get("engine"), t1.get("note", ""))
    t2 = b.call("scatter_trees", {"name": "FarShore", "region": [-28, 34, 28, 42], "count": 10,
                                  "seed": 22, "engine": "mtree", "bark_image": bark, "leaf_image": leaf,
                                  "height": [4.0, 7.0], "levels": 2, "max_blobs": 150, "canopy_detail": "solid"})
    print("FarShore engine:", t2.get("engine"), t2.get("note", ""))
    t3 = b.call("scatter_trees", {"name": "Slope", "region": [-32, 40, 32, 50], "count": 8,
                                  "seed": 33, "engine": "skin", "bark_image": bark, "leaf_image": "",
                                  "height": [3.0, 6.0], "levels": 2})
    print("Slope engine:", t3.get("engine"))
    b.call("scatter_reeds", {"name": "Reeds", "count": 60, "seed": 9})
    b.call("build_mountains", {"y": 70.0, "span": 140.0, "count": 6, "seed": 5, "rows": 2,
                             "front_clear_y": 46.0,
                               "height": [10.0, 20.0], "color": [0.45, 0.52, 0.60]})
    cam = b.call("add_camera", {"name": "Cam", "lens": 35.0})
    name = cam.get("camera", cam.get("name", "Cam"))
    b.call("set_active_camera", {"name": name})
    b.call("set_transform", {"name": name, "location": CAM_START, "rotation_deg": ROT_START})
    b.call("camera_walk", {"camera": name, "from_location": CAM_START, "to_location": CAM_END,
                           "to_rotation_deg": ROT_END, "start_frame": 1, "end_frame": 120,
                           "bob_height": 0.015, "step_rate": 1.6, "fps": FPS, "easing": "EASE_IN_OUT"})
    b.call("camera_move", {"camera": name, "to_location": [0.3, -8.0, 1.7],
                           "to_rotation_deg": ROT_SETTLE, "start_frame": 120, "end_frame": END,
                           "easing": "EASE_IN_OUT"})
    b.call("camera_shake", {"camera": name, "strength": 0.004, "speed": 2})
    # photographic finish: subtle DOF focused mid-path, muted AgX grade
    b.call("exec_python", {"code": """
import bpy
cam = bpy.data.objects['%s'].data
cam.dof.use_dof = True
cam.dof.focus_distance = 11.0
cam.dof.aperture_fstop = 5.6
sc = bpy.context.scene
try:
    sc.view_settings.look = 'AgX - Medium Low Contrast'
except Exception:
    try: sc.view_settings.look = 'AgX - Low Contrast'
    except Exception: pass
sc.render.use_motion_blur = True
result = 'dof+grade ok'
""" % name})
    return name


def main() -> None:
    args = sys.argv[1:]
    b = Bridge()
    try:
        build(b)
        if args and args[0] == "stills":
            frames = [int(args[1])] if len(args) > 1 else [1, 70, 120, 240]
            for f in frames:
                p = os.path.join(OUT, f"cottage3d_f{f}.png")
                b.call("render_frame", {"path": p, "frame": f})
                print(p)
        else:
            start, end = (int(args[0]), int(args[1])) if len(args) >= 2 else (1, END)
            mp4 = args[2] if len(args) > 2 else os.path.join(OUT, "cottage3d_walk.mp4")
            b.call("render_animation", {"path": mp4, "frame_start": start, "frame_end": end})
            print(mp4)
    finally:
        b.close()


if __name__ == "__main__":
    main()

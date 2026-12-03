"""Demo 5: the user's reference photo matched as a 3D scene - SUMMER palette and his exact composition:
stone cottage with red clay roof on the LEFT, dark reflective lake BESIDE it on the RIGHT (not behind),
dense dark-green deciduous forest in the middle ground, layered GREEN forested ridges far back,
blue sky with cumulus, lush grass meadow with white wildflowers, gravel path, reeds at the shoreline.

Everything is composed from public MCP tools and their parameters:
  build_terrain(orientation="x")  - the lake lies beside the subject in +X
  leafy_grass CC0 ground          - summer meadow, no autumn leaves
  scatter_trees(canopy_detail="solid") - dense forest bands
  build_mountains(color=green)    - forested ridges, not bare blue cones
  scatter_flowers / scatter_reeds - meadow + shoreline detail
  sky_partly_cloudy_1k.hdr        - blue sky with puffy cumulus

Run:
  BLENDER_BIN=/path/to/blender python3 examples/demo_scene_cottage_ref.py     # the comparison still
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from blendermcp.bridge import Bridge

HERE = os.path.dirname(__file__)
OUT = os.path.join(HERE, "out")
ASSETS = os.path.join(HERE, "assets")
os.makedirs(OUT, exist_ok=True)
W, H = 540, 960  # portrait 9:16, same as the reference photo


def build(b: Bridge) -> str:
    b.call("new_scene", {"fps": 24, "frame_end": 1, "clear_color": [0.5, 0.65, 0.85]})
    b.call("render_settings", {"engine": "CYCLES", "samples": 8, "denoise": True})
    b.call("set_scene", {"width": W, "height": H})
    b.call("set_hdri_world", {"image_path": os.path.join(ASSETS, "sky_partly_cloudy_1k.hdr"),
                              "strength": 1.1})
    # meadow with the lake at +X (beside the cottage), far bank rising at x=30 for the far treeline
    b.call("build_terrain", {"shore_y": -0.5, "orientation": "x", "size_x": 80.0,
                             "y_min": -30.0, "y_max": 60.0, "land_height": 0.4, "bed_depth": -0.6,
                             "far_shore_y": 22.0, "far_land_height": 0.6,
                             "image_path": os.path.join(ASSETS, "leafy_grass_diff_1k.jpg"),
                             "tex_scale": 10.0, "subdiv": 96, "mute": 0.40, "tint": [0.38, 0.58, 0.27], "end_y": 28.0})
    b.call("build_water", {"location": [10, 0, 0.12], "size": 60.0,
                           "color": [0.01, 0.03, 0.025], "roughness": 0.15, "wave": 0.08})
    b.call("build_path", {"points": [[-0.7, -16], [-1.3, -11], [-2.1, -7], [-3.0, -4.2], [-3.6, -2.8]],
                          "width": 0.55, "color": [0.36, 0.35, 0.32], "bump": 0.6, "tex_scale": 1.2, "mute": 0.45,
                          "image_path": os.path.join(ASSETS, "rocky_terrain_02_diff_1k.jpg")})
    b.call("build_cottage", {"location": [-4.5, -2.0, 0.42], "rotation_deg": 55.0,
                             "stone_image": os.path.join(ASSETS, "old_stone_wall_diff_1k.jpg"),
                             "roof_image": os.path.join(ASSETS, "clay_roof_tiles_02_diff_1k.jpg")})
    bark = os.path.join(ASSETS, "bark_brown_02_diff_1k.jpg")
    leaf = os.path.join(ASSETS, "leaf_sprite.png")
    # dense deciduous forest band behind the cottage (middle ground)
    t1 = b.call("scatter_trees", {"name": "Forest", "region": [-14, 2, -1.5, 18], "count": 20,
                                  "seed": 41, "engine": "mtree", "bark_image": bark,
                                  "leaf_image": leaf, "max_blobs": 170, "height": [5.0, 9.0],
                                  "avoid": [[-4.5, -2.0, 3.5]]})
    print("Forest engine:", t1.get("engine"), t1.get("note", ""))
    # far treeline across the lake (right background), standing on the far bank
    t2 = b.call("scatter_trees", {"name": "FarForest", "region": [22, -6, 34, 26], "count": 40,
                                  "seed": 42, "engine": "mtree", "bark_image": bark,
                                  "canopy_detail": "solid", "max_blobs": 90, "height": [8.0, 11.0]})
    print("FarForest engine:", t2.get("engine"), t2.get("note", ""))
    # trees framing the left edge, near enough for alpha leaf-cards
    t3 = b.call("scatter_trees", {"name": "EdgeTrees", "region": [-16, -6, -8, 4], "count": 4,
                                  "seed": 43, "engine": "mtree", "bark_image": bark,
                                  "leaf_image": leaf, "max_blobs": 120, "height": [6.0, 9.0],
                                  "avoid": [[-4.5, -2.0, 4.0]]})
    print("EdgeTrees engine:", t3.get("engine"), t3.get("note", ""))
    t4 = b.call("scatter_trees", {"name": "LakeEndForest", "region": [-15, 30, 20, 42], "count": 20,
                                  "seed": 45, "engine": "mtree", "bark_image": bark,
                                  "canopy_detail": "solid", "max_blobs": 80, "height": [6.0, 10.0]})
    print("LakeEndForest engine:", t4.get("engine"), t4.get("note", ""))
    b.call("scatter_reeds", {"name": "Reeds", "shore": "near", "count": 25, "seed": 9,
                             "color": [0.20, 0.32, 0.10], "height": [0.5, 1.0]})
    b.call("scatter_flowers", {"name": "FlowersL", "region": [-8, -14, -1.6, 0], "count": 90, "seed": 12})
    # layered green forested ridges
    b.call("build_mountains", {"y": 95.0, "span": 240.0, "count": 12, "seed": 8, "rows": 3,
                               "front_clear_y": 55.0,
                               "height": [18.0, 26.0], "color": [0.09, 0.15, 0.13],
                               "haze": [0.30, 0.40, 0.38], "shape": "hill"})
    cam = b.call("add_camera", {"name": "Cam", "lens": 28.0})
    name = cam.get("camera", cam.get("name", "Cam"))
    b.call("set_active_camera", {"name": name})
    b.call("set_transform", {"name": name, "location": [-0.2, -19.0, 1.65],
                             "rotation_deg": [86, 0, -4]})
    b.call("add_light", {"name": "Sun", "type": "SUN", "energy": 0.9,
                         "color": [1.0, 0.96, 0.88], "rotation_deg": [42, 6, 35]})
    b.call("set_atmosphere", {"mode": "volume", "color": [0.35, 0.45, 0.55], "density": 0.002})
    b.call("exec_python", {"code": """
import bpy
cam = bpy.data.objects['%s'].data
cam.dof.use_dof = True
cam.dof.focus_distance = 14.0
cam.dof.aperture_fstop = 5.6
sc = bpy.context.scene
try:
    sc.view_settings.look = 'AgX - Medium High Contrast'
except Exception:
    pass
result = 'grade ok'
""" % name})
    return name


def main() -> None:
    b = Bridge()
    try:
        build(b)
        if len(sys.argv) > 1 and sys.argv[1] == "save":
            p = os.path.join(OUT, "cottage_ref.blend")
            b.call("save_scene", {"path": p})
        else:
            p = os.path.join(OUT, "cottage_ref.png")
            b.call("render_frame", {"path": p, "frame": 1})
        print(p)
    finally:
        b.close()


if __name__ == "__main__":
    main()

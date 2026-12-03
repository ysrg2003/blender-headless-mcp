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
    b.call("set_hdri_world", {"image_path": os.path.join(ASSETS, "kloofendal_48d_partly_cloudy_puresky_1k.hdr"),
                              "strength": 1.1, "saturation": 0.65, "value": 1.02})
    # meadow with the lake at +X (beside the cottage), far bank rising at x=30 for the far treeline
    b.call("build_terrain", {"shore_y": -0.5, "orientation": "x", "size_x": 80.0,
                             "y_min": -30.0, "y_max": 60.0, "land_height": 0.4, "bed_depth": -0.6,
                             "far_shore_y": 22.0, "far_land_height": 0.6,
                             "image_path": os.path.join(ASSETS, "leafy_grass_diff_1k.jpg"),
                             "tex_scale": 10.0, "subdiv": 96, "mute": 0.40, "tint": [0.38, 0.58, 0.27], "end_y": 28.0})
    b.call("build_water", {"location": [10, 0, 0.12], "size": 60.0,
                           "color": [0.02, 0.05, 0.045], "roughness": 0.05, "wave": 0.05})
    b.call("build_path", {"points": [[-0.7, -16], [-1.3, -11], [-2.1, -7], [-3.0, -4.2], [-3.6, -2.8]],
                          "width": 0.8, "color": [0.55, 0.52, 0.47], "bump": 0.6, "tex_scale": 1.2, "mute": 0.5, "value": 2.7, "tint": [1.05, 0.97, 0.85],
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
    t2 = b.call("scatter_trees", {"name": "FarForest", "region": [24.5, -6, 34, 26], "count": 40,
                                  "seed": 42, "engine": "mtree", "bark_image": bark, "leaf_image": leaf,
                                  "canopy_detail": "solid", "max_blobs": 150, "height": [8.0, 11.0]})
    print("FarForest engine:", t2.get("engine"), t2.get("note", ""))
    # trees framing the left edge, near enough for alpha leaf-cards
    t3 = b.call("scatter_trees", {"name": "EdgeTrees", "region": [-16, -6, -8, 4], "count": 4,
                                  "seed": 43, "engine": "mtree", "bark_image": bark,
                                  "leaf_image": leaf, "max_blobs": 120, "height": [6.0, 9.0],
                                  "avoid": [[-4.5, -2.0, 4.0]]})
    print("EdgeTrees engine:", t3.get("engine"), t3.get("note", ""))
    t4 = b.call("scatter_trees", {"name": "LakeEndForest", "region": [-15, 30, 20, 42], "count": 20,
                                  "seed": 45, "engine": "mtree", "bark_image": bark, "leaf_image": leaf,
                                  "canopy_detail": "solid", "max_blobs": 140, "height": [6.0, 10.0]})
    print("LakeEndForest engine:", t4.get("engine"), t4.get("note", ""))
    b.call("scatter_reeds", {"name": "Reeds", "shore": "near", "count": 25, "seed": 9,
                             "color": [0.20, 0.32, 0.10], "height": [0.5, 1.0]})
    # keep grass off the path: avoid circles interpolated along the polyline every 0.7m -
    # waypoint-only circles leave gaps where blades grow straight across the gravel
    path_pts = [[-0.7, -16], [-1.3, -11], [-2.1, -7], [-3.0, -4.2], [-3.6, -2.8]]
    path_avoid = []
    for i in range(len(path_pts) - 1):
        (x0, y0), (x1, y1) = path_pts[i], path_pts[i + 1]
        seg = max(1, int(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 / 0.7))
        for s in range(seg):
            t = s / seg
            path_avoid.append([x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, 0.75])
    g = b.call("scatter_grass", {"name": "MeadowNear", "region": [-9, -18, -0.55, 2], "count": 13000,
                                 "seed": 21, "height": [0.05, 0.17], "width": 0.009, "blades": 8, "waterline": 0.15,
                                 "avoid": path_avoid + [[-4.5, -2.0, 2.2]]})
    print("MeadowNear:", g.get("tufts"), "tufts")
    g3 = b.call("scatter_grass", {"name": "ShoreGrass", "region": [-0.5, -18, 2.2, 0], "count": 5200,
                                  "seed": 23, "height": [0.06, 0.18], "waterline": 0.20})
    print("ShoreGrass:", g3.get("tufts"), "tufts")
    b.call("scatter_trees", {"name": "FarBankShrubs", "region": [22.5, -9, 33, 27], "count": 26,
                             "seed": 26, "engine": "mtree", "bark_image": bark, "leaf_image": leaf,
                             "canopy_detail": "solid", "max_blobs": 40, "height": [1.8, 3.2]})
    b.call("scatter_trees", {"name": "FarBankHedge", "region": [-8, 27.2, 20, 29.3], "count": 40,
                             "seed": 27, "engine": "mtree", "bark_image": bark,
                             "canopy_detail": "solid", "max_blobs": 26, "height": [1.0, 1.9],
                             "leaf_color": [0.020, 0.048, 0.016]})  # low dark hedge: covers the pale
    # sunlit bank strip between water and treeline - the ref reads as dark undergrowth to the waterline  # shrub row: grass blades are px-sized at 40m
    g4 = b.call("scatter_grass", {"name": "FarBankGrass", "region": [22, -10, 34, 28], "count": 6000,
                                  "seed": 24, "height": [0.18, 0.45], "width": 0.02, "waterline": 0.15})  # bare far bank read as a pale strip
    g2 = b.call("scatter_grass", {"name": "MeadowFar", "region": [-13, 2, -0.7, 27], "count": 8000,
                                  "seed": 22, "height": [0.08, 0.22], "waterline": 0.15,
                                  "avoid": [[-4.5, -2.0, 3.2]]})
    print("MeadowFar:", g2.get("tufts"), "tufts")
    b.call("scatter_flowers", {"name": "FlowersL", "region": [-8, -14, -1.6, 0], "count": 140, "seed": 12, "height": [0.16, 0.34]})
    b.call("scatter_flowers", {"name": "FlowersR", "region": [-0.2, -13, 1.5, -1], "count": 90, "seed": 13, "height": [0.14, 0.30]})
    b.call("scatter_reeds", {"name": "Reeds", "shore": "near", "count": 30, "seed": 15})  # ref: tall reeds on the near shore
    # layered green forested ridges
    b.call("build_mountains", {"y": 95.0, "span": 240.0, "count": 12, "seed": 8, "rows": 3,
                               "front_clear_y": 55.0,
                               "height": [18.0, 26.0], "color": [0.07, 0.13, 0.16],
                               "haze": [0.38, 0.48, 0.55], "shape": "hill"})  # bluer aerial haze, closer to the reference ridges)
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
cam.dof.aperture_fstop = 2.0  # 28mm has deep DOF: needs f/2 for the soft foreground wash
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

import os
import json
import subprocess

import pytest


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,nb_frames,codec_name", "-of", "json", path],
                         capture_output=True, text=True).stdout
    s = json.loads(out)["streams"][0]
    return s["width"], s["height"], s.get("nb_frames", "?"), s["codec_name"]


def mean_brightness(path, t=0.0):
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(t), "-i", path, "-frames:v", "1", "-f", "rawvideo",
                          "-pix_fmt", "gray", "-vf", "scale=32:32", "-"], capture_output=True).stdout
    return sum(raw) / max(len(raw), 1)


def test_scene_objects_modeling(scene):
    b = scene
    assert b.call("add_primitive", {"kind": "cube", "name": "Box", "size": 2})["faces"] == 6
    b.call("mesh_op", {"object": "Box", "op": "extrude_faces", "indices": [0], "amount": 0.5})
    assert b.call("get_object", {"name": "Box"})["faces"] > 6
    b.call("add_modifier", {"object": "Box", "type": "bevel", "properties": {"width": 0.05}})
    b.call("add_modifier", {"object": "Box", "type": "subsurf", "properties": {"levels": 1}})
    b.call("apply_modifier", {"object": "Box", "modifier": "Bevel"})
    b.call("create_material", {"name": "Red", "base_color": [0.9, 0.1, 0.1], "metallic": 0.2})
    b.call("assign_material", {"object": "Box", "material": "Red"})
    assert "Red" in b.call("get_object", {"name": "Box"})["materials"]
    m = b.call("create_mesh", {"name": "Tri", "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "faces": [[0, 1, 2]]})
    assert m["faces"] == 1
    assert "GeometryNodeDistributePointsOnFaces" in b.call("gn_node_types", {"filter": "Distribute"})


def test_geometry_nodes_scatter(scene):
    b = scene
    b.call("add_primitive", {"kind": "plane", "name": "Ground", "size": 10})
    b.call("add_primitive", {"kind": "ico_sphere", "name": "Rock", "size": 0.3, "location": [20, 20, 0]})
    r = b.call("gn_preset", {"object": "Ground", "preset": "scatter", "instance_object": "Rock", "density": 5})
    desc = b.call("gn_describe", {"tree": r["tree"]})
    assert len(desc["nodes"]) >= 6 and desc["links"]
    # evaluated geometry must contain instances: check via exec_python on the depsgraph
    res = b.call("exec_python", {"code": (
        "dg=bpy.context.evaluated_depsgraph_get(); o=bpy.data.objects['Ground'].evaluated_get(dg)\n"
        "result=len(o.data.vertices) + sum(1 for i in dg.object_instances if i.is_instance)")})
    assert res["result"] > 4
    b.call("add_primitive", {"kind": "monkey", "name": "Blob"})
    b.call("gn_preset", {"object": "Blob", "preset": "noise_displace", "strength": 0.4})
    assert b.call("gn_describe", {"tree": "GN_noise_Blob"})["links"]


def test_armature_ik_pose_bind(scene):
    b = scene
    rig = b.call("humanoid_rig", {"name": "Hero"})
    assert len(rig["bones"]) == 20
    b.call("pose_bone", {"armature": "Hero", "bone": "upper_arm.L", "rotation_deg": [0, 0, 45], "frame": 1})
    b.call("pose_bone", {"armature": "Hero", "bone": "upper_arm.L", "rotation_deg": [0, 0, -45], "frame": 12})
    keys = b.call("list_keyframes", {"object": "Hero"})
    assert any("upper_arm.L" in k["path"] for k in keys)
    ik = b.call("add_ik", {"armature": "Hero", "bone": "hand.R", "chain_length": 2})
    b.call("set_transform", {"name": ik["target"], "location": [-0.5, -0.4, 1.2], "frame": 1})
    b.call("set_transform", {"name": ik["target"], "location": [-0.5, -0.4, 1.8], "frame": 12})
    b.call("add_primitive", {"kind": "cylinder", "name": "Body", "size": 1.0, "location": [0, 0, 1.0], "scale": [0.3, 0.2, 1.6]})
    r = b.call("bind_mesh", {"mesh": "Body", "armature": "Hero"})
    assert r["vertex_groups"], "automatic weights should create vertex groups"
    w = b.call("walk_cycle", {"armature": "Hero", "frames": 12, "start_frame": 1})
    assert w["frames"] == 12


def test_cameras_keyframes(scene):
    b = scene
    b.call("add_primitive", {"kind": "cube", "name": "Product", "location": [0, 0, 1]})
    b.call("add_camera", {"name": "Cam", "location": [0, -8, 2], "look_at": [0, 0, 1]})
    b.call("camera_zoom", {"camera": "Cam", "to_lens": 85, "start_frame": 1, "end_frame": 12})
    b.call("camera_move", {"camera": "Cam", "to_location": [0, -4, 1.5], "start_frame": 1, "end_frame": 12})
    keys = b.call("list_keyframes", {"object": "Cam"})
    assert any(k["path"] == "location" for k in keys)
    b.call("add_camera", {"name": "Cam2", "location": [6, 0, 2], "set_active": False})
    b.call("camera_orbit", {"camera": "Cam2", "center": [0, 0, 1], "radius": 6, "height": 1, "start_frame": 12,
                            "end_frame": 24})
    b.call("camera_cut", {"camera": "Cam", "frame": 1})
    b.call("camera_cut", {"camera": "Cam2", "frame": 12})
    info = b.call("scene_info")
    assert len(info["markers"]) == 2
    # orbit really moves the camera: world position differs between frames
    p = b.call("exec_python", {"code": (
        "sc=bpy.context.scene; c=bpy.data.objects['Cam2']\n"
        "sc.frame_set(12); a=tuple(c.matrix_world.translation); sc.frame_set(18); b=tuple(c.matrix_world.translation)\n"
        "result=[a,b]")})["result"]
    assert sum(abs(x - y) for x, y in zip(*p)) > 3.0


def test_render_still_and_video(scene, tmp_path):
    b = scene
    b.call("add_primitive", {"kind": "monkey", "name": "Suz", "location": [0, 0, 1], "rotation_deg": [90, 0, 0]})
    b.call("create_material", {"name": "Gold", "base_color": [1, 0.7, 0.2], "metallic": 1, "roughness": 0.3})
    b.call("assign_material", {"object": "Suz", "material": "Gold"})
    b.call("three_point_lighting", {"target": [0, 0, 1]})
    b.call("add_camera", {"name": "Cam", "location": [0, -6, 1.5], "look_at": [0, 0, 1]})
    b.call("camera_orbit", {"camera": "Cam", "center": [0, 0, 1], "radius": 6, "height": 0.5, "start_frame": 1,
                            "end_frame": 24, "start_angle_deg": 270, "end_angle_deg": 330, "easing": "EASE_IN_OUT"})
    b.call("render_settings", {"engine": "CYCLES", "samples": 8})
    png = str(tmp_path / "still.png")
    b.call("render_frame", {"path": png, "frame": 1})
    assert os.path.getsize(png) > 1000
    mp4 = str(tmp_path / "turn.mp4")
    r = b.call("render_animation", {"path": mp4, "frame_end": 12, "samples": 8})
    w, h, n, codec = probe(mp4)
    assert (w, h, codec) == (270, 480, "h264")
    assert int(n) == 12
    assert mean_brightness(mp4, 0.1) > 10  # not a black frame


def test_kinetic_text_and_shape_keys(scene):
    b = scene
    r = b.call("kinetic_text", {"body": "HELLO WORLD", "style": "pop", "size": 0.8})
    assert r["letters"] == 10
    keys = b.call("list_keyframes", {"object": "KText_0"})
    assert keys
    b.call("add_primitive", {"kind": "sphere", "name": "Ball"})
    b.call("add_shape_key", {"object": "Ball", "name": "Squash"})
    b.call("set_shape_key", {"object": "Ball", "name": "Squash", "value": 1.0, "frame": 5})


def test_introspection_and_escape_hatch(scene):
    b = scene
    d = b.call("bpy_describe", {"path": "bpy.types.Camera"})
    assert "lens" in d["properties"]
    assert any("armature" in h for h in b.call("bpy_search", {"query": "armature"}))
    assert b.call("exec_python", {"code": "print('hi'); result = 2+2"})["result"] == 4
    with pytest.raises(Exception):
        b.call("get_object", {"name": "does-not-exist"})
    assert b.call("scene_info")["resolution"] == [270, 480]  # still alive after an error


def test_terrain_end_y_bounds_lake(scene):
    """orientation-x terrain with end_y: the lake must END in a rising far bank across +Y
    (an unbounded lake renders as an endless channel with mountains rising out of the water),
    while the water band before end_y stays at bed depth."""
    b = scene
    b.call("build_terrain", {"name": "T", "orientation": "x", "shore_y": -0.5, "far_shore_y": 22.0,
                             "land_height": 0.4, "bed_depth": -0.6, "end_y": 28.0,
                             "size_x": 80.0, "y_min": -20.0, "y_max": 70.0, "subdiv": 48})
    res = b.call("exec_python", {"code": (
        "o=bpy.data.objects['T']\n"
        "bpy.context.view_layer.update()\n"  # matrix_world is stale in background mode until evaluated
        "pts=[(o.matrix_world @ v.co) for v in o.data.vertices]\n"
        "bank=[w.z for w in pts if 3.0<w.x<8.0 and w.y>50.0]\n"
        "bed=[w.z for w in pts if 3.0<w.x<8.0 and 2.0<w.y<20.0]\n"
        "result=(min(bank) if bank else -99, max(bed) if bed else 99)")})
    z_bank_min, z_bed_max = res["result"]
    assert z_bank_min > 0.0   # far bank rises out of the water past end_y
    assert z_bed_max < 0.0    # water band before end_y stays a lake bed


def test_mountains_hill_shape_shared_smooth_mesh(scene):
    """shape="hill": rolling ridges are linked duplicates of ONE shared ico-sphere mesh
    (no per-ridge bpy.ops call - that was the scatter perf hang) and smooth-shaded, so
    distant forested ridges read soft instead of faceted pyramids."""
    b = scene
    r = b.call("build_mountains", {"name": "Hills", "y": 60.0, "span": 60.0, "count": 3, "rows": 2,
                                   "shape": "hill", "height": [10.0, 14.0],
                                   "color": [0.09, 0.15, 0.13], "haze": [0.30, 0.40, 0.38]})
    assert r["count"] == 6
    res = b.call("exec_python", {"code": (
        "obs=[o for o in bpy.data.objects if o.name.startswith('Hills_r')]\n"
        "meshes={o.data.name for o in obs}\n"
        "smooth=all(all(p.use_smooth for p in o.data.polygons) for o in obs)\n"
        "result=(len(meshes), smooth)")})
    assert res["result"] == [1, True]


def test_hdri_world_saturation_grade(scene, tmp_path):
    b = scene
    # tiny synthetic equirect HDR so the test needs no downloaded asset
    import struct, os
    hdr = tmp_path / "sky.hdr"
    hdr.write_bytes(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 1 +X 2\n" + bytes([150, 60, 60, 128]) * 2)
    r = b.call("set_hdri_world", {"image_path": str(hdr), "strength": 1.0, "saturation": 0.45, "value": 1.05})
    assert r["saturation"] == 0.45 and r["value"] == 1.05
    res = b.call("exec_python", {"code": (
        "nt=bpy.data.worlds['World'].node_tree\n"
        "hues=[n for n in nt.nodes if n.type=='HUE_SAT']\n"
        "result=(len(hues), round(hues[0].inputs['Saturation'].default_value,2) if hues else None)\n"
        "bg=[n for n in nt.nodes if n.type=='BACKGROUND'][0]\n"
        "result=result+(bg.inputs['Color'].links[0].from_node.type,)")})
    assert res["result"] == [1, 0.45, "HUE_SAT"]
    # default keeps the direct link, no hue node
    r2 = b.call("set_hdri_world", {"image_path": str(hdr)})
    res2 = b.call("exec_python", {"code": (
        "nt=bpy.data.worlds['World'].node_tree\n"
        "result=sum(1 for n in nt.nodes if n.type=='HUE_SAT')")})
    assert res2["result"] == 0


def test_hybrid_crown_granular_mass(scene):
    b = scene
    b.call("scatter_trees", {"name": "Hyb", "region": [0, 0, 2, 2], "count": 1, "seed": 7,
                             "engine": "mtree", "canopy_detail": "solid", "max_blobs": 40,
                             "leaf_image": os.path.join(os.path.dirname(__file__), "..", "examples",
                                                        "assets", "leaf_sprite.png")})
    res = b.call("exec_python", {"code": (
        "blobs=[o for o in bpy.data.objects if o.name.startswith('Hyb_00_Canopy')]\n"
        "cards=[o for o in bpy.data.objects if o.name.startswith('Hyb_00_Shell')]\n"
        "ico=bpy.data.meshes.get('CanopyBlobMesh')\n"
        "result={'blobs': len(blobs), 'cards': len(cards), 'lumpy': bool(ico and ico.get('lumpy')),\n"
        "'blob_xy': round(blobs[0].scale.x,3) if blobs else 0}")})
    r = res["result"]
    assert r["blobs"] > 0 and r["lumpy"]
    assert r["cards"] >= r["blobs"]  # doubled rim cards cover the shrunk interior blobs

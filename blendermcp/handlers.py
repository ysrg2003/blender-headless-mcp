"""Handlers that run INSIDE Blender (blender -b -P worker.py).

Every public function (no leading underscore) becomes an MCP tool: its signature, type hints and docstring are read
from this file by the server with `ast`, so there is one definition per tool. Return JSON-serializable values.
Angles are in degrees at the API surface. Frame numbers are scene frames.
"""
import contextlib
import glob
import io
import math
import os
import shutil

import bpy
from mathutils import Euler, Matrix, Vector

PRESETS = {"9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350), "16:9": (1920, 1080),
           "16:9-720p": (1280, 720), "4k": (3840, 2160)}


# ----------------------------------------------------------------------------- helpers

def _obj(name):
    o = bpy.data.objects.get(name)
    if o is None:
        raise ValueError(f"no object named {name!r}; see list_objects")
    return o


def _scene():
    return bpy.context.scene


def _link(o, collection=None):
    (collection or _scene().collection).objects.link(o)
    bpy.context.view_layer.update()
    return o


def _deg(v):
    return [math.radians(x) for x in v]


def _vec3(v, default=(0.0, 0.0, 0.0)):
    if v is None:
        return list(default)
    if len(v) != 3:
        raise ValueError("expected 3 numbers [x, y, z]")
    return [float(x) for x in v]


def _info(o):
    d = {"name": o.name, "type": o.type, "location": [round(x, 4) for x in o.location],
         "rotation_deg": [round(math.degrees(x), 3) for x in o.rotation_euler],
         "scale": [round(x, 4) for x in o.scale], "parent": o.parent.name if o.parent else None}
    if o.type == "MESH":
        d["vertices"], d["faces"] = len(o.data.vertices), len(o.data.polygons)
    if o.modifiers:
        d["modifiers"] = [m.name for m in o.modifiers]
    return d


def _activate(o):
    for x in bpy.context.view_layer.objects:
        x.select_set(False)
    if o.name not in bpy.context.view_layer.objects:
        raise ValueError(f"{o.name} is not in the active scene")
    bpy.context.view_layer.objects.active = o
    o.select_set(True)


def _mode(o, mode):
    _activate(o)
    if o.mode != mode:
        bpy.ops.object.mode_set(mode=mode)


def _fcurves(idb):
    """All F-curves of an ID, for both the classic and the layered (4.4+/5.x) action API."""
    ad = idb.animation_data
    if not ad or not ad.action:
        return []
    act = ad.action
    if hasattr(act, "fcurves"):
        return list(act.fcurves)
    out = []
    for layer in act.layers:
        for strip in layer.strips:
            for cb in getattr(strip, "channelbags", []):
                out += list(cb.fcurves)
    return out


def _set_interp(idb, interpolation, easing=None, data_path=None):
    n = 0
    for fc in _fcurves(idb):
        if data_path and fc.data_path != data_path:
            continue
        for kp in fc.keyframe_points:
            kp.interpolation = interpolation
            if easing:
                kp.easing = easing
            n += 1
    return n


# ----------------------------------------------------------------------------- scene

def new_scene(preset: str = "16:9", fps: int = 30, frame_end: int = 120, clear_color: list[float] | None = None) -> dict:
    """Start an empty scene (discards the current one). preset: 9:16, 1:1, 4:5, 16:9, 16:9-720p, 4k."""
    if preset not in PRESETS:
        raise ValueError(f"unknown preset {preset!r}; choose from {sorted(PRESETS)}")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = _scene()
    sc.render.resolution_x, sc.render.resolution_y = PRESETS[preset]
    sc.render.resolution_percentage = 100
    sc.render.fps = fps
    sc.frame_start, sc.frame_end = 1, frame_end
    sc.world = bpy.data.worlds.new("World")
    set_world(clear_color or [0.05, 0.05, 0.07], 1.0)
    return scene_info()


def save_scene(path: str) -> dict:
    """Save the scene as a .blend file."""
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=path)
    return {"saved": path}


def open_scene(path: str) -> dict:
    """Open an existing .blend file."""
    bpy.ops.wm.open_mainfile(filepath=os.path.abspath(path))
    return scene_info()


def scene_info() -> dict:
    """Summary of the scene: size, fps, frame range, active camera, objects, materials, camera-cut markers."""
    sc = _scene()
    return {"resolution": [sc.render.resolution_x, sc.render.resolution_y], "fps": sc.render.fps,
            "frame_range": [sc.frame_start, sc.frame_end], "engine": sc.render.engine,
            "camera": sc.camera.name if sc.camera else None,
            "objects": [{"name": o.name, "type": o.type} for o in sc.objects],
            "materials": [m.name for m in bpy.data.materials],
            "markers": [{"frame": m.frame, "name": m.name, "camera": m.camera.name if m.camera else None}
                        for m in sc.timeline_markers]}


def set_scene(fps: int | None = None, frame_start: int | None = None, frame_end: int | None = None,
              preset: str | None = None, width: int | None = None, height: int | None = None,
              resolution_percentage: int | None = None, current_frame: int | None = None) -> dict:
    """Change fps, frame range, canvas size (by preset or width/height), render scale or current frame."""
    sc = _scene()
    if preset:
        if preset not in PRESETS:
            raise ValueError(f"unknown preset {preset!r}")
        sc.render.resolution_x, sc.render.resolution_y = PRESETS[preset]
    if width:
        sc.render.resolution_x = width
    if height:
        sc.render.resolution_y = height
    if resolution_percentage:
        sc.render.resolution_percentage = resolution_percentage
    if fps:
        sc.render.fps = fps
    if frame_start is not None:
        sc.frame_start = frame_start
    if frame_end is not None:
        sc.frame_end = frame_end
    if current_frame is not None:
        sc.frame_set(current_frame)
    return scene_info()


def set_world(color: list[float], strength: float = 1.0) -> dict:
    """Set the background/ambient colour (RGB 0-1) and strength."""
    sc = _scene()
    if sc.world is None:
        sc.world = bpy.data.worlds.new("World")
    w = sc.world
    w.use_nodes = True
    nt = w.node_tree
    bg = nt.nodes.get("Background") or nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Color"].default_value = (*color[:3], 1.0)
    bg.inputs["Strength"].default_value = strength
    out = nt.nodes.get("World Output") or nt.nodes.new("ShaderNodeOutputWorld")
    if not bg.outputs["Background"].links:
        nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    return {"world_color": color, "strength": strength}


# ----------------------------------------------------------------------------- objects

_PRIMS = {
    "cube": lambda s: bpy.ops.mesh.primitive_cube_add(size=s),
    "plane": lambda s: bpy.ops.mesh.primitive_plane_add(size=s),
    "sphere": lambda s: bpy.ops.mesh.primitive_uv_sphere_add(radius=s / 2),
    "ico_sphere": lambda s: bpy.ops.mesh.primitive_ico_sphere_add(radius=s / 2, subdivisions=3),
    "cylinder": lambda s: bpy.ops.mesh.primitive_cylinder_add(radius=s / 2, depth=s),
    "cone": lambda s: bpy.ops.mesh.primitive_cone_add(radius1=s / 2, depth=s),
    "torus": lambda s: bpy.ops.mesh.primitive_torus_add(major_radius=s / 2, minor_radius=s / 8),
    "circle": lambda s: bpy.ops.mesh.primitive_circle_add(radius=s / 2),
    "grid": lambda s: bpy.ops.mesh.primitive_grid_add(size=s),
    "monkey": lambda s: bpy.ops.mesh.primitive_monkey_add(size=s),
}


def add_primitive(kind: str = "cube", name: str | None = None, location: list[float] | None = None,
                  rotation_deg: list[float] | None = None, scale: list[float] | None = None, size: float = 2.0,
                  smooth: bool = False) -> dict:
    """Add a mesh primitive: cube, plane, sphere, ico_sphere, cylinder, cone, torus, circle, grid, monkey."""
    if kind not in _PRIMS:
        raise ValueError(f"unknown primitive {kind!r}; choose from {sorted(_PRIMS)}")
    _PRIMS[kind](size)
    o = bpy.context.active_object
    if name:
        o.name = name
    o.location = _vec3(location)
    o.rotation_euler = _deg(_vec3(rotation_deg))
    o.scale = _vec3(scale, (1, 1, 1))
    if smooth:
        for p in o.data.polygons:
            p.use_smooth = True
    return _info(o)


def list_objects(type: str | None = None) -> list:
    """List objects (optionally only one type: MESH, CAMERA, LIGHT, ARMATURE, CURVE, FONT, EMPTY)."""
    return [_info(o) for o in _scene().objects if not type or o.type == type.upper()]


def get_object(name: str) -> dict:
    """Detailed info for one object, including materials, constraints and animation."""
    o = _obj(name)
    d = _info(o)
    d["materials"] = [s.material.name for s in o.material_slots if s.material]
    d["constraints"] = [c.type for c in o.constraints]
    d["animated"] = bool(_fcurves(o))
    d["dimensions"] = [round(x, 4) for x in o.dimensions]
    return d


def set_transform(name: str, location: list[float] | None = None, rotation_deg: list[float] | None = None,
                  scale: list[float] | None = None, frame: int | None = None) -> dict:
    """Set location/rotation/scale. With `frame`, also insert keyframes for what you set."""
    o = _obj(name)
    if location is not None:
        o.location = _vec3(location)
    if rotation_deg is not None:
        o.rotation_euler = _deg(_vec3(rotation_deg))
    if scale is not None:
        o.scale = _vec3(scale)
    if frame is not None:
        for val, path in ((location, "location"), (rotation_deg, "rotation_euler"), (scale, "scale")):
            if val is not None:
                o.keyframe_insert(data_path=path, frame=frame)
    return _info(o)


def delete_object(name: str) -> dict:
    """Delete an object."""
    bpy.data.objects.remove(_obj(name), do_unlink=True)
    return {"deleted": name}


def duplicate_object(name: str, new_name: str | None = None, linked: bool = False,
                     offset: list[float] | None = None) -> dict:
    """Copy an object (linked=True shares mesh data)."""
    o = _obj(name)
    c = o.copy()
    if o.data is not None and not linked:
        c.data = o.data.copy()
    if new_name:
        c.name = new_name
    _link(c, o.users_collection[0] if o.users_collection else None)
    c.location = Vector(o.location) + Vector(_vec3(offset))
    return _info(c)


def parent_object(child: str, parent: str, keep_transform: bool = True) -> dict:
    """Parent one object to another."""
    c, p = _obj(child), _obj(parent)
    mw = c.matrix_world.copy()
    c.parent = p
    if keep_transform:
        c.matrix_parent_inverse = p.matrix_world.inverted()
        c.matrix_world = mw
    return _info(c)


def add_empty(name: str = "Empty", location: list[float] | None = None, display: str = "PLAIN_AXES") -> dict:
    """Add an empty (a pivot or target). display: PLAIN_AXES, ARROWS, SINGLE_ARROW, CIRCLE, CUBE, SPHERE, CONE."""
    o = bpy.data.objects.new(name, None)
    o.empty_display_type = display
    o.location = _vec3(location)
    _link(o)
    return _info(o)


def import_model(path: str, name_prefix: str = "") -> dict:
    """Import .glb/.gltf/.obj/.fbx/.stl/.ply into the scene."""
    path = os.path.abspath(path)
    ext = os.path.splitext(path)[1].lower()
    before = set(bpy.data.objects.keys())
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == ".stl":
        bpy.ops.wm.stl_import(filepath=path)
    elif ext == ".ply":
        bpy.ops.wm.ply_import(filepath=path)
    else:
        raise ValueError(f"unsupported format {ext}")
    new = [bpy.data.objects[n] for n in bpy.data.objects.keys() if n not in before]
    if name_prefix:
        for o in new:
            o.name = name_prefix + o.name
    return {"imported": [o.name for o in new]}


def export_model(path: str, selected_only: bool = False) -> dict:
    """Export the scene as .glb/.gltf/.obj/.fbx."""
    path = os.path.abspath(path)
    ext = os.path.splitext(path)[1].lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.export_scene.gltf(filepath=path, use_selection=selected_only)
    elif ext == ".obj":
        bpy.ops.wm.obj_export(filepath=path, export_selected_objects=selected_only)
    elif ext == ".fbx":
        bpy.ops.export_scene.fbx(filepath=path, use_selection=selected_only)
    else:
        raise ValueError(f"unsupported format {ext}")
    return {"exported": path}


# ----------------------------------------------------------------------------- modeling

def create_mesh(name: str, vertices: list[list[float]], faces: list[list[int]] | None = None,
                edges: list[list[int]] | None = None, location: list[float] | None = None) -> dict:
    """Build a mesh from raw vertex/face (or edge) lists."""
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in vertices], [tuple(e) for e in (edges or [])], [tuple(f) for f in (faces or [])])
    me.update()
    o = bpy.data.objects.new(name, me)
    o.location = _vec3(location)
    _link(o)
    return _info(o)


def mesh_op(object: str, op: str, indices: list[int] | None = None, amount: float = 0.1, segments: int = 1,
            vector: list[float] | None = None, cuts: int = 1) -> dict:
    """Edit a mesh with bmesh. op: extrude_faces (indices=face ids, amount=distance along normal), inset_faces,
    bevel_edges (indices=edge ids, all edges if empty), subdivide (cuts), merge_by_distance, flip_normals,
    recalc_normals, triangulate, delete_faces, translate_verts (indices, vector), smooth_shading, flat_shading."""
    import bmesh
    o = _obj(object)
    if o.type != "MESH":
        raise ValueError("object is not a mesh")
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    try:
        faces = [bm.faces[i] for i in (indices or [])] if op in ("extrude_faces", "inset_faces", "delete_faces") else []
        if op == "extrude_faces":
            res = bmesh.ops.extrude_discrete_faces(bm, faces=faces)
            for f in res["faces"]:
                bmesh.ops.translate(bm, vec=f.normal * amount, verts=f.verts)
        elif op == "inset_faces":
            bmesh.ops.inset_region(bm, faces=faces, thickness=amount, depth=0.0)
        elif op == "delete_faces":
            bmesh.ops.delete(bm, geom=faces, context="FACES")
        elif op == "bevel_edges":
            edges = [bm.edges[i] for i in indices] if indices else list(bm.edges)
            bmesh.ops.bevel(bm, geom=edges, offset=amount, segments=segments, affect="EDGES")
        elif op == "subdivide":
            bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=cuts, use_grid_fill=True)
        elif op == "merge_by_distance":
            bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=amount)
        elif op == "flip_normals":
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        elif op == "recalc_normals":
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        elif op == "triangulate":
            bmesh.ops.triangulate(bm, faces=list(bm.faces))
        elif op == "translate_verts":
            bmesh.ops.translate(bm, vec=Vector(_vec3(vector)), verts=[bm.verts[i] for i in (indices or [])])
        elif op in ("smooth_shading", "flat_shading"):
            for f in bm.faces:
                f.smooth = op == "smooth_shading"
        else:
            raise ValueError("unknown op; see the docstring for the list")
        bm.to_mesh(o.data)
    finally:
        bm.free()
    o.data.update()
    return _info(o)


_MODS = {"subsurf": "SUBSURF", "mirror": "MIRROR", "array": "ARRAY", "solidify": "SOLIDIFY", "bevel": "BEVEL",
         "boolean": "BOOLEAN", "displace": "DISPLACE", "screw": "SCREW", "wireframe": "WIREFRAME",
         "decimate": "DECIMATE", "remesh": "REMESH", "smooth": "SMOOTH", "simple_deform": "SIMPLE_DEFORM",
         "wave": "WAVE", "curve": "CURVE", "lattice": "LATTICE", "shrinkwrap": "SHRINKWRAP", "skin": "SKIN",
         "triangulate": "TRIANGULATE", "weld": "WELD", "edge_split": "EDGE_SPLIT", "cast": "CAST",
         "ocean": "OCEAN", "build": "BUILD", "explode": "EXPLODE"}


def add_modifier(object: str, type: str, name: str | None = None, properties: dict | None = None) -> dict:
    """Add a modifier. type: subsurf, mirror, array, solidify, bevel, boolean, displace, screw, wireframe, decimate,
    remesh, smooth, simple_deform, wave, curve, lattice, shrinkwrap, skin, triangulate, weld, edge_split, cast, ocean,
    build, explode (or any Blender modifier type id). properties: modifier properties by name, e.g. {"levels": 2} or
    {"operation": "DIFFERENCE", "object": "Cube2"} (object-valued properties accept an object name)."""
    o = _obj(object)
    t = _MODS.get(type.lower(), type.upper())
    m = o.modifiers.new(name or type.title(), t)
    for k, v in (properties or {}).items():
        if not hasattr(m, k):
            o.modifiers.remove(m)
            raise ValueError(f"{t} modifier has no property {k!r}; use bpy_describe('bpy.types.{m.__class__.__name__}')")
        if isinstance(v, str) and v in bpy.data.objects and k in (
                "object", "target", "offset_object", "mirror_object", "auxiliary_target"):
            v = bpy.data.objects[v]
        setattr(m, k, v)
    return {"object": o.name, "modifier": m.name, "type": m.type}


def apply_modifier(object: str, modifier: str) -> dict:
    """Apply a modifier permanently."""
    o = _obj(object)
    _activate(o)
    bpy.ops.object.modifier_apply(modifier=modifier)
    return _info(o)


def remove_modifier(object: str, modifier: str) -> dict:
    """Remove a modifier."""
    o = _obj(object)
    o.modifiers.remove(o.modifiers[modifier])
    return _info(o)


def add_curve(name: str, points: list[list[float]], kind: str = "BEZIER", bevel_depth: float = 0.0,
              cyclic: bool = False, location: list[float] | None = None) -> dict:
    """Create a curve through points (kind: BEZIER, POLY, NURBS). bevel_depth > 0 gives it thickness (tubes, ribbons)."""
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = bevel_depth
    sp = cu.splines.new(kind.upper())
    if kind.upper() == "BEZIER":
        sp.bezier_points.add(len(points) - 1)
        for bp, p in zip(sp.bezier_points, points):
            bp.co = p
            bp.handle_left_type = bp.handle_right_type = "AUTO"
    else:
        sp.points.add(len(points) - 1)
        for pt, p in zip(sp.points, points):
            pt.co = (*p, 1.0)
    sp.use_cyclic_u = cyclic
    o = bpy.data.objects.new(name, cu)
    o.location = _vec3(location)
    _link(o)
    return _info(o)


def convert_to_mesh(object: str) -> dict:
    """Convert a curve/text object to a mesh."""
    o = _obj(object)
    _activate(o)
    bpy.ops.object.convert(target="MESH")
    return _info(bpy.context.active_object)


# ----------------------------------------------------------------------------- geometry nodes

_GN_PREFIXES = ("GeometryNode", "FunctionNode", "ShaderNodeMath", "ShaderNodeVectorMath", "ShaderNodeMapRange",
                "ShaderNodeValue", "ShaderNodeTexNoise", "ShaderNodeClamp", "ShaderNodeCombineXYZ",
                "ShaderNodeSeparateXYZ", "ShaderNodeTexVoronoi", "ShaderNodeTexWave", "ShaderNodeTexGradient",
                "ShaderNodeMix", "ShaderNodeFloatCurve", "ShaderNodeTexWhiteNoise", "ShaderNodeRGBCurve")


def gn_node_types(filter: str = "") -> list:
    """List Geometry Nodes node type names (bpy class names to pass to gn_add_node), optionally filtered by substring."""
    # 5.x registers node RNA lazily, so force registration via getattr on dir(bpy.types) names.
    names = set()
    for n in dir(bpy.types):
        if n.startswith(_GN_PREFIXES) and filter.lower() in n.lower():
            try:
                getattr(bpy.types, n)
            except Exception:
                continue
            names.add(n)
    return sorted(names)


def gn_new(name: str, object: str | None = None) -> dict:
    """Create a Geometry Nodes tree (with Geometry in/out) and optionally attach it to an object as a modifier."""
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gi = tree.nodes.new("NodeGroupInput")
    gi.name = "Group Input"
    gi.location = (-600, 0)
    go = tree.nodes.new("NodeGroupOutput")
    go.name = "Group Output"
    go.location = (600, 0)
    res = {"tree": tree.name}
    if object:
        o = _obj(object)
        m = o.modifiers.new(name, "NODES")
        m.node_group = tree
        res.update(object=o.name, modifier=m.name)
    return res


def _tree(name):
    t = bpy.data.node_groups.get(name)
    if t is None:
        raise ValueError(f"no node group {name!r}")
    return t


def _sock(sockets, ref):
    if isinstance(ref, int):
        return sockets[ref]
    for s in sockets:
        if s.identifier == ref or s.name == ref:
            return s
    raise ValueError(f"no socket {ref!r}; available: {[s.name for s in sockets]}")


def gn_add_node(tree: str, node_type: str, name: str | None = None, location: list[float] | None = None,
                properties: dict | None = None, inputs: dict | None = None) -> dict:
    """Add a node to a tree. node_type is a class name from gn_node_types (e.g. GeometryNodeDistributePointsOnFaces).
    properties: node attributes (e.g. {"distribute_method": "POISSON"}). inputs: socket defaults by name
    (object-valued sockets accept an object name)."""
    t = _tree(tree)
    n = t.nodes.new(node_type)
    if name:
        n.name = name
    if location:
        n.location = location[:2]
    for k, v in (properties or {}).items():
        setattr(n, k, v)
    for k, v in (inputs or {}).items():
        gn_set_input(tree, n.name, k, v)
    return {"node": n.name, "inputs": [s.name for s in n.inputs], "outputs": [s.name for s in n.outputs]}


def gn_set_input(tree: str, node: str, socket: str, value) -> dict:
    """Set an unlinked input socket's default value on a node."""
    t = _tree(tree)
    s = _sock(t.nodes[node].inputs, socket)
    if isinstance(value, str) and value in bpy.data.objects:
        value = bpy.data.objects[value]
    elif isinstance(value, str) and value in bpy.data.materials:
        value = bpy.data.materials[value]
    s.default_value = value
    return {"node": node, "socket": s.name}


def gn_link(tree: str, from_node: str, from_socket: str, to_node: str, to_socket: str) -> dict:
    """Connect an output socket to an input socket (sockets by name or index)."""
    t = _tree(tree)
    a = _sock(t.nodes[from_node].outputs, from_socket)
    b = _sock(t.nodes[to_node].inputs, to_socket)
    t.links.new(a, b)
    return {"linked": f"{from_node}.{a.name} -> {to_node}.{b.name}"}


def gn_expose_input(tree: str, name: str, socket_type: str = "NodeSocketFloat", default=None,
                    min_value: float | None = None, max_value: float | None = None) -> dict:
    """Add a user-facing input to the tree (appears on the modifier). socket_type: NodeSocketFloat, NodeSocketInt,
    NodeSocketVector, NodeSocketBool, NodeSocketObject, NodeSocketMaterial, NodeSocketColor."""
    t = _tree(tree)
    s = t.interface.new_socket(name, in_out="INPUT", socket_type=socket_type)
    if default is not None:
        s.default_value = default
    if min_value is not None and hasattr(s, "min_value"):
        s.min_value = min_value
    if max_value is not None and hasattr(s, "max_value"):
        s.max_value = max_value
    return {"input": name, "identifier": s.identifier}


def gn_set_modifier_input(object: str, modifier: str, input: str, value, frame: int | None = None) -> dict:
    """Set an exposed tree input on an object's Geometry Nodes modifier (keyframe it with `frame`)."""
    o = _obj(object)
    m = o.modifiers[modifier]
    ident = None
    for it in m.node_group.interface.items_tree:
        if getattr(it, "in_out", "") == "INPUT" and it.name == input:
            ident = it.identifier
    if ident is None:
        raise ValueError(f"tree has no exposed input {input!r}")
    if isinstance(value, str) and value in bpy.data.objects:
        value = bpy.data.objects[value]
    m[ident] = value
    if frame is not None:
        m.keyframe_insert(f'["{ident}"]', frame=frame)
    o.update_tag()
    return {"object": object, "input": input}


def gn_describe(tree: str) -> dict:
    """List nodes (with sockets) and links of a tree."""
    t = _tree(tree)
    return {"nodes": [{"name": n.name, "type": n.bl_idname, "inputs": [s.name for s in n.inputs],
                       "outputs": [s.name for s in n.outputs]} for n in t.nodes],
            "links": [f"{lk.from_node.name}.{lk.from_socket.name} -> {lk.to_node.name}.{lk.to_socket.name}"
                      for lk in t.links]}


def gn_preset(object: str, preset: str, instance_object: str | None = None, density: float = 20.0,
              seed: int = 0, scale_min: float = 0.5, scale_max: float = 1.2, strength: float = 0.3,
              noise_scale: float = 3.0) -> dict:
    """Attach a ready-made procedural setup. preset: scatter (instances of `instance_object` over the surface of
    `object`, keeps the original), noise_displace (organic noise displacement of vertices)."""
    o = _obj(object)
    if preset == "scatter":
        if not instance_object:
            raise ValueError("scatter needs instance_object")
        info = gn_new(f"GN_scatter_{o.name}", object)
        t = info["tree"]
        tr = bpy.data.node_groups[t]
        gn_add_node(t, "GeometryNodeDistributePointsOnFaces", name="dist", location=[-300, 100],
                    properties={"distribute_method": "RANDOM"}, inputs={"Density": density, "Seed": seed})
        gn_add_node(t, "GeometryNodeObjectInfo", name="objinfo", location=[-300, -200],
                    properties={"transform_space": "RELATIVE"}, inputs={"Object": instance_object, "As Instance": True})
        gn_add_node(t, "FunctionNodeRandomValue", name="rand", location=[-300, -400],
                    properties={"data_type": "FLOAT"})
        for s in tr.nodes["rand"].inputs:
            if s.type == "VALUE" and s.name == "Min":
                s.default_value = scale_min
            if s.type == "VALUE" and s.name == "Max":
                s.default_value = scale_max
        gn_add_node(t, "GeometryNodeInstanceOnPoints", name="inst", location=[0, 0])
        gn_add_node(t, "GeometryNodeJoinGeometry", name="join", location=[300, 0])
        gn_link(t, "Group Input", "Geometry", "dist", "Mesh")
        gn_link(t, "dist", "Points", "inst", "Points")
        gn_link(t, "dist", "Rotation", "inst", "Rotation")
        gn_link(t, "objinfo", "Geometry", "inst", "Instance")
        rand_out = [s for s in tr.nodes["rand"].outputs if s.type == "VALUE" and s.enabled][0]
        tr.links.new(rand_out, _sock(tr.nodes["inst"].inputs, "Scale"))
        gn_link(t, "Group Input", "Geometry", "join", "Geometry")
        gn_link(t, "inst", "Instances", "join", "Geometry")
        gn_link(t, "join", "Geometry", "Group Output", "Geometry")
        # RELATIVE transform space keeps the source's offset from the target; snap the source onto the target so
        # instances land on the surface (the source itself usually ends up hidden inside the target).
        src = _obj(instance_object)
        src.location = o.location
        return {"tree": t, "modifier": info["modifier"]}
    if preset == "noise_displace":
        info = gn_new(f"GN_noise_{o.name}", object)
        t = info["tree"]
        tr = bpy.data.node_groups[t]
        noise = tr.nodes.new("ShaderNodeTexNoise")
        noise.name = "noise"
        noise.inputs["Scale"].default_value = noise_scale
        nrm = tr.nodes.new("GeometryNodeInputNormal")
        nrm.name = "normal"
        centre = tr.nodes.new("ShaderNodeMath")
        centre.name = "centre"
        centre.operation = "SUBTRACT"
        centre.inputs[1].default_value = 0.5
        mul = tr.nodes.new("ShaderNodeVectorMath")
        mul.name = "scalevec"
        mul.operation = "SCALE"
        setp = tr.nodes.new("GeometryNodeSetPosition")
        setp.name = "setpos"
        tr.links.new(noise.outputs["Fac"], centre.inputs[0])
        tr.links.new(nrm.outputs["Normal"], mul.inputs[0])
        amp = tr.nodes.new("ShaderNodeMath")
        amp.name = "amp"
        amp.operation = "MULTIPLY"
        amp.inputs[1].default_value = strength
        tr.links.new(centre.outputs[0], amp.inputs[0])
        tr.links.new(amp.outputs[0], _sock(mul.inputs, "Scale"))
        tr.links.new(mul.outputs["Vector"], setp.inputs["Offset"])
        gn_link(t, "Group Input", "Geometry", "setpos", "Geometry")
        gn_link(t, "setpos", "Geometry", "Group Output", "Geometry")
        return {"tree": t, "modifier": info["modifier"]}
    raise ValueError("unknown preset; choose scatter or noise_displace")


# ----------------------------------------------------------------------------- materials, lights

def create_material(name: str, base_color: list[float] | None = None, metallic: float = 0.0, roughness: float = 0.5,
                    emission_color: list[float] | None = None, emission_strength: float = 0.0,
                    alpha: float = 1.0, image_path: str | None = None) -> dict:
    """Create a Principled BSDF material (colour RGB 0-1). image_path adds an image texture as base colour."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*(base_color or [0.8, 0.8, 0.8])[:3], 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = min(0.35, roughness * 2.5)
    bsdf.inputs["Alpha"].default_value = alpha
    if emission_color is not None or emission_strength:
        bsdf.inputs["Emission Color"].default_value = (*(emission_color or [1, 1, 1])[:3], 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    if image_path:
        tex = m.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(os.path.abspath(image_path))
        m.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return {"material": m.name}


def assign_material(object: str, material: str, slot: int = 0) -> dict:
    """Assign a material to an object (mesh, curve or text)."""
    o = _obj(object)
    m = bpy.data.materials.get(material)
    if m is None:
        raise ValueError(f"no material {material!r}")
    while len(o.data.materials) <= slot:
        o.data.materials.append(None)
    o.data.materials[slot] = m
    return {"object": object, "material": material}


def update_material(material: str, base_color: list[float] | None = None, metallic: float | None = None,
                    roughness: float | None = None, emission_strength: float | None = None,
                    frame: int | None = None) -> dict:
    """Change material values; with `frame`, keyframe them (animated colour/emission)."""
    m = bpy.data.materials[material]
    b = m.node_tree.nodes["Principled BSDF"]

    def setv(name, v):
        sock = b.inputs[name]
        sock.default_value = v
        if frame is not None:
            sock.keyframe_insert("default_value", frame=frame)

    if base_color is not None:
        setv("Base Color", (*base_color[:3], 1.0))
    if metallic is not None:
        setv("Metallic", metallic)
    if roughness is not None:
        setv("Roughness", roughness)
    if emission_strength is not None:
        setv("Emission Strength", emission_strength)
    return {"material": material}


def add_light(name: str = "Light", type: str = "AREA", location: list[float] | None = None,
              rotation_deg: list[float] | None = None, energy: float = 500.0, color: list[float] | None = None,
              size: float = 2.0, look_at: list[float] | None = None) -> dict:
    """Add a light. type: POINT, SUN, SPOT, AREA. energy is watts (SUN: strength). look_at aims it at a point."""
    li = bpy.data.lights.new(name, type.upper())
    li.energy = energy
    li.color = (color or [1, 1, 1])[:3]
    if hasattr(li, "size"):
        li.size = size
    o = bpy.data.objects.new(name, li)
    o.location = _vec3(location, (4, -4, 6))
    o.rotation_euler = _deg(_vec3(rotation_deg))
    _link(o)
    if look_at:
        o.rotation_euler = (Vector(look_at) - o.location).to_track_quat("-Z", "Y").to_euler()
    return _info(o)


def three_point_lighting(target: list[float] | None = None, strength: float = 1.0) -> dict:
    """Add key, fill and rim area lights aimed at a target point."""
    t = _vec3(target)
    out = []
    for nm, loc, e in (("Key", (4, -4, 5), 800), ("Fill", (-5, -3, 2), 250), ("Rim", (0, 5, 4), 500)):
        out.append(add_light(nm, "AREA", [t[0] + loc[0], t[1] + loc[1], t[2] + loc[2]], energy=e * strength,
                             size=3.0, look_at=t)["name"])
    return {"lights": out}


# ----------------------------------------------------------------------------- text

def add_text(body: str, name: str = "Text", location: list[float] | None = None, size: float = 1.0,
             extrude: float = 0.0, bevel: float = 0.0, align: str = "CENTER", font_path: str | None = None,
             rotation_deg: list[float] | None = None) -> dict:
    """Add a 3D text object. extrude gives depth. align: LEFT, CENTER, RIGHT. Default rotation stands the text up
    facing -Y so a front camera reads it."""
    cu = bpy.data.curves.new(name, "FONT")
    cu.body = body
    cu.size = size
    cu.extrude = extrude
    cu.bevel_depth = bevel
    cu.align_x = align.upper()
    if font_path:
        cu.font = bpy.data.fonts.load(os.path.abspath(font_path))
    o = bpy.data.objects.new(name, cu)
    o.location = _vec3(location)
    o.rotation_euler = _deg(_vec3(rotation_deg, (90, 0, 0)))
    _link(o)
    return _info(o)


def kinetic_text(body: str, style: str = "pop", start_frame: int = 1, frames_per_letter: int = 2,
                 location: list[float] | None = None, size: float = 1.0, extrude: float = 0.05,
                 material: str | None = None, name: str = "KText") -> dict:
    """Per-letter animated text. style: pop (scale overshoot), rise (slide up while growing), drop (fall in with
    bounce), typewriter (letters appear one by one). One text object per letter, parented to an empty."""
    if style not in ("pop", "rise", "drop", "typewriter"):
        raise ValueError("style must be pop, rise, drop or typewriter")
    root = bpy.data.objects.new(name, None)
    root.location = _vec3(location)
    _link(root)
    cursor = 0.0
    letters = []
    mat = bpy.data.materials.get(material) if material else None
    for i, ch in enumerate(body):
        if ch == " ":
            cursor += size * 0.45
            continue
        cu = bpy.data.curves.new(f"{name}_{i}", "FONT")
        cu.body, cu.size, cu.extrude, cu.align_x = ch, size, extrude, "LEFT"
        o = bpy.data.objects.new(f"{name}_{i}", cu)
        o.rotation_euler = _deg((90, 0, 0))
        o.parent = root
        _link(o)
        if mat:
            cu.materials.append(mat)
        bpy.context.view_layer.update()
        o.location = (cursor, 0, 0)
        cursor += max(o.dimensions.x, size * 0.3) + size * 0.08
        f0 = start_frame + len(letters) * frames_per_letter
        letters.append(o)
        if style == "pop":
            for fr, s in ((0, 0.0), (4, 1.25), (7, 1.0)):
                o.scale = (s, s, s)
                o.keyframe_insert("scale", frame=f0 + fr)
        elif style == "rise":
            z = o.location.z
            o.location.z = z - size * 0.8
            o.scale = (0.01, 0.01, 0.01)
            o.keyframe_insert("location", frame=f0)
            o.keyframe_insert("scale", frame=f0)
            o.location.z = z
            o.scale = (1, 1, 1)
            o.keyframe_insert("location", frame=f0 + 8)
            o.keyframe_insert("scale", frame=f0 + 8)
        elif style == "drop":
            z = o.location.z
            for fr, dz in ((0, size * 3), (6, 0), (8, size * 0.25), (10, 0)):
                o.location.z = z + dz
                o.keyframe_insert("location", frame=f0 + fr)
        else:
            o.scale = (0, 0, 0)
            o.keyframe_insert("scale", frame=f0 - 1)
            o.scale = (1, 1, 1)
            o.keyframe_insert("scale", frame=f0)
            _set_interp(o, "CONSTANT")
    for o in letters:
        o.location.x -= cursor / 2
        if style != "typewriter":
            _set_interp(o, "BEZIER", "EASE_OUT")
    return {"root": root.name, "letters": len(letters), "ends_at_frame": start_frame + len(letters) * frames_per_letter + 10}


# ----------------------------------------------------------------------------- animation

def keyframe(object: str, frame: int, property: str = "location", value: list[float] | float | None = None,
             index: int = -1) -> dict:
    """Keyframe an object property at a frame. property is an RNA path (location, rotation_euler, scale, or e.g.
    'hide_render', 'data.lens'). value optional (rotation_euler is in degrees); if omitted the current value is keyed."""
    o = _obj(object)
    if value is not None:
        if property == "rotation_euler":
            o.rotation_euler = _deg(value)
        elif "." in property:
            owner, attr = property.rsplit(".", 1)
            setattr(o.path_resolve(owner), attr, value)
        elif isinstance(value, list):
            setattr(o, property, value)
        elif index >= 0:
            getattr(o, property)[index] = value
        else:
            setattr(o, property, value)
    o.keyframe_insert(data_path=property, frame=frame, index=index)
    return {"object": object, "property": property, "frame": frame}


def set_interpolation(object: str, interpolation: str = "BEZIER", easing: str = "AUTO",
                      property: str | None = None) -> dict:
    """Set keyframe interpolation (CONSTANT, LINEAR, BEZIER, SINE, QUAD, CUBIC, BACK, BOUNCE, ELASTIC...) and easing
    (AUTO, EASE_IN, EASE_OUT, EASE_IN_OUT) for an object's keys, optionally one property path. Works on armatures
    (all bones)."""
    n = _set_interp(_obj(object), interpolation, None if easing == "AUTO" else easing, property)
    return {"keyframes_changed": n}


def list_keyframes(object: str) -> list:
    """List animated channels of an object with their keyframe frames and values."""
    return [{"path": fc.data_path, "index": fc.array_index,
             "keys": [[round(k.co[0], 2), round(k.co[1], 4)] for k in fc.keyframe_points]}
            for fc in _fcurves(_obj(object))]


def clear_animation(object: str) -> dict:
    """Remove all animation from an object."""
    _obj(object).animation_data_clear()
    return {"cleared": object}


def add_shape_key(object: str, name: str, value: float = 0.0, offsets: list[list[float]] | None = None) -> dict:
    """Add a shape key (blend shape). offsets: optional per-vertex [dx,dy,dz] list defining the target shape."""
    o = _obj(object)
    if o.data.shape_keys is None:
        o.shape_key_add(name="Basis")
    sk = o.shape_key_add(name=name)
    if offsets:
        for v, off in zip(sk.data, offsets):
            v.co = Vector(v.co) + Vector(off)
    sk.value = value
    return {"shape_key": sk.name}


def set_shape_key(object: str, name: str, value: float, frame: int | None = None) -> dict:
    """Set (and optionally keyframe) a shape key value 0-1."""
    sk = _obj(object).data.shape_keys.key_blocks[name]
    sk.value = value
    if frame is not None:
        sk.keyframe_insert("value", frame=frame)
    return {"shape_key": name, "value": value}


def add_noise(object: str, property: str = "location", strength: float = 0.05, scale: float = 10.0,
              index: int = -1) -> dict:
    """Add procedural noise (handheld shake, wobble) to a channel via an F-curve modifier. Inserts a key first if the
    property has none."""
    o = _obj(object)
    if not any(fc.data_path == property for fc in _fcurves(o)):
        o.keyframe_insert(property, frame=_scene().frame_start)
    n = 0
    for fc in _fcurves(o):
        if fc.data_path == property and (index < 0 or fc.array_index == index):
            m = fc.modifiers.new("NOISE")
            m.strength, m.scale = strength, scale
            n += 1
    return {"channels": n}


# ----------------------------------------------------------------------------- armature / rigging

def create_armature(name: str, bones: list[dict], location: list[float] | None = None) -> dict:
    """Create an armature. bones: [{"name","head":[x,y,z],"tail":[x,y,z],"parent":name|null,"connected":bool,
    "roll_deg":0}]. Parents must be listed before children. Coordinates are armature-local."""
    arm = bpy.data.armatures.new(name)
    o = bpy.data.objects.new(name, arm)
    o.location = _vec3(location)
    _link(o)
    _mode(o, "EDIT")
    eb = arm.edit_bones
    for b in bones:
        e = eb.new(b["name"])
        e.head, e.tail = Vector(b["head"]), Vector(b["tail"])
        e.roll = math.radians(b.get("roll_deg", 0))
        if b.get("parent"):
            e.parent = eb[b["parent"]]
            e.use_connect = bool(b.get("connected", False))
    bpy.ops.object.mode_set(mode="OBJECT")
    return {"armature": o.name, "bones": [b.name for b in arm.bones]}


def humanoid_rig(name: str = "Rig", location: list[float] | None = None, height: float = 1.8) -> dict:
    """Create a standard humanoid armature (root, hips, spine, chest, neck, head, shoulders, arms, hands, legs, feet)
    in a T-pose, scaled by height. Side bones end in .L/.R (e.g. upper_arm.L, thigh.R)."""
    s = height / 1.8

    def P(x, y, z):
        return [x * s, y * s, z * s]

    bones = [
        {"name": "root", "head": P(0, 0, 0), "tail": P(0, 0, 0.12), "parent": None},
        {"name": "hips", "head": P(0, 0, 0.95), "tail": P(0, 0, 1.08), "parent": "root"},
        {"name": "spine", "head": P(0, 0, 1.08), "tail": P(0, 0, 1.28), "parent": "hips", "connected": True},
        {"name": "chest", "head": P(0, 0, 1.28), "tail": P(0, 0, 1.48), "parent": "spine", "connected": True},
        {"name": "neck", "head": P(0, 0, 1.48), "tail": P(0, 0, 1.58), "parent": "chest", "connected": True},
        {"name": "head", "head": P(0, 0, 1.58), "tail": P(0, 0, 1.80), "parent": "neck", "connected": True},
    ]
    for sd, k in ((".L", 1), (".R", -1)):
        bones += [
            {"name": "shoulder" + sd, "head": P(0.04 * k, 0, 1.46), "tail": P(0.18 * k, 0, 1.46), "parent": "chest"},
            {"name": "upper_arm" + sd, "head": P(0.18 * k, 0, 1.46), "tail": P(0.46 * k, 0, 1.46),
             "parent": "shoulder" + sd, "connected": True},
            {"name": "forearm" + sd, "head": P(0.46 * k, 0, 1.46), "tail": P(0.72 * k, 0, 1.46),
             "parent": "upper_arm" + sd, "connected": True},
            {"name": "hand" + sd, "head": P(0.72 * k, 0, 1.46), "tail": P(0.84 * k, 0, 1.46),
             "parent": "forearm" + sd, "connected": True},
            {"name": "thigh" + sd, "head": P(0.09 * k, 0, 0.95), "tail": P(0.09 * k, 0, 0.50), "parent": "hips"},
            {"name": "shin" + sd, "head": P(0.09 * k, 0, 0.50), "tail": P(0.09 * k, 0, 0.08),
             "parent": "thigh" + sd, "connected": True},
            {"name": "foot" + sd, "head": P(0.09 * k, 0, 0.08), "tail": P(0.09 * k, -0.18, 0.0),
             "parent": "shin" + sd, "connected": True},
        ]
    return create_armature(name, bones, location)


def list_bones(armature: str) -> list:
    """List bones with parent, head/tail and current pose."""
    o = _obj(armature)
    out = []
    for b in o.data.bones:
        pb = o.pose.bones[b.name]
        out.append({"name": b.name, "parent": b.parent.name if b.parent else None,
                    "head": [round(x, 3) for x in b.head_local], "tail": [round(x, 3) for x in b.tail_local],
                    "pose_rotation_deg": [round(math.degrees(x), 2) for x in pb.rotation_euler],
                    "constraints": [c.type for c in pb.constraints]})
    return out


def pose_bone(armature: str, bone: str, rotation_deg: list[float] | None = None, location: list[float] | None = None,
              scale: list[float] | None = None, frame: int | None = None) -> dict:
    """Pose a bone (rotation in degrees, XYZ euler, relative to the rest pose). With `frame`, keyframe what you set."""
    o = _obj(armature)
    pb = o.pose.bones.get(bone)
    if pb is None:
        raise ValueError(f"no bone {bone!r}; see list_bones")
    pb.rotation_mode = "XYZ"
    if rotation_deg is not None:
        pb.rotation_euler = _deg(rotation_deg)
    if location is not None:
        pb.location = location
    if scale is not None:
        pb.scale = scale
    if frame is not None:
        base = f'pose.bones["{bone}"].'
        for val, p in ((rotation_deg, "rotation_euler"), (location, "location"), (scale, "scale")):
            if val is not None:
                o.keyframe_insert(base + p, frame=frame)
    return {"bone": bone, "rotation_deg": rotation_deg}


def keyframe_pose(armature: str, frame: int, bones: list[str] | None = None) -> dict:
    """Keyframe the current pose of all (or the listed) bones at a frame."""
    o = _obj(armature)
    names = bones or [b.name for b in o.pose.bones]
    for n in names:
        pb = o.pose.bones[n]
        if pb.rotation_mode == "QUATERNION":
            pb.rotation_mode = "XYZ"
        base = f'pose.bones["{n}"].'
        o.keyframe_insert(base + "rotation_euler", frame=frame)
        o.keyframe_insert(base + "location", frame=frame)
        o.keyframe_insert(base + "scale", frame=frame)
    return {"keyed_bones": len(names), "frame": frame}


def bind_mesh(mesh: str, armature: str, mode: str = "AUTO") -> dict:
    """Skin a mesh to an armature. mode: AUTO (automatic weights), ENVELOPE, EMPTY (vertex groups only, weights by
    set_vertex_weight)."""
    m, a = _obj(mesh), _obj(armature)
    t = {"AUTO": "ARMATURE_AUTO", "ENVELOPE": "ARMATURE_ENVELOPE", "EMPTY": "ARMATURE_NAME"}[mode.upper()]
    for x in bpy.context.view_layer.objects:
        x.select_set(False)
    m.select_set(True)
    a.select_set(True)
    bpy.context.view_layer.objects.active = a
    bpy.ops.object.parent_set(type=t)
    return {"mesh": mesh, "armature": armature, "vertex_groups": [g.name for g in m.vertex_groups]}


def attach_to_bone(object: str, armature: str, bone: str) -> dict:
    """Rigidly attach an object to a bone (follows it exactly, no deformation), good for props and robot parts."""
    o, a = _obj(object), _obj(armature)
    bpy.context.view_layer.update()
    mw = o.matrix_world.copy()
    pb = a.pose.bones[bone]
    # Blender bone parenting attaches at the bone tail: parent matrix = arm world @ pose matrix @ tail offset.
    pm = a.matrix_world @ pb.matrix @ Matrix.Translation((0, pb.bone.length, 0))
    o.parent = a
    o.parent_type = "BONE"
    o.parent_bone = bone
    o.matrix_parent_inverse = Matrix.Identity(4)
    o.matrix_basis = pm.inverted() @ mw
    bpy.context.view_layer.update()
    return _info(o)


def set_vertex_weight(mesh: str, group: str, vertices: list[int], weight: float = 1.0) -> dict:
    """Assign vertices to a vertex group (created if missing) with a weight, for manual skinning."""
    m = _obj(mesh)
    g = m.vertex_groups.get(group) or m.vertex_groups.new(name=group)
    g.add(vertices, weight, "REPLACE")
    return {"group": group, "vertices": len(vertices)}


def add_ik(armature: str, bone: str, chain_length: int = 2, target: str | None = None,
           pole: str | None = None, pole_angle_deg: float = -90.0) -> dict:
    """Add an IK constraint to a bone's tip (e.g. hand.L with chain 2 = arm). Creates an empty target at the bone tip
    if `target` is not given; move that empty (set_transform with frame) to animate the limb."""
    o = _obj(armature)
    pb = o.pose.bones[bone]
    if target is None:
        tgt = bpy.data.objects.new(f"IK_{bone}", None)
        tgt.empty_display_type = "SPHERE"
        tgt.empty_display_size = 0.08
        tgt.location = o.matrix_world @ pb.tail
        _link(tgt)
    else:
        tgt = _obj(target)
    c = pb.constraints.new("IK")
    c.target = tgt
    c.chain_count = chain_length
    if pole:
        c.pole_target = _obj(pole)
        c.pole_angle = math.radians(pole_angle_deg)
    return {"constraint": c.name, "target": tgt.name, "chain_length": chain_length}


def add_bone_constraint(armature: str, bone: str, type: str, target: str | None = None,
                        properties: dict | None = None) -> dict:
    """Add a pose-bone constraint (COPY_ROTATION, COPY_LOCATION, TRACK_TO, DAMPED_TRACK, LIMIT_ROTATION, STRETCH_TO,
    LIMIT_LOCATION, CHILD_OF...). target: an object name. properties: constraint properties by name."""
    pb = _obj(armature).pose.bones[bone]
    c = pb.constraints.new(type.upper())
    if target:
        c.target = _obj(target)
    for k, v in (properties or {}).items():
        setattr(c, k, v)
    return {"constraint": c.name}


def walk_cycle(armature: str, frames: int = 24, start_frame: int = 1, stride_deg: float = 30.0,
               arm_swing_deg: float = 20.0, cycles: int = 1) -> dict:
    """Keyframe a basic looping walk on a humanoid_rig (thigh/shin/upper_arm swing)."""
    o = _obj(armature)
    h = frames // 2
    for c in range(cycles):
        f0 = start_frame + c * frames
        for f, ph in ((f0, 1), (f0 + h, -1), (f0 + frames, 1)):
            pose_bone(armature, "thigh.L", [ph * stride_deg, 0, 0], frame=f)
            pose_bone(armature, "thigh.R", [-ph * stride_deg, 0, 0], frame=f)
            pose_bone(armature, "shin.L", [max(0, -ph) * stride_deg, 0, 0], frame=f)
            pose_bone(armature, "shin.R", [max(0, ph) * stride_deg, 0, 0], frame=f)
            pose_bone(armature, "upper_arm.L", [0, 0, -ph * arm_swing_deg], frame=f)
            pose_bone(armature, "upper_arm.R", [0, 0, ph * arm_swing_deg], frame=f)
    _set_interp(o, "LINEAR")
    return {"frames": frames * cycles, "end_frame": start_frame + frames * cycles}


# ----------------------------------------------------------------------------- cameras

def add_camera(name: str = "Camera", location: list[float] | None = None, rotation_deg: list[float] | None = None,
               lens: float = 50.0, sensor_width: float = 36.0, look_at: list[float] | None = None,
               set_active: bool = True, dof_object: str | None = None, fstop: float = 0.0,
               ortho_scale: float | None = None) -> dict:
    """Add a camera. lens is focal length in mm. look_at aims it at a point. dof_object + fstop (e.g. 2.8) enable depth
    of field focused on that object. ortho_scale makes it orthographic. Several cameras can coexist (camera_cut)."""
    cd = bpy.data.cameras.new(name)
    cd.lens, cd.sensor_width = lens, sensor_width
    if ortho_scale:
        cd.type, cd.ortho_scale = "ORTHO", ortho_scale
    if dof_object or fstop:
        cd.dof.use_dof = True
        cd.dof.aperture_fstop = fstop or 2.8
        if dof_object:
            cd.dof.focus_object = _obj(dof_object)
    o = bpy.data.objects.new(name, cd)
    o.location = _vec3(location, (0, -8, 2))
    o.rotation_euler = _deg(_vec3(rotation_deg, (90, 0, 0)))
    _link(o)
    if look_at:
        o.rotation_euler = (Vector(look_at) - o.location).to_track_quat("-Z", "Y").to_euler()
    if set_active or _scene().camera is None:
        _scene().camera = o
    return _info(o)


def set_active_camera(name: str) -> dict:
    """Make a camera the render camera."""
    o = _obj(name)
    if o.type != "CAMERA":
        raise ValueError("not a camera")
    _scene().camera = o
    return {"camera": name}


def camera_look_at(camera: str, target: str | None = None, point: list[float] | None = None) -> dict:
    """Make a camera track an object (live Track-To constraint) or aim once at a point."""
    c = _obj(camera)
    if target:
        for k in [k for k in c.constraints if k.type == "TRACK_TO"]:
            c.constraints.remove(k)
        k = c.constraints.new("TRACK_TO")
        k.target = _obj(target)
        k.track_axis, k.up_axis = "TRACK_NEGATIVE_Z", "UP_Y"
        return {"camera": camera, "tracking": target}
    if point is None:
        raise ValueError("give target or point")
    c.rotation_euler = (Vector(point) - c.location).to_track_quat("-Z", "Y").to_euler()
    return _info(c)


def camera_move(camera: str, to_location: list[float], start_frame: int, end_frame: int,
                from_location: list[float] | None = None, easing: str = "EASE_IN_OUT",
                to_rotation_deg: list[float] | None = None) -> dict:
    """Dolly / truck / pedestal / push-in: move the camera between two points over a frame range (optionally also
    rotate it).

    camera: camera object name. to_location: [x, y, z] in metres (world space). from_location: optional
    explicit start pose; omit to continue from wherever the camera is at start_frame. to_rotation_deg:
    optional [tilt, pan, roll] in degrees keyframed at the end (pan = y euler for a camera looking down -Z).
    start_frame/end_frame: keyframe times. easing: EASE_IN_OUT (cinematic default), EASE_IN, EASE_OUT or
    LINEAR (constant speed). Example - slow push-in over 4s at 24fps:
    camera_move(camera="Cam", from_location=[0, -6, 1.5], to_location=[0, -3, 1.2], start_frame=1,
                end_frame=96)"""
    c = _obj(camera)
    if from_location is not None:
        c.location = from_location
    c.keyframe_insert("location", frame=start_frame)
    if to_rotation_deg is not None:
        c.keyframe_insert("rotation_euler", frame=start_frame)
    c.location = to_location
    c.keyframe_insert("location", frame=end_frame)
    if to_rotation_deg is not None:
        c.rotation_euler = _deg(to_rotation_deg)
        c.keyframe_insert("rotation_euler", frame=end_frame)
    _set_interp(c, "BEZIER", easing)
    return {"camera": camera, "frames": [start_frame, end_frame]}


def camera_zoom(camera: str, to_lens: float, start_frame: int, end_frame: int, from_lens: float | None = None,
                easing: str = "EASE_IN_OUT") -> dict:
    """Animate focal length (zoom in/out) between two frames."""
    c = _obj(camera)
    if from_lens is not None:
        c.data.lens = from_lens
    start = c.data.lens
    c.data.keyframe_insert("lens", frame=start_frame)
    c.data.lens = to_lens
    c.data.keyframe_insert("lens", frame=end_frame)
    _set_interp(c.data, "BEZIER", easing)
    return {"camera": camera, "lens": [start, to_lens]}


def camera_orbit(camera: str, center: list[float], radius: float, height: float, start_frame: int, end_frame: int,
                 start_angle_deg: float = 0.0, end_angle_deg: float = 360.0, easing: str = "LINEAR",
                 look_at_height: float = 0.0) -> dict:
    """Orbit the camera around a centre point (turntable shot): `radius` away, `height` above the centre, always
    looking at the centre (raised by look_at_height). Angle 0 = +X side, 90 = +Y, 270 = -Y (front for default text)."""
    cam = _obj(camera)
    pivot = bpy.data.objects.new(f"{camera}_pivot", None)
    pivot.location = Vector(center)
    _link(pivot)
    tgt = bpy.data.objects.new(f"{camera}_target", None)
    tgt.parent = pivot
    tgt.location = (0, 0, look_at_height)
    _link(tgt)
    cam.parent = pivot
    cam.matrix_parent_inverse.identity()
    cam.location = (radius, 0, height)
    for k in [k for k in cam.constraints if k.type == "TRACK_TO"]:
        cam.constraints.remove(k)
    k = cam.constraints.new("TRACK_TO")
    k.target = tgt
    k.track_axis, k.up_axis = "TRACK_NEGATIVE_Z", "UP_Y"
    pivot.rotation_euler = (0, 0, math.radians(start_angle_deg))
    pivot.keyframe_insert("rotation_euler", frame=start_frame, index=2)
    pivot.rotation_euler = (0, 0, math.radians(end_angle_deg))
    pivot.keyframe_insert("rotation_euler", frame=end_frame, index=2)
    _set_interp(pivot, "LINEAR" if easing == "LINEAR" else "BEZIER", None if easing == "LINEAR" else easing)
    return {"camera": camera, "pivot": pivot.name, "frames": [start_frame, end_frame]}


def camera_follow_path(camera: str, points: list[list[float]], start_frame: int, end_frame: int,
                       look_at_object: str | None = None, easing: str = "EASE_IN_OUT") -> dict:
    """Fly the camera along a smooth path through the points (tracking/crane shot), optionally looking at an object."""
    cam = _obj(camera)
    pname = f"{camera}_path"
    add_curve(pname, points, "BEZIER")
    path = _obj(pname)
    path.data.use_path = True
    cam.location = (0, 0, 0)
    for k in [k for k in cam.constraints if k.type == "FOLLOW_PATH"]:
        cam.constraints.remove(k)
    k = cam.constraints.new("FOLLOW_PATH")
    k.target = path
    k.use_fixed_location = True
    k.offset_factor = 0.0
    k.keyframe_insert("offset_factor", frame=start_frame)
    k.offset_factor = 1.0
    k.keyframe_insert("offset_factor", frame=end_frame)
    _set_interp(cam, "BEZIER", easing)
    if look_at_object:
        camera_look_at(camera, target=look_at_object)
    return {"camera": camera, "path": pname, "frames": [start_frame, end_frame]}


def camera_cut(camera: str, frame: int) -> dict:
    """Switch to this camera at a frame (timeline marker bound to the camera), for multi-camera edits."""
    c = _obj(camera)
    sc = _scene()
    m = sc.timeline_markers.new(f"cut_{camera}_{frame}", frame=frame)
    m.camera = c
    if sc.camera is None:
        sc.camera = c
    return {"marker": m.name, "frame": frame}


def camera_shake(camera: str, strength: float = 0.03, speed: float = 8.0) -> dict:
    """Handheld shake: gentle noise on camera location and rotation for a professional float (removes the
    rail-zoom feel of pure keyframed moves). strength: metres/degrees of wobble (0.01 subtle, 0.03
    noticeable). speed: noise evolution rate (2-4 slow drift, 8+ jittery). Example:
    camera_shake(camera="Cam", strength=0.012, speed=3)"""
    add_noise(camera, "location", strength, 100.0 / max(speed, 0.1))
    add_noise(camera, "rotation_euler", strength * 0.2, 100.0 / max(speed, 0.1))
    return {"camera": camera, "strength": strength}


def camera_walk(camera: str, to_location: list[float], start_frame: int, end_frame: int,
                from_location: list[float] | None = None, to_rotation_deg: list[float] | None = None,
                bob_height: float = 0.015, step_rate: float = 1.6, fps: int = 24,
                easing: str = "EASE_IN_OUT") -> dict:
    """First-person WALKING move, not a dolly: translates the camera forward (eye height) over a frame range
    and adds a subtle vertical head bob keyed at step frequency, so foreground passes by at the frame edges
    and the move reads as walking through the scene rather than zooming into it. Use instead of camera_move
    for the approach leg of a photo_to_scene fly-through.

    to_location/from_location: [x, y, z] metres (world). to_rotation_deg: optional [tilt, pan, roll] degrees
    at the end. bob_height: metres of vertical bob per half-step (0 = off; 0.01-0.02 subtle). step_rate:
    steps per second (1.4-1.8 relaxed walk). fps: scene fps, used to place the bob keys. easing: EASE_IN_OUT
    reads as accelerate/decelerate; LINEAR = constant walking speed.
    Example - walk 1.7m forward over 5s at 24fps with a gentle bob:
    camera_walk(camera="Cam", from_location=[0, 0.05, 2.78], to_location=[-0.1, 0.05, 1.1],
                start_frame=1, end_frame=120, bob_height=0.015, step_rate=1.6)"""
    c = _obj(camera)
    base = list(from_location) if from_location is not None else list(c.location)
    c.location = base
    c.keyframe_insert("location", frame=start_frame)
    if to_rotation_deg is not None:
        c.keyframe_insert("rotation_euler", frame=start_frame)
    # head bob: |sin| bounce at 2x step frequency, keyed every quarter-period between the endpoints
    if bob_height > 0:
        duration_s = (end_frame - start_frame) / max(fps, 1)
        half_step = fps / (2 * step_rate)  # frames per bounce peak
        n = int(duration_s * 2 * step_rate)
        for k in range(1, n):
            f = start_frame + k * half_step
            if f >= end_frame:
                break
            t = (f - start_frame) / (end_frame - start_frame)
            p = [base[i] + (to_location[i] - base[i]) * t for i in range(3)]
            p[1] += bob_height * (k % 2)  # bounce peaks on odd half-steps, zero on even
            c.location = p
            c.keyframe_insert("location", frame=round(f))
    c.location = to_location
    c.keyframe_insert("location", frame=end_frame)
    if to_rotation_deg is not None:
        c.rotation_euler = _deg(to_rotation_deg)
        c.keyframe_insert("rotation_euler", frame=end_frame)
    _set_interp(c, "BEZIER", easing)
    return {"camera": camera, "frames": [start_frame, end_frame], "bob_height": bob_height,
            "step_rate": step_rate}


def photo_path_check(camera: str, frames: list[int], photo_half_size: list[float], margin: float = 1.2,
                     seam_window: list[float] | None = None) -> dict:
    """EXACT camera-path safety check for a photo_to_scene build: projects the photo's edge lines (where the
    mirror-fold margin begins) into the camera view at the given frames using Blender's own matrices - no
    frustum approximations. For each frame reports where each fold line falls in the frame (0-1, None if
    out of frame) and whether the pose is safe: a fold inside the seam_window (default [0.08, 0.9], i.e.
    anywhere except a sliver at the very frame edge) would show mirrored / doubled content, and a view past
    any margin-extended plane edge OR CORNER shows a hole. Calibrated on rendered ground truth: a fold 18%
    in from the edge over detailed content (trees) read as an obvious mirrored blob, so near-edge folds are
    only tolerated in the outer 8% of the frame. Check move endpoint frames after planning a path; tighten
    poses that come back unsafe, then confirm with validate_frames probe renders."""
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector
    cam = _obj(camera)
    sc = _scene()
    hw, hh = photo_half_size
    window = seam_window or [0.08, 0.9]
    out = {}
    for f in frames:
        sc.frame_set(int(f))
        edges = {
            "left": [(-hw, -hh), (-hw, 0), (-hw, hh)],
            "right": [(hw, -hh), (hw, 0), (hw, hh)],
            "bottom": [(-hw, -hh), (0, -hh), (hw, -hh)],
            "top": [(-hw, hh), (0, hh), (hw, hh)],
        }
        info = {}
        hole = False
        for side, pts in edges.items():
            ndc = [world_to_camera_view(sc, cam, Vector((x, y, 0.0))) for x, y in pts]
            inside = [p for p in ndc if p.z > 0 and -0.05 <= (p.x if side in ("left", "right") else p.y) <= 1.05]
            if side in ("left", "right"):
                pos = [round(float(p.x), 3) for p in ndc if p.z > 0]
                inview = [p for p in pos if 0.0 <= p <= 1.0]
                info[side] = inview[0] if inview else None
            else:
                pos = [round(float(p.y), 3) for p in ndc if p.z > 0]
                inview = [p for p in pos if 0.0 <= p <= 1.0]
                info[side] = inview[0] if inview else None
            # hole: the margin edge (photo edge * margin) behind or inside the view means past the plane
            if side in ("left", "right"):
                xedge = hw * margin if side == "right" else -hw * margin
                pe = world_to_camera_view(sc, cam, Vector((xedge, 0, 0.0)))
                if pe.z <= 0 or 0.0 < float(pe.x) < 1.0:
                    hole = True
            else:
                yedge = hh * margin if side == "top" else -hh * margin
                pe = world_to_camera_view(sc, cam, Vector((0, yedge, 0.0)))
                if pe.z <= 0 or 0.0 < float(pe.y) < 1.0:
                    hole = True
        # corners: edge midpoints can stay out of view while a yawed/panned camera sees past a corner
        for cx in (-hw * margin, hw * margin):
            for cy in (-hh * margin, hh * margin):
                pc = world_to_camera_view(sc, cam, Vector((cx, cy, 0.0)))
                if pc.z <= 0 or (0.0 < float(pc.x) < 1.0 and 0.0 < float(pc.y) < 1.0):
                    hole = True
        folds = {s: p for s, p in info.items() if p is not None and window[0] < p < window[1]}
        out[str(f)] = {**info, "hole": hole, "unsafe_folds": folds,
                       "safe": not hole and not folds}
    return out


# ----------------------------------------------------------------------------- render

def _set_engine(engine):
    """Set the render engine by trying the ids each Blender version uses (the enum list is dynamic)."""
    want = {"EEVEE": ["BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"], "CYCLES": ["CYCLES"],
            "WORKBENCH": ["BLENDER_WORKBENCH"]}.get(engine.upper())
    if not want:
        raise ValueError("engine must be EEVEE, CYCLES or WORKBENCH")
    for w in want:
        try:
            _scene().render.engine = w
            return w
        except TypeError:
            continue
    raise ValueError(f"{engine} is not available in this Blender build")


def render_settings(engine: str = "CYCLES", samples: int = 32, denoise: bool = True, transparent: bool = False,
                    motion_blur: bool = False, max_bounces: int = 0) -> dict:
    """Configure rendering. engine: EEVEE (fast, needs a GPU/OpenGL), CYCLES (CPU path tracer, works headless
    anywhere), WORKBENCH (instant flat previews). samples = quality."""
    sc = _scene()
    _set_engine(engine)
    sc.render.film_transparent = transparent
    sc.render.use_motion_blur = motion_blur
    if engine.upper() == "CYCLES":
        sc.cycles.samples = samples
        sc.cycles.device = "CPU"
        sc.cycles.use_denoising = denoise
        if max_bounces:
            sc.cycles.max_bounces = max_bounces
    elif engine.upper() == "EEVEE":
        try:
            sc.eevee.taa_render_samples = samples
        except AttributeError:
            pass
    return {"engine": sc.render.engine, "samples": samples}


def set_atmosphere(mode: str = "mist", color: list[float] | None = None, start: float = 25.0,
                   depth: float = 90.0, mix: float = 1.0, density: float = 0.0015) -> dict:
    """Aerial perspective: distant objects fade toward a haze colour - the single biggest cinematic cue
    a flat CG landscape misses. mode "mist": the render's Mist pass mixed toward `color` in the
    compositor - free at render time, haze grows with TRUE camera distance (start/depth in metres from
    the camera; objects past start+depth are fully hazed at mix=1). mode "volume": a Principled Volume
    cube around the scene at `density` - real volumetric light shafts, but noisy/expensive on CPU
    (raise samples). Call AFTER render_settings; renders go through the compositor from then on."""
    sc = _scene()
    hz = (color or [0.30, 0.40, 0.50])[:3]
    if mode == "volume":
        me = bpy.data.meshes.get("AtmosphereCubeMesh")
        if me is None:
            bpy.ops.mesh.primitive_cube_add(size=2.0)
            me = bpy.context.active_object.data
            me.name = "AtmosphereCubeMesh"
            bpy.data.objects.remove(bpy.context.active_object, do_unlink=True)
        o = bpy.data.objects.get("Atmosphere") or bpy.data.objects.new("Atmosphere", me)
        if o.name not in _scene().collection.objects:
            _scene().collection.objects.link(o)
        cam = sc.camera
        cx, cy = (cam.location.x, cam.location.y) if cam else (0.0, 0.0)
        o.location = (cx, cy + 60.0, 30.0)
        o.scale = (250.0, 250.0, 80.0)
        m = bpy.data.materials.get("Atmosphere_Mat") or bpy.data.materials.new("Atmosphere_Mat")
        m.use_nodes = True
        nt = m.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        vol = nt.nodes.new("ShaderNodeVolumePrincipled")
        vol.inputs["Density"].default_value = density
        vol.inputs["Color"].default_value = (*hz, 1.0)
        vol.inputs["Anisotropy"].default_value = 0.3
        nt.links.new(vol.outputs["Volume"], out.inputs["Volume"])
        me.materials.clear()
        me.materials.append(m)
        return {"mode": "volume", "density": density}
    # mist: real per-pixel camera distance, composited toward the haze colour
    w = sc.world
    if w is None:
        raise ValueError("set_atmosphere: the scene needs a world (add_sky first)")
    w.mist_settings.use_mist = True
    w.mist_settings.start = start
    w.mist_settings.depth = depth
    if sc.camera:
        sc.camera.data.show_mist = True
    for vl in sc.view_layers:
        vl.use_pass_mist = True
    # Blender 5.x: the scene compositor is a compositing_node_group with interface sockets
    ng = sc.compositing_node_group
    if ng is None:
        ng = bpy.data.node_groups.new("AtmosphereCompositor", "CompositorNodeTree")
        ng.interface.new_socket(name="Image", in_out="INPUT", socket_type="NodeSocketColor")
        ng.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        sc.compositing_node_group = ng
    nt = ng
    nt.nodes.clear()
    rl = nt.nodes.new("CompositorNodeRLayers")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.15
    ramp.color_ramp.elements[1].position = 0.85
    mx = nt.nodes.new("ShaderNodeMixRGB")
    mx.blend_type = "MIX"
    mx.inputs[2].default_value = (*hz, 1.0)
    out = nt.nodes.new("NodeGroupOutput")
    nt.links.new(rl.outputs["Mist"], ramp.inputs[0])
    nt.links.new(ramp.outputs[0], mx.inputs[0])
    nt.links.new(rl.outputs["Image"], mx.inputs[1])
    nt.links.new(mx.outputs[0], out.inputs["Image"])
    if mix < 1.0:  # cap the haze strength: distant detail never fully dissolves
        ramp.color_ramp.elements[1].color = (mix, mix, mix, 1.0)
    return {"mode": "mist", "start": start, "depth": depth, "mix": mix}


def render_frame(path: str, frame: int | None = None, engine: str | None = None, samples: int | None = None) -> dict:
    """Render one still image (png, or jpg by extension). path: output file. frame: scene frame to render
    (omit = current). engine/samples: override for this render. HEADLESS ENGINE RULE: only CYCLES (CPU) is safe without a GPU -
    both EEVEE and BLENDER_WORKBENCH need an OpenGL context and CRASH the Blender process on GPU-less
    machines (CI runners included); a crash kills the bridge and loses scene state, so never probe-render
    with them unless you know a GPU/GL context exists. Use it for probe stills before committing to render_animation, or call
    validate_frames to probe + artifact-check in one go."""
    sc = _scene()
    if engine:
        render_settings(engine, samples or 16)
    elif samples and sc.render.engine == "CYCLES":
        sc.cycles.samples = samples
    if sc.camera is None:
        raise ValueError("no camera: add_camera first")
    if frame is not None:
        sc.frame_set(frame)
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ext = os.path.splitext(path)[1].lower()
    ims = sc.render.image_settings
    ims.media_type = "IMAGE"
    ims.file_format = "JPEG" if ext in (".jpg", ".jpeg") else "PNG"
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    return {"rendered": path}


def render_animation(path: str, frame_start: int | None = None, frame_end: int | None = None,
                     engine: str | None = None, samples: int | None = None, quality: str = "MEDIUM") -> dict:
    """Render the frame range to an H.264 .mp4 (quality: LOWEST, LOW, MEDIUM, HIGH, PERC_LOSSLESS). Cycles can take
    a long time; use WORKBENCH or low samples for previews. path: output .mp4. frame_start/frame_end: render
    a sub-range (chunks concatenate cleanly with ffmpeg -f concat -c copy). For camera paths over a
    photo_to_scene build, prefer photo_flythrough, which validates probes before rendering and spot-checks
    the encoded mp4 after; or run validate_frames on keyframes first yourself."""
    sc = _scene()
    if engine:
        render_settings(engine, samples or 16)
    elif samples and sc.render.engine == "CYCLES":
        sc.cycles.samples = samples
    if sc.camera is None and not sc.timeline_markers:
        raise ValueError("no camera: add_camera first")
    if frame_start is not None:
        sc.frame_start = frame_start
    if frame_end is not None:
        sc.frame_end = frame_end
    path = os.path.abspath(path)
    base = os.path.splitext(path)[0]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    r = sc.render
    r.image_settings.media_type = "VIDEO"
    r.image_settings.file_format = "FFMPEG"
    r.ffmpeg.format = "MPEG4"
    r.ffmpeg.codec = "H264"
    r.ffmpeg.constant_rate_factor = quality
    r.ffmpeg.audio_codec = "NONE"
    r.use_file_extension = True
    r.filepath = base
    for stale in glob.glob(base + "*.mp4"):
        os.remove(stale)
    bpy.ops.render.render(animation=True)
    found = sorted(glob.glob(base + "*.mp4"))
    if not found:
        raise RuntimeError("render produced no mp4")
    if found[0] != path:
        shutil.move(found[0], path)
    return {"rendered": path, "frames": sc.frame_end - sc.frame_start + 1, "fps": r.fps}


# ----------------------------------------------------------------------------- photo to 2.5D scene

def photo_to_scene(image_path: str, depth_path: str, name: str = "Photo", grid: int = 160,
                   depth_scale: float = 0.28, plane_height: float = 2.0, margin: float = 1.12,
                   lens: float = 50.0) -> dict:
    """Turn a still photo + depth map (from the estimate_depth tool) into a parallax scene: a subdivided plane
    textured with the photo, vertices pulled toward the camera by depth. Add camera_move/camera_orbit for a
    cinematic fly-through, or use the photo_flythrough host tool which does everything including QA.

    grid: mesh resolution across the width (160-240 is plenty; vertex count grows quadratically).
    depth_scale: max displacement toward the camera, relative to plane_height (0.3 subtle, 0.5 strong
    parallax; higher starts to tear geometry at depth edges). plane_height: world height of the photo in
    metres (camera distance derives from it and lens). margin: plane enlargement factor beyond the frame
    (1.1 covers gentle moves, 2.0+ covers aggressive push/pan; the extra band MIRROR-folds the photo's edge
    content so it reads naturally instead of streaking). lens: mm, 50 = natural.
    The result includes camera_envelope: the safe camera-movement limits for this scene (prevention layer;
    see README). Keep poses inside it and the margin fold never enters the central frame."""
    import numpy as np
    img = bpy.data.images.load(os.path.abspath(image_path))
    dep = bpy.data.images.load(os.path.abspath(depth_path))
    iw, ih = img.size
    dw, dh = dep.size
    aspect = iw / ih
    dpix = np.array(dep.pixels[:], dtype=np.float32).reshape(dh, dw, 4)[::-1, :, 0]  # top-down, gray

    W = grid
    H = max(2, round(grid * ih / iw))
    # photo maps 1:1 onto the central plane_height x (plane_height*aspect) region; the margin bands around it
    # MIRROR the edge content (a mirrored slice of cottage wall, trees or water reads naturally, where a smeared
    # clamp looks like streaks), absorbing big camera moves without black edges
    h0 = plane_height
    w0 = h0 * aspect
    h = h0 * margin
    w = w0 * margin

    def fold(t: float) -> float:
        if t < 0.0:
            return -t
        if t > 1.0:
            return 2.0 - t
        return t

    xs = np.linspace(-w / 2, w / 2, W + 1)
    ys = np.linspace(-h / 2, h / 2, H + 1)
    verts, uvs = [], []
    for j, y in enumerate(ys):
        v = fold((y + h0 / 2) / h0)
        fy = (1 - v) * (dh - 1)
        y0, y1 = int(fy), min(int(fy) + 1, dh - 1)
        ty = fy - y0
        for i, x in enumerate(xs):
            u = fold((x + w0 / 2) / w0)
            fx = u * (dw - 1)
            x0, x1 = int(fx), min(int(fx) + 1, dw - 1)
            tx = fx - x0
            d = (dpix[y0, x0] * (1 - tx) * (1 - ty) + dpix[y0, x1] * tx * (1 - ty) +
                 dpix[y1, x0] * (1 - tx) * ty + dpix[y1, x1] * tx * ty)
            verts.append((x, y, float(d) * depth_scale * plane_height))
            uvs.append((u, v))
    faces = []
    for j in range(H):
        for i in range(W):
            a = j * (W + 1) + i
            faces.append((a, a + 1, a + W + 2, a + W + 1))
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    uv = me.uv_layers.new(name="UVMap")
    for poly in me.polygons:
        for li in poly.loop_indices:
            uv.data[li].uv = uvs[me.loops[li].vertex_index]
    o = bpy.data.objects.new(name, me)
    _link(o)

    mat = bpy.data.materials.new(name + "_Mat")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    nt.links.new(tex.outputs["Color"], em.inputs["Color"])
    nt.links.new(em.outputs[0], out.inputs["Surface"])
    me.materials.append(mat)

    sc = _scene()
    sc.render.resolution_x = round(480 * aspect)
    sc.render.resolution_y = 480
    cam = bpy.data.cameras.new(name + "_Cam")
    cam.lens = lens
    cam.sensor_width = 36.0
    cam.sensor_fit = "VERTICAL" if aspect < 1 else "HORIZONTAL"
    co = bpy.data.objects.new(name + "_Cam", cam)
    d = plane_height * lens / 36.0
    co.location = (0, 0, d)
    _link(co)
    sc.camera = co
    return {"mesh": o.name, "camera": co.name, "vertices": len(verts), "faces": len(faces),
            "camera_distance": round(d, 3), "plane": [round(w, 3), round(h, 3)],
            "photo_region": [round(w0, 3), round(h0, 3)], "photo_aspect": round(aspect, 4),
            "resolution": [sc.render.resolution_x, sc.render.resolution_y],
            "margin": margin, "depth_scale": depth_scale, "plane_height": plane_height, "lens": lens,
            "note": "camera fills the photo exactly; small camera_move / camera_orbit give parallax"}


# ----------------------------------------------------------------------------- introspection and escape hatch

def bpy_describe(path: str) -> dict:
    """Describe a Blender API object by dotted path, e.g. 'bpy.types.Camera', 'bpy.types.SubsurfModifier',
    'bpy.ops.mesh' (lists operators). Returns properties with types and docs, to reach any option."""
    parts = path.split(".")
    if parts[0] != "bpy":
        raise ValueError("path must start with bpy")
    obj = bpy
    for p in parts[1:]:
        obj = getattr(obj, p)
    if hasattr(obj, "bl_rna"):
        return {"path": path, "doc": obj.bl_rna.description,
                "properties": {p.identifier: {"type": p.type, "doc": p.description,
                                              **({"enum": [e.identifier for e in p.enum_items]}
                                                 if p.type == "ENUM" else {})}
                               for p in obj.bl_rna.properties if p.identifier != "rna_type"}}
    if parts[1:2] == ["ops"]:
        return {"path": path, "operators": sorted(n for n in dir(obj) if not n.startswith("_"))}
    return {"path": path, "members": sorted(n for n in dir(obj) if not n.startswith("_"))[:300]}


def bpy_search(query: str, limit: int = 40) -> list:
    """Search Blender data types and operators by name (e.g. 'bevel', 'armature', 'particle')."""
    q = query.lower()
    hits = [f"bpy.types.{n}" for n in dir(bpy.types) if q in n.lower()]
    for cat in dir(bpy.ops):
        if cat.startswith("_"):
            continue
        for op in dir(getattr(bpy.ops, cat)):
            if q in op.lower():
                hits.append(f"bpy.ops.{cat}.{op}")
    return hits[:limit]


def exec_python(code: str) -> dict:
    """Run arbitrary Python inside Blender (bpy, math, Vector, Euler available). Assign to `result` to return a value.
    The escape hatch for anything the other tools do not cover. Runs with the full authority of the Blender process."""
    import json
    ns = {"bpy": bpy, "math": math, "Vector": Vector, "Euler": Euler, "result": None}
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        exec(compile(code, "<exec_python>", "exec"), ns)
    res = ns["result"]
    try:
        json.dumps(res)
    except TypeError:
        res = repr(res)
    return {"stdout": buf.getvalue()[-4000:], "result": res}


def blender_version() -> dict:
    """Blender version and available render engines."""
    engines = []
    cur = _scene().render.engine
    for e in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "CYCLES", "BLENDER_WORKBENCH"):
        try:
            _scene().render.engine = e
            engines.append(e)
        except TypeError:
            pass
    _scene().render.engine = cur
    return {"version": bpy.app.version_string, "engines": engines,
            "note": "EEVEE needs a GPU/OpenGL; headless servers should use CYCLES or WORKBENCH"}


# ----------------------------------------------------------------------------- scene builders (real 3D sets)

def _tex_material(name, image_path=None, base_color=None, roughness=0.8, tex_scale=4.0, bump=0.0,
                  noise_wave=0.0, noise_scale: float = 2.5, coord="Generated", mute: float = 0.0,
                  tint=None, value: float = 1.0):
    """Principled material with an optional image texture (Mapping-scaled) and bump. coord: 'Generated'
    (0-1 over the object's bbox - right for terrain/water) or 'Object' (local metres, undistorted by
    object scale - right for buildings and parts). mute: 0-1 desaturates/darkens the texture toward a
    muted natural palette (bright autumn ground reads garish at 0). NOTE: with image_path the TEXTURE
    owns Base Color - base_color is ignored. mute only darkens; to lighten a dark texture use value
    (>1 brightens the HueSat Value channel), e.g. dark gravel texture + value 1.6 for sunlit paths."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = roughness
    if base_color is not None:
        bsdf.inputs["Base Color"].default_value = (*base_color[:3], 1.0)
    tex = None
    if image_path:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(os.path.abspath(image_path))
        if coord == "Object":
            # box projection: sample the image along the dominant axis per face, otherwise every
            # side face reads as one-axis stripes (flat projection uses only X/Y of the 3D coords)
            tex.projection = "BOX"
            tex.projection_blend = 0.15
        mapn = nt.nodes.new("ShaderNodeMapping")
        coord = nt.nodes.new("ShaderNodeTexCoord")
        mapn.inputs["Scale"].default_value = (tex_scale, tex_scale, tex_scale)
        nt.links.new(coord.outputs["Object" if coord == "Object" else "Generated"], mapn.inputs["Vector"])
        nt.links.new(mapn.outputs["Vector"], tex.inputs["Vector"])
        src = tex.outputs["Color"]
        if mute > 0.0 or value != 1.0:
            hs = nt.nodes.new("ShaderNodeHueSaturation")
            hs.inputs["Saturation"].default_value = max(0.05, 1.0 - mute)
            hs.inputs["Value"].default_value = max(0.3, 1.0 - mute * 0.5) * value
            nt.links.new(src, hs.inputs["Color"])
            src = hs.outputs["Color"]
        if tint is not None:  # multiply the texture toward a colour: keeps detail, kills pale washout
            try:
                mixn = nt.nodes.new("ShaderNodeMix")
                mixn.data_type = 'RGBA'
                mixn.blend_type = 'MULTIPLY'
                mixn.inputs["Factor"].default_value = 1.0
                mixn.inputs["B"].default_value = (*tint[:3], 1.0)
                nt.links.new(src, mixn.inputs["A"])
                src = mixn.outputs["Result"]
            except Exception:
                mixn = nt.nodes.new("ShaderNodeMixRGB")
                mixn.blend_type = 'MULTIPLY'
                mixn.inputs["Fac"].default_value = 1.0
                mixn.inputs["Color2"].default_value = (*tint[:3], 1.0)
                nt.links.new(src, mixn.inputs["Color1"])
                src = mixn.outputs["Color"]
        nt.links.new(src, bsdf.inputs["Base Color"])
    if noise_wave > 0.0:
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = noise_scale  # 2.5 = soft lumps; 10-15 = leaf grain
        noise.inputs["Detail"].default_value = 2.0
        bn = nt.nodes.new("ShaderNodeBump")
        bn.inputs["Strength"].default_value = noise_wave
        bn.inputs["Distance"].default_value = 0.1
        nt.links.new(noise.outputs["Fac"], bn.inputs["Height"])
        nt.links.new(bn.outputs["Normal"], bsdf.inputs["Normal"])
    elif bump > 0.0 and tex is not None:
        bn = nt.nodes.new("ShaderNodeBump")
        bn.inputs["Strength"].default_value = bump
        nt.links.new(tex.outputs["Color"], bn.inputs["Height"])
        nt.links.new(bn.outputs["Normal"], bsdf.inputs["Normal"])
    return m


def set_hdri_world(image_path: str, strength: float = 1.0, rotation_deg: float = 0.0, name: str = "World",
                   saturation: float = 1.0, value: float = 1.0) -> dict:
    """Set the world sky to an equirectangular HDRI (e.g. a Poly Haven CC0 .hdr downloaded beforehand).
    This is the realism baseline for outdoor scenes: image-based lighting, real sky colour and reflections.
    image_path: local .hdr/.exr file. strength: light energy multiplier (0.7-1.2 overcast). rotation_deg:
    spins the sky around Z to place the sun/clouds where the shot needs them. saturation/value: grade the
    sky (and the light it casts) - many stock HDRIs are over-saturated and dramatic for a soft cinematic
    still; saturation ~0.4-0.6 with value ~1.05 pulls them toward a pale, hazy reference sky."""
    sc = _scene()
    w = bpy.data.worlds.get(name) or bpy.data.worlds.new(name)
    w.use_nodes = True
    sc.world = w
    nt = w.node_tree
    nt.nodes.clear()
    outn = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = strength
    env = nt.nodes.new("ShaderNodeTexEnvironment")
    env.image = bpy.data.images.load(os.path.abspath(image_path))
    if rotation_deg:
        mapping = nt.nodes.new("ShaderNodeMapping")
        coord = nt.nodes.new("ShaderNodeTexCoord")
        mapping.inputs["Rotation"].default_value[2] = math.radians(rotation_deg)
        nt.links.new(coord.outputs["Generated"], mapping.inputs["Vector"])
        nt.links.new(mapping.outputs["Vector"], env.inputs["Vector"])
    src = env.outputs["Color"]
    if saturation != 1.0 or value != 1.0:
        hue = nt.nodes.new("ShaderNodeHueSaturation")
        hue.inputs["Saturation"].default_value = saturation
        hue.inputs["Value"].default_value = value
        nt.links.new(src, hue.inputs["Color"])
        src = hue.outputs["Color"]
    nt.links.new(src, bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], outn.inputs["Surface"])
    return {"world": w.name, "hdri": os.path.basename(image_path), "strength": strength,
            "saturation": saturation, "value": value}


_MTREE_GEN_SCRIPT = r'''
import bpy, sys
import addon_utils
argv = sys.argv[sys.argv.index("--") + 1:]
out_blend, seed, target = argv[0], int(argv[1]), int(argv[2])
addon_utils.enable("bl_ext.blender_org.modular_tree")
bpy.ops.mtree.quick_generate(seed=seed)
tree = next(o for o in bpy.context.scene.objects if o.name.startswith("Tree"))
# the GN leaf-scatter modifier misbehaves headless (camera input unset) and is the OOM source - remove
# it, but KEEP the leaf-cluster template mesh: the caller scatters copies of it as the canopy.
mod = next((m for m in tree.modifiers if m.type == "NODES"), None)
if mod is not None:
    tree.modifiers.remove(mod)
leaf = next((o for o in bpy.context.scene.objects if o.name.startswith("Leaf")), None)
if leaf is not None:
    leaf.name = "MtreeLeafTpl"
green = bpy.data.materials.new("MtreeLeaf")
green.diffuse_color = (0.09, 0.18, 0.05, 1.0)
if leaf is not None and len(leaf.data.materials) == 0:
    leaf.data.materials.append(green)
bark = bpy.data.materials.new("MtreeBark")
bark.diffuse_color = (0.30, 0.20, 0.12, 1.0)
if len(tree.data.materials) == 0:
    tree.data.materials.append(bark)
v = len(tree.data.vertices)
if v > target > 0:
    dec = tree.modifiers.new("Dec", "DECIMATE")
    dec.ratio = max(0.02, target / v)
    bpy.context.view_layer.objects.active = tree
    bpy.ops.object.modifier_apply(modifier="Dec")
for o in list(bpy.context.scene.objects):
    if o is not tree and o.name != "MtreeLeafTpl":
        bpy.data.objects.remove(o)
tree.name = "MtreeTemplate"
bpy.ops.wm.save_as_mainfile(filepath=out_blend)
'''


def _mtree_template(seed: int, target_verts: int = 8000, attempts: int = 3):
    """Bake one Modular Tree (Mtree extension) TRUNK to a static mesh in a THROWAWAY Blender process -
    quick_generate is memory-spiky headless and OOM-killed ~40% of probe runs, so it must never run inside
    the live scene process - then cache the .blend and append the baked object. Mtree's GN leaf billboards
    are dropped in the bake (they misbehave headless and cause the memory spike); _attach_canopy grows
    procedural foliage on the real branch structure instead. Returns None on failure (caller falls back
    to the skin/pine engines)."""
    import subprocess, tempfile
    cache_dir = os.path.join(tempfile.gettempdir(), "blender_mcp_tree_cache")
    os.makedirs(cache_dir, exist_ok=True)
    blend = os.path.join(cache_dir, f"mtree_s{seed}_t{target_verts}_v2.blend")
    if not os.path.exists(blend):
        script = os.path.join(cache_dir, "_mtree_gen.py")
        with open(script, "w") as f:
            f.write(_MTREE_GEN_SCRIPT)
        ok = False
        for _ in range(attempts):
            try:
                r = subprocess.run([bpy.app.binary_path, "-b", "--factory-startup", "-noaudio",
                                    "--python", script, "--", blend, str(seed),
                                    str(target_verts)], capture_output=True, timeout=300)
            except Exception:
                continue
            if r.returncode == 0 and os.path.exists(blend):
                ok = True
                break
        if not ok:
            return None
    with bpy.data.libraries.load(blend) as (src, dst):
        dst.objects = ["MtreeTemplate", "MtreeLeafTpl"]
    tpl = dst.objects[0]
    tpl.name = f"MtreeTemplate_s{seed}"
    _scene().collection.objects.link(tpl)
    leaf = dst.objects[1] if dst.objects[1] else None
    if leaf is not None:
        leaf.name = f"MtreeLeafTpl_s{seed}"
        _scene().collection.objects.link(leaf)
        leaf.hide_render = True
        leaf.hide_viewport = True
    return tpl, leaf


def _prim_mesh_once(kind: str, mesh_name: str, subdivisions: int = 2, vertices: int = 8):
    """Create a primitive's MESH once and share it: bpy.ops.mesh.primitive_*_add gets slower with every
    object already in the scene (depsgraph updates per op), so hundreds of reeds/flowers/blobs must be
    linked-duplicate OBJECTS (bpy.data.objects.new is O(1)), never hundreds of operator calls."""
    me = bpy.data.meshes.get(mesh_name)
    if me:
        return me
    if kind == "ico":
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=subdivisions, radius=1.0)
    else:  # cone: unit radius, depth 2 (scale [r, r, h/2] -> radius r, height h)
        bpy.ops.mesh.primitive_cone_add(vertices=vertices, radius1=1.0, radius2=0.0, depth=2.0)
    o = bpy.context.active_object
    me = o.data
    me.name = mesh_name
    bpy.data.objects.remove(o, do_unlink=True)
    return me


def _leaf_card_material(name, image_path):
    """Alpha-carded leaf material: a leaf-cluster sprite (RGBA) on Principled with its alpha driving the
    surface alpha, dithered so cards cut out correctly in Cycles."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = 0.7
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(os.path.abspath(image_path))
    hs = nt.nodes.new("ShaderNodeHueSaturation")
    hs.inputs["Saturation"].default_value = 0.72  # mute: raw sprite greens read garish under an overcast sky
    hs.inputs["Value"].default_value = 0.88
    nt.links.new(tex.outputs["Color"], hs.inputs["Color"])
    nt.links.new(hs.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    for attr, val in (("surface_render_method", "DITHERED"), ("blend_method", "CLIP")):
        try:
            setattr(m, attr, val)
            break
        except Exception:
            continue
    return m


def _unit_quad_mesh(name):
    me = bpy.data.meshes.get(name)
    if me:
        return me
    me = bpy.data.meshes.new(name)
    me.from_pydata([(-0.5, 0, -0.5), (0.5, 0, -0.5), (0.5, 0, 0.5), (-0.5, 0, 0.5)], [], [(0, 1, 2, 3)])
    uv = me.uv_layers.new(name="UVMap")
    for i, co in enumerate([(0, 0), (1, 0), (1, 1), (0, 1)]):
        uv.data[i].uv = co
    me.update()
    return me


def _attach_canopy(mesh_obj, parent, name: str, seed: int, max_blobs: int = 60, leaf_color=None,
                   leaf_tpl=None, leaf_image: str = "", cards_image: str = "", tip_share: float = 0.5):
    """Procedural canopy on a bare branchy trunk: anchors are a seeded random subset of upper-branch
    verts (clusters land where branch verts concentrate - the tips). Foliage per anchor, parented to
    `parent` (mesh space = parent-local space): alpha leaf-cards when leaf_image is given (a leaf-cluster
    sprite - the realistic route), else linked copies of leaf_tpl's mesh, else jittered ico blobs.
    Deterministic per seed."""
    import random
    rnd = random.Random(seed)
    verts = [v.co.copy() for v in mesh_obj.data.vertices]
    if not verts:
        return []
    zs = [v.z for v in verts]
    zmin, zmax = min(zs), max(zs)
    thr = zmin + (zmax - zmin) * 0.25  # start low: a canopy that begins high leaves a bare pole
    cands = [v for v in verts if v.z > thr]
    span_z = zmax - zmin
    cx = sum(v.x for v in cands) / len(cands) if cands else 0.0
    cy = sum(v.y for v in cands) / len(cands) if cands else 0.0
    # crown minimums follow real proportions: a mature crown is ~40% as WIDE as the tree is tall -
    # a narrow crown on a tall trunk is the lollipop tell no amount of blob overlap can hide
    rx = max(max((abs(v.x - cx) for v in cands), default=0.0), span_z * 0.38, 0.4)
    ry = max(max((abs(v.y - cy) for v in cands), default=0.0), span_z * 0.38, 0.4)
    rz = max(span_z * 0.30, 0.3)
    crown_r = (rx + ry) * 0.5
    spread = crown_r * 0.45  # foliage unit scales with the CROWN, not the bare tree height
    cands.sort(key=lambda v: -(v.x * v.x + v.y * v.y))  # crown rim first: kills the bare-pole look
    outer = cands[: max(max_blobs * 2, len(cands) // 3)]
    rnd.shuffle(outer)
    anchors = outer[: int(max_blobs * tip_share)]  # branch-tip anchors follow the skeleton - but they
    # CLUMP at a few tips, and clumped foliage reads as a grape bunch; lower tip_share for distant trees
    if cands:  # other half fills the crown ellipsoid shell: no bare pole, no gaps between puffs
        cz = zmin + span_z * 0.60
        while len(anchors) < max_blobs:
            u = rnd.uniform(0.0, 6.283)
            vv = rnd.uniform(-0.60, 1.0)  # bias the crown top, but the skirt reaches down the trunk
            s2 = math.sqrt(max(0.0, 1.0 - vv * vv))
            rr = rnd.uniform(0.55, 0.95)
            anchors.append(Vector((cx + rx * rr * s2 * math.cos(u),
                                   cy + ry * rr * s2 * math.sin(u),
                                   cz + rz * rr * vv)))
    made = []
    if leaf_image:
        quad = _unit_quad_mesh("LeafCardQuad")
        mat = _leaf_card_material(f"{name}_LeafMat", leaf_image)
        for i, a in enumerate(anchors):
            d = bpy.data.objects.new(f"{name}_Canopy{i}", quad)
            _scene().collection.objects.link(d)
            d.parent = parent
            d.location = (a.x, a.y, a.z)
            d.rotation_euler = (rnd.uniform(0, 6.283), rnd.uniform(0, 6.283), rnd.uniform(0, 6.283))
            s = crown_r * rnd.uniform(0.30, 0.48)  # large enough that neighbouring cards merge
            d.scale = (s, s, s)
            if len(d.data.materials) == 0 and len(d.data.polygons) > 0:
                d.data.materials.append(mat)
            made.append(d.name)
        return made
    if leaf_tpl is not None:
        lb = [leaf_tpl.matrix_world @ Vector(c) for c in leaf_tpl.bound_box]
        ldim = max((max(v[i] for v in lb) - min(v[i] for v in lb)) for i in range(3)) or 1.0
        base_scale = (zmax - zmin) * 0.09 / ldim  # small clusters that merge into one crown
        for i, a in enumerate(anchors):
            d = bpy.data.objects.new(f"{name}_Canopy{i}", leaf_tpl.data)
            _scene().collection.objects.link(d)
            d.parent = parent
            d.location = (a.x, a.y, a.z)
            d.rotation_euler = (rnd.uniform(0, 6.283), rnd.uniform(0, 6.283), rnd.uniform(0, 6.283))
            s = base_scale * rnd.uniform(0.8, 1.4)
            d.scale = (s, s, s)
            made.append(d.name)
        return made
    foliage = _tex_material(f"{name}_Foliage", None, leaf_color or [0.02, 0.045, 0.018],
                            roughness=1.0, noise_wave=0.6, noise_scale=12.0)  # fine grain: smooth
    # spheres with soft lumps read as clay; fine surface grain reads as foliage mass at range
    _fbsdf = foliage.node_tree.nodes.get("Principled BSDF")  # emission lift: a smooth sphere in sun
    _fbase = (leaf_color or [0.02, 0.045, 0.018])[:3]  # shows a full light->dark gradient, and that
    _fbsdf.inputs["Emission Color"].default_value = (*_fbase, 1.0)  # per-ball gradient is what makes
    _fbsdf.inputs["Emission Strength"].default_value = 0.5  # intersecting blobs read as a grape bunch
    if leaf_color is None:  # distant canopy mass: per-blob value/hue variation, not one flat green
        nt = foliage.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        oi = nt.nodes.new("ShaderNodeObjectInfo")
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = (0.018, 0.042, 0.015, 1.0)  # narrow band: strong per-blob
        ramp.color_ramp.elements[1].color = (0.048, 0.085, 0.032, 1.0)  # value contrast = polka-dot crown
        nt.links.new(oi.outputs["Random"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    ico = _prim_mesh_once("ico", "CanopyBlobMesh", subdivisions=3)
    if not ico.get("lumpy"):  # displace the SHARED mesh once with smooth noise: perfect ico spheres
        for v in ico.vertices:  # read as balls at any distance; lumps break the silhouette
            f = 1.0 + 0.20 * math.sin(v.co.x * 3.1 + 1.7) * math.sin(v.co.y * 2.3 + 0.4) * math.sin(v.co.z * 2.7 + 3.1)
            f += 0.07 * math.sin(v.co.x * 9.7 + 0.3) * math.sin(v.co.y * 8.3 + 2.1) * math.sin(v.co.z * 10.9 + 1.2)
            # second octave: low-freq lumps alone still read as big smooth bumps up close
            v.co.x *= f
            v.co.y *= f
            v.co.z *= f
        ico["lumpy"] = True
    for p in ico.polygons:
        p.use_smooth = True
    if not ico.materials:
        ico.materials.append(foliage)
    for i, a in enumerate(anchors):  # caller-sized: dense enough that blobs merge into one crown mass
        if i % 4 == 3:  # every 4th blob fills the crown INTERIOR, the rest skin the shell - a shell-only
            a = a.lerp(Vector((cx, cy, cz)), 0.55)  # crown has see-through gaps that read as lollipop
        r = rnd.uniform(0.65, 1.45) * spread  # deep overlap + WIDE size variety: uniform-size blobs
        # tile into a polka-dot rhythm no amount of overlap hides
        if cards_image:
            r *= 0.45  # hybrid crown: many SMALL blobs merge into one granular mass while the
            # leaf cards carry the surface - few big blobs tile into discrete broccoli bumps
        b = bpy.data.objects.new(f"{name}_Canopy{i}", ico)
        _scene().collection.objects.link(b)
        b.location = (a.x, a.y, a.z + r * 0.25)
        b.scale = (r * rnd.uniform(0.85, 1.15), r * rnd.uniform(0.85, 1.15),
                   r * 0.75 * rnd.uniform(0.85, 1.15))  # per-blob jitter via object scale, not mesh edits
        b.rotation_euler = (rnd.uniform(0, 6.283), rnd.uniform(0, 6.283), rnd.uniform(0, 6.283))
        b.parent = parent
        made.append(b.name)
    if cards_image:  # hybrid crown: blob mass for body/shadow + alpha leaf-cards on the outer rim -
        quad = _unit_quad_mesh("LeafCardQuad")  # pure blobs read as broccoli, pure cards as confetti
        cmat = _leaf_card_material(f"{name}_LeafMat", cards_image)
        shell = anchors[len(anchors) // 2:] or anchors  # ellipsoid-shell anchors = the outer rim
        ci = 0
        for a in shell:
            for _ in range(2):  # two cards per rim anchor: one card per anchor leaves the shrunk
                d = bpy.data.objects.new(f"{name}_Shell{ci}", quad)  # blobs poking through the gaps
                ci += 1
                _scene().collection.objects.link(d)
                d.parent = parent
                d.location = (a.x + rnd.uniform(-0.15, 0.15) * crown_r,
                              a.y + rnd.uniform(-0.15, 0.15) * crown_r,
                              a.z + rnd.uniform(-0.10, 0.10) * crown_r)
                d.rotation_euler = (rnd.uniform(0, 6.283), rnd.uniform(0, 6.283), rnd.uniform(0, 6.283))
                s = crown_r * rnd.uniform(0.62, 0.90)  # small cards erode to confetti at range
                d.scale = (s, s, s)
                if len(d.data.materials) == 0 and len(d.data.polygons) > 0:
                    d.data.materials.append(cmat)
                made.append(d.name)
    return made


def _skin_tree(name, location, height, seed, bark_image="", leaf_image=""):
    """Native tree via the built-in Skin Modifier: a seeded branch skeleton (verts + edges) gets volume from
    SKIN with a per-vertex radius taper and a marked root, then SUBSURF, applied to a static mesh; the crown
    is 3-6 jittered ico-sphere foliage blobs at the branch tips. No add-on, no download - the reliable
    middle engine between mtree and the cone pine."""
    import random
    rnd = random.Random(seed)
    trunk_top = height * 0.55
    verts = [(0.0, 0.0, 0.0), (0.0, 0.0, trunk_top * 0.5), (0.0, 0.0, trunk_top)]
    edges = [(0, 1), (1, 2)]
    radii = [0.09 * height, 0.075 * height, 0.06 * height]
    tips = []
    for _ in range(rnd.randint(3, 5)):
        ang = rnd.uniform(0, 6.283)
        tilt = rnd.uniform(0.5, 1.0)
        ln = rnd.uniform(0.25, 0.45) * height
        dx, dy = math.cos(ang) * tilt * ln, math.sin(ang) * tilt * ln
        bz = trunk_top * rnd.uniform(0.75, 1.0)
        mid = len(verts)
        verts.append((dx * 0.5, dy * 0.5, bz + ln * 0.5))
        verts.append((dx, dy, bz + ln))
        edges.append((2, mid))
        edges.append((mid, mid + 1))
        radii += [0.03 * height, 0.012 * height]
        tips.append(mid + 1)
    me = bpy.data.meshes.new(f"{name}_Skel")
    me.from_pydata(verts, edges, [])
    me.update()
    o = bpy.data.objects.new(f"{name}_Trunk", me)
    _scene().collection.objects.link(o)
    o.modifiers.new("Skin", "SKIN")
    sub = o.modifiers.new("Sub", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 2
    layer = me.skin_vertices[0].data
    for d, r in zip(layer, radii):
        d.radius = (r, r)
    layer[0].use_root = True
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.modifier_apply(modifier="Skin")
    bpy.ops.object.modifier_apply(modifier="Sub")
    o.data.materials.append(_tex_material(f"{name}_Bark", bark_image or None, [0.30, 0.20, 0.12],
                                          roughness=0.95, tex_scale=1.5))
    parts = [o]
    if leaf_image:
        canopy_names = _attach_canopy(o, o, name, seed, max_blobs=70, leaf_image=leaf_image)
        parts += [bpy.data.objects[n] for n in canopy_names]
        root = bpy.data.objects.new(name, None)
        _scene().collection.objects.link(root)
        for p in parts:
            p.parent = root
        root.location = _vec3(location)
        return root, [p.name for p in parts]
    foliage = _tex_material(f"{name}_Foliage", None, [0.07, 0.16, 0.05], roughness=0.9, noise_wave=0.5)
    blob_at = [verts[t] for t in tips] + [(0.0, 0.0, trunk_top + 0.12 * height)]
    for i, (bx, by, bz) in enumerate(blob_at):
        r = rnd.uniform(0.16, 0.26) * height
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=1.0, location=(bx, by, bz))
        b = bpy.context.active_object
        b.name = f"{name}_Foliage{i}"
        b.scale = (r, r, r * 0.8)
        for v in b.data.vertices:
            v.co.x *= rnd.uniform(0.85, 1.15)
            v.co.y *= rnd.uniform(0.85, 1.15)
            v.co.z *= rnd.uniform(0.85, 1.15)
        for p in b.data.polygons:
            p.use_smooth = True
        b.data.materials.append(foliage)
        parts.append(b)
    root = bpy.data.objects.new(name, None)
    _scene().collection.objects.link(root)
    for p in parts:
        p.parent = root
    root.location = _vec3(location)
    return root, [p.name for p in parts]


def add_tree(name: str = "Tree", location: list[float] | None = None, preset: str = "", height: float = 0.0,
             seed: int = 0, levels: int = 3, leaves: bool = True, engine: str = "auto",
             bark_image: str = "", leaf_image: str = "") -> dict:
    """Procedural tree with a self-checking engine chain. engine="auto" (default) tries, in order:
    "mtree" (Modular Tree extension: real branching trunk + scattered leaves; the template is baked in a
    throwaway Blender process and cached, so its headless memory spikes can never kill the live scene),
    "skin" (built-in Skin Modifier skeleton tree - no downloads), "pine" (pure-Python cone pine, always
    works). The 'engine' field in the return says which path actually produced the tree, and 'note'
    explains any fallbacks. engine="sapling" selects the bundled Sapling extension explicitly (known to
    yield empty geometry headless on 5.3; auto-falls back to the chain). preset: Sapling preset name
    (sapling engine only). height: metres; 0 keeps natural size. bark_image: CC0 bark texture (Poly Haven
    diffuse). Returns the parent EMPTY - move/rotate/scale that."""
    loc = _vec3(location)
    if loc[2] == 0.0:
        loc[2] = _ground_z(loc[0], loc[1])  # sit ON the terrain, never float
    h = max(height, 3.0) if height else 4.0
    notes = []
    if engine in ("auto", "mtree"):
        res = _mtree_template(seed)
        tpl, leaf_tpl = res if res else (None, None)
        if tpl is not None:
            _retexture_mtree(tpl, name, bark_image)
            if leaf_tpl is not None:
                _retexture_mtree(leaf_tpl, f"{name}_Lf", "")
            root = bpy.data.objects.new(name, None)
            _scene().collection.objects.link(root)
            tpl.parent = root
            canopy = _attach_canopy(tpl, tpl, name, seed, leaf_tpl=leaf_tpl, leaf_image=leaf_image)
            bpy.context.view_layer.update()
            zs = [(tpl.matrix_world @ Vector(c)).z for c in tpl.bound_box]
            span = max(zs) - min(zs) if zs else 0.0
            if height > 0.0 and span > 0.01:
                root.scale = (height / span,) * 3
            root.location = loc
            return {"tree": root.name, "parts": [tpl.name] + canopy, "engine": "mtree"}
        notes.append("mtree template generation failed (headless memory spike); fell back")
        engine = "skin"
    if engine in ("skin",):
        root, parts = _skin_tree(name, list(loc), h, seed, bark_image, leaf_image)
        r = {"tree": root.name, "parts": parts, "engine": "skin"}
        if notes:
            r["note"] = "; ".join(notes)
        return r
    if engine in ("auto", "pine"):
        root, parts = _pine(name, list(loc), h, seed, bark_image)
        r = {"tree": root.name, "parts": parts, "engine": "procedural-pine"}
        if notes:
            r["note"] = "; ".join(notes)
        return r
    if engine == "sapling":
        import addon_utils
        before = set(bpy.data.objects)
        try:
            addon_utils.enable("bl_ext.blender_org.sapling_tree_gen", default_set=False, persistent=False)
            kwargs: dict = {"seed": seed, "levels": levels}
            if not leaves:
                kwargs["leafLeaves"] = 0
            if preset:
                try:
                    bpy.ops.curve.tree_add(preset=preset, **kwargs)
                except TypeError:
                    bpy.ops.curve.tree_add(**kwargs)
            else:
                bpy.ops.curve.tree_add(**kwargs)
            made = [o for o in bpy.data.objects if o not in before]
            usable = any(o.type == "MESH" and len(o.data.vertices) > 0 for o in made)
        except Exception:
            made, usable = [], False
        if not usable:
            for o in made:
                bpy.data.objects.remove(o)
            root, parts = _pine(name, list(loc), h, seed, bark_image)
            return {"tree": root.name, "parts": parts, "preset": preset or "default",
                    "engine": "procedural-pine", "note": "Sapling produced no renderable geometry headless"}
        root = bpy.data.objects.new(name, None)
        _scene().collection.objects.link(root)
        for o in made:
            o.parent = root
        if height > 0.0 and made:
            bpy.context.view_layer.update()
            zs = []
            for o in made:
                for c in o.bound_box:
                    zs.append((o.matrix_world @ Vector(c)).z)
            span = max(zs) - min(zs) if zs else 0.0
            if span > 0.01:
                root.scale = (height / span,) * 3
        root.location = loc
        return {"tree": root.name, "parts": [o.name for o in made], "preset": preset or "default",
                "engine": "sapling"}
    raise ValueError(f"unknown tree engine {engine!r}: auto|mtree|skin|pine|sapling")


def _retexture_mtree(tpl, name: str, bark_image: str) -> None:
    """Replace the placeholder materials baked into an mtree template (viewport-color only) with real
    node materials: textured bark on the trunk, dark green on the leaves. Matched by slot name."""
    for i, slot in enumerate(tpl.data.materials):
        if slot is None:
            continue
        if "Leaf" in slot.name:
            tpl.data.materials[i] = _tex_material(f"{name}_Leaf", None, [0.09, 0.18, 0.05],
                                                  roughness=0.85, noise_wave=0.5)
        else:
            tpl.data.materials[i] = _tex_material(f"{name}_Bark", bark_image or None, [0.30, 0.20, 0.12],
                                                  roughness=0.95, tex_scale=1.5)


def scatter_trees(name: str = "Trees", region: list[float] | None = None, count: int = 12, seed: int = 1,
                  preset: str = "", height: list[float] | None = None, avoid: list | None = None,
                  levels: int = 3, engine: str = "auto", bark_image: str = "",
                  leaf_image: str = "", max_blobs: int = 90, canopy_detail: str = "cards",
                  leaf_color: list[float] | None = None) -> dict:
    """Scatter `count` procedural trees (see add_tree) randomly over region [xmin, ymin, xmax, ymax]
    (metres). avoid: list of [x, y, radius] circles to keep clear (buildings, paths). seed makes the
    layout reproducible. height: [min, max] metres. engine: same chain as add_tree; when the mtree engine
    is available, ONE template tree is baked and every scatter instance is a linked duplicate sharing its
    mesh (constant memory, fast render), with seeded per-instance rotation z and 0.85-1.15 scale jitter.
    max_blobs: canopy anchors per tree - raise it for distant treelines (small sparse cards read as
    confetti at range). canopy_detail: "cards" (alpha leaf-cards, best near the camera) or "solid"
    (merged blob crown mass + a leaf-card outer shell when leaf_image is given - blob body for mass
    and shadow, cards for a leafy silhouette; pure blobs read as broccoli, pure cards as confetti).
    Returns the tree EMPTY names and the engine actually used."""
    import random
    xmin, ymin, xmax, ymax = region or [-10, -10, 10, 10]
    hmin, hmax = (height or [2.5, 5.5])
    rnd = random.Random(seed)
    spots = []
    tries = 0
    while len(spots) < count and tries < count * 20:
        tries += 1
        x, y = rnd.uniform(xmin, xmax), rnd.uniform(ymin, ymax)
        if any((x - ax) ** 2 + (y - ay) ** 2 < ar * ar for ax, ay, ar in (avoid or [])):
            continue
        spots.append((x, y))
    if engine in ("auto", "mtree"):
        # ONE shared trunk template for every scatter (cache key seed 0): per-scatter bakes are what
        # blew past the 2-minute shell cap (each bake is a subprocess, OOM-flaky). Variety comes from
        # per-instance canopy seeds + rotation/scale jitter, which is what the eye reads at range.
        res = _mtree_template(0)
        tpl, leaf_tpl = res if res else (None, None)
        if tpl is not None:
            _retexture_mtree(tpl, f"{name}_Tpl", bark_image)
            if leaf_tpl is not None:
                _retexture_mtree(leaf_tpl, f"{name}_Lf", "")
            bpy.context.view_layer.update()
            zs = [(tpl.matrix_world @ Vector(c)).z for c in tpl.bound_box]
            span = max(zs) - min(zs) if zs else 0.0
            tpl.hide_render = True
            tpl.hide_viewport = True
            made = []
            for i, (x, y) in enumerate(spots):
                root = bpy.data.objects.new(f"{name}_{i:02d}", None)
                _scene().collection.objects.link(root)
                inst = bpy.data.objects.new(f"{name}_{i:02d}_M", tpl.data)
                _scene().collection.objects.link(inst)
                inst.parent = root
                solid = canopy_detail == "solid"
                _attach_canopy(tpl, inst, f"{name}_{i:02d}", seed * 100 + i, max_blobs=max_blobs,
                               leaf_tpl=None if solid else leaf_tpl,
                               leaf_image="" if solid else leaf_image,
                               cards_image=leaf_image if solid else "",
                               leaf_color=leaf_color,
                               tip_share=0.22 if solid else 0.5)
                jitter = rnd.uniform(0.85, 1.15)
                h = rnd.uniform(hmin, hmax)
                if span > 0.01:
                    root.scale = (h / span * jitter,) * 3
                root.rotation_euler.z = rnd.uniform(0, 6.283)
                root.location = (x, y, _ground_z(x, y))
                made.append(root.name)
            return {"trees": made, "count": len(made), "engine": "mtree",
                    "note": "linked duplicates of one baked mtree template (template hidden)"}
        engine = "skin"  # template failed: per-tree native fallback, never retry mtree per tree
    made = []
    used = None
    for i, (x, y) in enumerate(spots):
        t = add_tree(name=f"{name}_{i:02d}", location=[x, y, 0.0], preset=preset,
                     height=rnd.uniform(hmin, hmax), seed=seed * 1000 + i, levels=levels,
                     engine=engine, bark_image=bark_image, leaf_image=leaf_image)
        used = t.get("engine")
        made.append(t["tree"])
    return {"trees": made, "count": len(made), "engine": used}


def scatter_reeds(name: str = "Reeds", shore: str = "both", count: int = 24, seed: int = 5,
                  water_z: float = 0.12, height: list | None = None, color: list | None = None) -> dict:
    """Shoreline reed clusters along the water's edge - the detail that makes a lake read as a lake.
    Needs a build_terrain terrain first (reads its stored params): clusters sit at the shoreline where
    the terrain crosses water_z, on the near shore and/or the far shore (shore: near|far|both), each
    cluster a few thin tilted tapered cones. height: [min, max] metres."""
    import random
    p = _scene().get("terrain_params")
    if not p:
        raise ValueError("scatter_reeds needs a build_terrain terrain first (no terrain_params stored)")
    rnd = random.Random(seed)
    hmin, hmax = height or [0.5, 1.1]
    mat = _tex_material(f"{name}_Mat", None, color or [0.14, 0.19, 0.07], roughness=0.9)  # dark sedge green: pale sage reads plastic
    shore_y, land_h, bed, far = p["shore_y"], p["land_height"], p["bed_depth"], p["far_shore_y"]
    flh = p.get("far_land_height") or land_h
    sx = p.get("size_x", 70.0)
    seed0 = p["seed"]

    def a_cross(which):
        """Shoreline coordinate along the terrain's shore axis (orientation-aware)."""
        if which == "near":
            return shore_y + 7.0 * (land_h - water_z) / (land_h - bed)
        u = min(1.0, max(0.0, (water_z - bed) / (flh - bed)))
        lo, hi = 0.0, 1.0
        for _ in range(24):
            mid = (lo + hi) / 2
            if mid * mid * (3 - 2 * mid) < u:
                lo = mid
            else:
                hi = mid
        return far + 6.0 * (lo + hi) / 2

    shores = [s for s in ("near", "far")
              if (shore == "both" or shore == s) and (s == "near" or far > shore_y)]
    orient = p.get("orientation", "y")
    made = []
    for i in range(count):
        which = shores[i % len(shores)]
        a = a_cross(which) + rnd.uniform(-0.3, 0.3)
        if orient == "x":  # shore runs along Y; the crossing coordinate is x
            c = rnd.uniform(p.get("y_min", -25.0) * 0.9, p.get("y_max", 45.0) * 0.9)
            x, y = a, c
        else:
            x = rnd.uniform(-sx * 0.45, sx * 0.45)
            y = a
        reed_mesh = _prim_mesh_once("cone", "ReedMesh", vertices=6)
        if not reed_mesh.materials:
            reed_mesh.materials.append(mat)
        for j in range(rnd.randint(4, 8)):  # dense thin stalks: sparse fat cones read as agave
            h = rnd.uniform(hmin, hmax)
            co = bpy.data.objects.new(f"{name}_{i:02d}_{j}", reed_mesh)
            _scene().collection.objects.link(co)
            co.location = (x + rnd.uniform(-0.2, 0.2), y + rnd.uniform(-0.2, 0.2),
                           water_z - 0.05 + h / 2)
            co.scale = (0.008, 0.008, h / 2)  # reeds are THIN verticals; thick spikes are the tell
            co.rotation_euler.x = rnd.uniform(-0.2, 0.2)
            co.rotation_euler.y = rnd.uniform(-0.2, 0.2)
            made.append(co.name)
    return {"reeds": made, "count": len(made)}


def scatter_grass(name: str = "Grass", region: list[float] | None = None, count: int = 4000,
                  seed: int = 1, height: list | None = None, color: list[float] | None = None,
                  color2: list[float] | None = None, blades: int = 6, width: float = 0.012,
                  waterline: float | None = None, avoid: list | None = None) -> dict:
    """Wild meadow grass: `count` tufts of `blades` tapered, randomly bent blade quads, all baked into
    ONE combined mesh (no per-tuft objects - thousands of scene objects are what blew the 2-minute
    shell cap). Conforms to build_terrain's surface via _ground_z; tufts below `waterline` are skipped
    (no grass growing out of the lake), and `avoid` circles ([x, y, r]) keep it off paths/buildings -
    grass poking THROUGH a gravel path is an instant CG tell. The colour ramp between `color` and
    `color2` (large-scale noise) breaks the flat-lawn read; region: [xmin, ymin, xmax, ymax]."""
    import random
    rnd = random.Random(seed)
    xmin, ymin, xmax, ymax = region or [-8, -14, 8, 4]
    hmin, hmax = height or [0.15, 0.40]
    avoid = avoid or []
    verts, faces = [], []
    jitters, tips = [], []
    placed = 0
    tries = 0
    while placed < count and tries < count * 4:
        tries += 1
        x = rnd.uniform(xmin, xmax)
        y = rnd.uniform(ymin, ymax)
        if any((x - ax) ** 2 + (y - ay) ** 2 < ar * ar for ax, ay, ar in avoid):
            continue
        # patchy density: a uniform grid of tufts reads as a lawn; real meadows have bare/thin spots
        n = 0.5 + 0.5 * math.sin(x * 0.33 + 1.3) * math.sin(y * 0.27 + 0.7)
        if rnd.random() > 0.40 + 0.60 * n:
            continue
        z = _ground_z(x, y)
        if waterline is not None and z < waterline:
            continue
        th = rnd.uniform(hmin, hmax)
        lean_ang = rnd.uniform(0, 6.283)  # one lean direction per tuft: wind-brushed clumps, not
        lean_amt = rnd.uniform(0.0, 0.35) * th  # radially identical pincushions
        for bl in range(blades):
            ang = rnd.uniform(0, 6.283)
            bx, by = x + rnd.uniform(-0.035, 0.035), y + rnd.uniform(-0.035, 0.035)
            w = width * rnd.uniform(0.6, 1.5)  # identical ribbon widths read as plastic spikes
            dx, dy = math.cos(ang) * w / 2, math.sin(ang) * w / 2
            bend = rnd.uniform(0.05, 0.30) * th  # blades lean over: straight spikes read synthetic
            if rnd.random() < 0.12:  # a few flopped blades per tuft break the military-haircut read
                bend *= 2.2
            bxv = math.cos(ang) * bend + math.cos(lean_ang) * lean_amt
            byv = math.sin(ang) * bend + math.sin(lean_ang) * lean_amt
            # one tall blade per tuft over a short underlayer: uniform-height tufts read as spikes
            hh = th * (rnd.uniform(0.85, 1.15) if bl == 0 else rnd.uniform(0.40, 0.85))
            k = len(verts)
            # two quads with a mid row: a single offset quad still reads as a straight spike;
            # the CURVE is what makes a blade read as grass
            mx, my, mz = bx + bxv * 0.45, by + byv * 0.45, z + hh * 0.55
            verts += [(bx - dx, by - dy, z), (bx + dx, by + dy, z),
                      (mx - dx * 0.55, my - dy * 0.55, mz), (mx + dx * 0.55, my + dy * 0.55, mz),
                      (bx + bxv - dx * 0.10, by + byv - dy * 0.10, z + hh),
                      (bx + bxv + dx * 0.10, by + byv + dy * 0.10, z + hh)]
            faces.append((k, k + 1, k + 3, k + 2))
            faces.append((k + 2, k + 3, k + 5, k + 4))
            j = rnd.uniform(0.0, 1.0)  # per-blade shade jitter: kills the single-flat-green read
            jitters += [j] * 6
            tips += [0.0, 0.0, 0.55, 0.55, 1.0, 1.0]  # dark base -> lit tip, like real grass in sun
        placed += 1
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    ca = me.color_attributes.new(name="blade_jitter", type="FLOAT", domain="POINT")
    ca.data.foreach_set("value", jitters)
    cb = me.color_attributes.new(name="blade_tip", type="FLOAT", domain="POINT")
    cb.data.foreach_set("value", tips)
    me.update()
    o = bpy.data.objects.new(name, me)
    _scene().collection.objects.link(o)
    c1 = (color or [0.16, 0.30, 0.08])[:3]
    c2 = (color2 or [0.30, 0.45, 0.14])[:3]
    mat = _tex_material(f"{name}_Mat", None, c1, roughness=0.95)
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 8.0  # ~2m colour patches, not one meadow-wide wash
    noise.inputs["Detail"].default_value = 2.0
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (*c1, 1.0)
    ramp.color_ramp.elements[1].color = (*c2, 1.0)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    nt.links.new(tc.outputs["Generated"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    jn = nt.nodes.new("ShaderNodeVertexColor")  # per-blade value jitter
    jn.layer_name = "blade_jitter"
    jmr = nt.nodes.new("ShaderNodeMapRange")
    jmr.inputs["To Min"].default_value = 0.55
    jmr.inputs["To Max"].default_value = 1.30
    nt.links.new(jn.outputs["Color"], jmr.inputs["Value"])
    mul1 = nt.nodes.new("ShaderNodeMixRGB")
    mul1.blend_type = "MULTIPLY"
    mul1.inputs["Fac"].default_value = 1.0
    nt.links.new(ramp.outputs["Color"], mul1.inputs[1])
    nt.links.new(jmr.outputs["Result"], mul1.inputs[2])
    tn = nt.nodes.new("ShaderNodeVertexColor")  # dark base -> lit tip gradient
    tn.layer_name = "blade_tip"
    tmr = nt.nodes.new("ShaderNodeMapRange")
    tmr.inputs["To Min"].default_value = 0.45
    tmr.inputs["To Max"].default_value = 1.25
    nt.links.new(tn.outputs["Color"], tmr.inputs["Value"])
    mul2 = nt.nodes.new("ShaderNodeMixRGB")
    mul2.blend_type = "MULTIPLY"
    mul2.inputs["Fac"].default_value = 1.0
    nt.links.new(mul1.outputs["Color"], mul2.inputs[1])
    nt.links.new(tmr.outputs["Result"], mul2.inputs[2])
    nt.links.new(mul2.outputs["Color"], bsdf.inputs["Base Color"])
    me.materials.append(mat)
    return {"object": o.name, "tufts": placed, "blades": placed * blades, "faces": len(faces)}


def scatter_flowers(name: str = "Flowers", region: list[float] | None = None, count: int = 60,
                    seed: int = 7, color: list[float] | None = None, height: list | None = None) -> dict:
    """Wildflower scatter for meadows: small pale umbel heads on thin dark stems, placed on the terrain
    surface (uses build_terrain's stored params). The foreground detail that sells a summer meadow -
    in the reference photo these are the white Queen-Anne's-lace dots through the grass.
    region: [xmin, ymin, xmax, ymax]; height: [min, max] metres."""
    import random
    rnd = random.Random(seed)
    xmin, ymin, xmax, ymax = region or [-8, -12, 8, 4]
    hmin, hmax = height or [0.25, 0.55]
    head_mat = _tex_material(f"{name}_Head", None, color or [0.92, 0.92, 0.86], roughness=0.6)
    stem_mat = _tex_material(f"{name}_Stem", None, [0.14, 0.26, 0.07], roughness=0.9)
    stem_mesh = _prim_mesh_once("cone", "FlowerStemMesh", vertices=6)
    if not stem_mesh.materials:
        stem_mesh.materials.append(stem_mat)
    head_mesh = _prim_mesh_once("ico", "FlowerHeadMesh", subdivisions=1)
    if not head_mesh.materials:
        head_mesh.materials.append(head_mat)
    made = []
    for i in range(count):
        x, y = rnd.uniform(xmin, xmax), rnd.uniform(ymin, ymax)
        z = _ground_z(x, y)
        h = rnd.uniform(hmin, hmax)
        so = bpy.data.objects.new(f"{name}_{i:02d}_Stem", stem_mesh)
        _scene().collection.objects.link(so)
        so.location = (x, y, z + h / 2)
        so.scale = (0.008, 0.008, h / 2)
        hd = bpy.data.objects.new(f"{name}_{i:02d}_Head", head_mesh)
        _scene().collection.objects.link(hd)
        hd.location = (x, y, z + h)
        hd.scale = (0.035, 0.035, 0.02)  # flattened umbel, not a ball
        made += [so.name, hd.name]
    return {"flowers": made, "count": count}


def build_terrain(name: str = "Terrain", size_x: float = 70.0, y_min: float = -25.0, y_max: float = 45.0,
                  shore_y: float = 8.0, land_height: float = 0.5, bed_depth: float = -0.8,
                  far_shore_y: float = 0.0, far_land_height: float = 0.0, subdiv: int = 48, seed: int = 3,
                  image_path: str = "", color: list[float] | None = None, tex_scale: float = 6.0,
                  mute: float = 0.0, orientation: str = "y", tint: list[float] | None = None,
                  end_y: float = 0.0) -> dict:
    """Landmass mesh for a lakeside scene: flat land at land_height metres, a gentle 7m slope down to the
    water at shore_y, and a lake bed dipping to bed_depth past it, plus mild undulation. With
    far_shore_y > shore_y the land rises back out of the water there (the far bank of a lake; leave 0
    for open coastline). Built from a
    subdivided grid so it UVs cleanly; image_path is a tiling ground texture (Poly Haven CC0 diffuse),
    color a flat fallback. (A.N.T. Landscape was evaluated for this: it installs and enables headless on
    5.3 but its operator creates no geometry without a UI context, so the terrain is procedural.)
    orientation: "y" (default) puts the water past shore_y in +Y; "x" mirrors the whole model so the
    lake lies past shore_y in +X - a lake BESIDE the subject, not behind it. shore_y keeps its name
    but is the shore coordinate along the chosen axis."""
    span_y = y_max - y_min
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=subdiv + 1, y_subdivisions=subdiv + 1, size=1.0)
    o = bpy.context.active_object
    o.name = name
    for v in o.data.vertices:
        wx = v.co.x * size_x
        wy = y_min + (v.co.y + 0.5) * span_y
        a, c = (wx, wy) if orientation == "x" else (wy, wx)  # along-shore axis, cross-shore axis
        if a <= shore_y:
            z = land_height + 0.12 * math.sin(c * 0.35 + seed) * math.sin(a * 0.3 + seed)
        elif far_shore_y > shore_y and a > far_shore_y:
            flh = far_land_height or land_height
            t = min(1.0, (a - far_shore_y) / 6.0)
            t = t * t * (3.0 - 2.0 * t)  # smoothstep: a natural shoreline slope, not a wedge ramp
            z = bed_depth + (flh - bed_depth) * t + 0.1 * math.sin(c * 0.5 + seed) * t
        else:
            z = max(bed_depth, land_height - (a - shore_y) * (land_height - bed_depth) / 7.0)
        if end_y and wy > end_y:  # the lake ENDS here: a far bank across +Y, unioned with the rest
            t = min(1.0, (wy - end_y) / 8.0)
            t = t * t * (3.0 - 2.0 * t)
            z = max(z, bed_depth + (land_height - bed_depth) * t)
        v.co.z = z
    o.scale = (size_x, span_y, 1.0)
    o.location = (0.0, (y_min + y_max) / 2.0, 0.0)
    for p in o.data.polygons:
        p.use_smooth = True
    mat = _tex_material(f"{name}_Mat", image_path or None, color or [0.16, 0.24, 0.09],
                        roughness=0.95, tex_scale=tex_scale, mute=mute, tint=tint)
    o.data.materials.append(mat)
    _scene()["terrain_params"] = {"shore_y": shore_y, "land_height": land_height,
                                  "bed_depth": bed_depth, "far_shore_y": far_shore_y, "seed": seed,
                                  "far_land_height": far_land_height, "orientation": orientation,
                                  "size_x": size_x, "y_min": y_min, "y_max": y_max, "end_y": end_y}
    return _info(o)


def _ground_z(x: float, y: float) -> float:
    """Terrain surface height at (x, y) per the params build_terrain stored on the scene (0.0 without one).
    Used by add_tree/scatter_trees so plants sit ON the terrain instead of floating or sinking."""
    p = _scene().get("terrain_params")
    if not p:
        return 0.0
    shore_y, land_h, bed, far = p["shore_y"], p["land_height"], p["bed_depth"], p["far_shore_y"]
    a, c = (x, y) if p.get("orientation") == "x" else (y, x)
    if a <= shore_y:
        z = land_h + 0.12 * math.sin(c * 0.35 + p["seed"]) * math.sin(a * 0.3 + p["seed"])
    elif far > shore_y and a > far:
        flh = p.get("far_land_height") or land_h
        t = min(1.0, (a - far) / 6.0)
        t = t * t * (3.0 - 2.0 * t)
        z = bed + (flh - bed) * t + 0.1 * math.sin(c * 0.5 + p["seed"]) * t
    else:
        z = max(bed, land_h - (a - shore_y) * (land_h - bed) / 7.0)
    end_y = p.get("end_y") or 0.0
    if end_y and y > end_y:  # the lake ENDS here: a far bank across +Y, unioned with the shore model
        t = min(1.0, (y - end_y) / 8.0)
        t = t * t * (3.0 - 2.0 * t)
        z = max(z, bed + (land_h - bed) * t)
    return z


def build_path(name: str = "Path", points: list | None = None, width: float = 1.3, z: float | None = None,
               color: list[float] | None = None, image_path: str = "", tex_scale: float = 30.0,
               bump: float = 0.0, mute: float = 0.0, tint: list[float] | None = None,
               value: float = 1.0) -> dict:
    """Dirt path: a flat ribbon mesh through the given [x, y] waypoints (metres). z: constant height;
    leave it None to CONFORM to the terrain (each waypoint at ground height + 3cm) - a constant z
    floats over dips and sinks into bumps on undulating ground. image_path: optional
    tiling ground texture (gravel/dirt); otherwise a flat color. bump: noise-free image bump strength."""
    pts = points or [[0.5, -14], [0.2, -8], [0.5, -2.5]]
    if z is None:  # subdivide to <=0.6m segments: a sparse polyline floats over/dips into terrain
        dense = [pts[0]]  # between waypoints - the hard dark seam along the edge is the ribbon
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):  # cutting through a bump
            steps = max(1, int(math.hypot(x2 - x1, y2 - y1) / 0.6))
            for s in range(1, steps + 1):
                dense.append([x1 + (x2 - x1) * s / steps, y1 + (y2 - y1) * s / steps])
        pts = dense
    zs = [_ground_z(x, y) + 0.03 if z is None else z for x, y in pts]
    verts, faces = [], []
    for i, (x, y) in enumerate(pts):
        if i == 0:
            dx, dy = pts[1][0] - x, pts[1][1] - y
        elif i == len(pts) - 1:
            dx, dy = x - pts[i - 1][0], y - pts[i - 1][1]
        else:
            dx, dy = pts[i + 1][0] - pts[i - 1][0], pts[i + 1][1] - pts[i - 1][1]
        n = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / n * width / 2, dx / n * width / 2
        verts += [(x - nx, y - ny, zs[i]), (x + nx, y + ny, zs[i])]
        if i:
            k = i * 2
            faces.append((k - 2, k - 1, k + 1, k))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    o = bpy.data.objects.new(name, mesh)
    _scene().collection.objects.link(o)
    mesh.materials.append(_tex_material(f"{name}_Mat", image_path or None, color or [0.34, 0.26, 0.17],
                                        roughness=1.0, tex_scale=tex_scale, bump=bump, mute=mute,
                                        tint=tint, value=value))
    return _info(o)


def build_water(name: str = "Lake", location: list[float] | None = None, size: float = 60.0,
                color: list[float] | None = None, roughness: float = 0.06, wave: float = 0.18) -> dict:
    """Lake surface: a plane with a glossy Principled water material - low roughness so the HDRI sky and
    shoreline reflect, and a noise-driven bump for wind ripples (Cycles-realistic reflections for free).
    location: centre [x, y, z], z just above the terrain's water line. size: plane side in metres.
    wave: bump strength 0 (mirror) to ~0.4 (choppy)."""
    o = add_primitive("plane", name, location or [0, 22, 0.12], scale=[size, size, 1])
    obj = _obj(o["object"] if "object" in o else o["name"])
    obj.data.materials.append(_tex_material(f"{name}_Mat", None, color or [0.03, 0.07, 0.09],
                                            roughness=roughness, noise_wave=wave))
    return o


def _ridge_material(name, rc):
    """Distant-ridge material: the hazy base colour broken up by large-scale noise between a darker
    and lighter shade of itself, so the backdrop reads as forested ridges, not flat paper cutouts."""
    m = _tex_material(name, None, rc, roughness=1.0)
    nt = m.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 8.0  # Generated is normalized PER RIDGE: single
    noise.inputs["Detail"].default_value = 3.0  # digits are one giant wash = flat plastic hill
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (*[c * 0.45 for c in rc], 1.0)  # wide contrast + tight band:
    ramp.color_ramp.elements[1].color = (*[min(1.0, c * 1.45) for c in rc], 1.0)  # haze + AgX crush
    ramp.color_ramp.elements[0].position = 0.30  # gentle variation into flat plastic at distance
    ramp.color_ramp.elements[1].position = 0.70
    tc = nt.nodes.new("ShaderNodeTexCoord")
    nt.links.new(tc.outputs["Generated"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    fine = nt.nodes.new("ShaderNodeTexNoise")  # second octave at tree scale: one noise octave is
    fine.inputs["Scale"].default_value = 45.0  # a few blobs per slope; forested ridges have a
    fine.inputs["Detail"].default_value = 2.0  # fine-grained texture from the canopy itself
    nt.links.new(tc.outputs["Generated"], fine.inputs["Vector"])
    fmix = nt.nodes.new("ShaderNodeMixRGB")
    fmix.blend_type = "MULTIPLY"
    fmix.inputs["Fac"].default_value = 0.5
    fmix.inputs[2].default_value = (0.55, 0.55, 0.55, 1.0)
    nt.links.new(fine.outputs["Fac"], fmix.inputs[2])
    nt.links.new(ramp.outputs["Color"], fmix.inputs[1])
    nt.links.new(fmix.outputs["Color"], bsdf.inputs["Base Color"])
    return m


def build_mountains(name: str = "Mountains", y: float = 48.0, span: float = 90.0, count: int = 6,
                    height: list[float] | None = None, seed: int = 5,
                    color: list[float] | None = None, rows: int = 1,
                    front_clear_y: float | None = None,
                    haze: list[float] | None = None, shape: str = "cone") -> dict:
    """Low-poly mountain backdrop: `count` overlapping cones along the line y=`y`, x spread over `span`
    metres. rows > 1 adds depth layers behind the first, each hazier and a little lower, so the horizon
    reads as receding ridges instead of one row of triangles. front_clear_y: if set, every cone's radius
    is clamped so its near edge stays behind this y - prevents wide ridges from reaching in front of the
    shoreline as smooth grey wedges. haze: the colour successive rows fade TOWARD (default a neutral
    blue-grey sky haze). Set it to a hazy blue-green like [0.22, 0.30, 0.28] for forested ridges -
    the neutral default washes green ridges out to bare grey paper. shape: "cone" (pointed alpine
    peaks) or "hill" (rounded rolling ridges from a shared subdivided ico-sphere mesh, each linked
    dup jittered and non-uniformly scaled) - forested ranges read as rolling hills, not pyramids,
    and a clean cone silhouette is a cartoon tell at any palette. Cheap; far background only."""
    assert shape in ("cone", "hill"), "shape must be cone or hill"
    import random
    hmin, hmax = (height or [6.0, 14.0])
    base = color or [0.36, 0.42, 0.50]
    hz = haze or [0.62, 0.68, 0.76]
    rnd = random.Random(seed)
    made = []
    for row in range(max(1, rows)):
        fade = 0.12 + row * 0.35  # aerial perspective starts at row 0 too: an unfaded front ridge
        # sits closer than the atmosphere it lives in
        rc = [c + (hz[i] - c) * min(fade, 0.75) for i, c in enumerate(base)]
        mat = _ridge_material(f"{name}_Mat{row}", rc)
        yy = y + row * 9.0
        for i in range(count):
            x = (-span / 2 + span * (i + 0.5 + 0.5 * (row % 2)) / count
                 + rnd.uniform(-span / count / 3, span / count / 3))
            h = rnd.uniform(hmin, hmax) * (1.0 - row * 0.15)
            r = span / count * rnd.uniform(1.2, 1.8)
            if front_clear_y is not None:
                r = max(3.0, min(r, yy - front_clear_y))
            if shape == "hill":  # rounded rolling ridge: shared ico mesh, linked dup, jittered scale
                me = _prim_mesh_once("ico", f"{name}_HillMesh", subdivisions=3)
                if not me.get("roughened"):  # a smooth ellipsoid reads as plastic - displace the shared
                    for v in me.vertices:  # mesh once with multi-octave noise: bumpy forested slope
                        c = v.co
                        f = (1.0 + 0.15 * math.sin(c.x * 4.3 + 1.2) * math.sin(c.y * 3.7 + 0.5) * math.sin(c.z * 4.9 + 2.1)
                             + 0.07 * math.sin(c.x * 11.0 + 4.0) * math.sin(c.y * 9.0 + 1.0) * math.sin(c.z * 12.0 + 3.0))
                        v.co.x *= f
                        v.co.y *= f
                        v.co.z *= f
                    me["roughened"] = True
                o = bpy.data.objects.new(f"{name}_r{row}_{i:02d}", me)
                _scene().collection.objects.link(o)
                o.location = (x, yy + rnd.uniform(-4, 4), h * 0.35 - 0.5)
                o.scale = (r, r * rnd.uniform(0.7, 1.0), h * 0.65)
            else:
                bpy.ops.mesh.primitive_cone_add(vertices=rnd.choice((5, 6, 7, 8)), radius1=r, radius2=0,
                                                depth=h, location=(x, yy + rnd.uniform(-4, 4), h / 2 - 0.5))
                o = bpy.context.active_object
                o.name = f"{name}_r{row}_{i:02d}"
            for p in o.data.polygons:  # smooth shading: distant ridges read soft, not faceted pyramids
                p.use_smooth = True
            o.data.materials.append(mat)
            made.append(o.name)
    return {"mountains": made, "count": len(made)}


def build_cottage(name: str = "Cottage", location: list[float] | None = None, rotation_deg: float = 0.0,
                  width: float = 4.0, depth: float = 3.4, wall_height: float = 2.5,
                  roof_height: float = 1.5, stone_image: str = "", roof_image: str = "",
                  roof_color: list[float] | None = None) -> dict:
    """Small stone cottage as a parented group: stone walls (optional stone image texture, e.g. Poly Haven
    CC0 old_stone_wall), a gabled roof prism with overhang, door and two windows on the FRONT (-Y) face,
    porch steps and a chimney. location: world position of the ground point under the cottage centre
    (z = terrain height there). rotation_deg: spin around Z; the front faces -Y at 0. Simple but
    believable at walking distance; matched to the reference photo's composition."""
    gx, gy, gz = _vec3(location)
    root = bpy.data.objects.new(name, None)
    _scene().collection.objects.link(root)
    root.location = (gx, gy, gz)
    root.rotation_euler[2] = math.radians(rotation_deg)
    parts = {}

    def box(part, sx, sy, sz, cx, cy, cz, mat):
        b = add_primitive("cube", f"{name}_{part}", [cx, cy, cz], scale=[sx / 2, sy / 2, sz / 2])
        o = _obj(b["object"] if "object" in b else b["name"])
        o.parent = root
        o.data.materials.append(mat)
        parts[part] = o.name
        return o

    stone = _tex_material(f"{name}_Stone", stone_image or None, [0.55, 0.52, 0.47],
                          roughness=0.9, tex_scale=0.6, bump=0.3 if stone_image else 0.0, coord="Object")
    roof_mat = _tex_material(f"{name}_Roof", roof_image or None, roof_color or [0.30, 0.13, 0.10],
                             roughness=0.7, tex_scale=1.2, mute=0.25)  # raw tile textures shout orange
    wood = _tex_material(f"{name}_Wood", None, [0.16, 0.095, 0.05], roughness=0.8)  # renders ~2x brighter under HDRI + AgX
    trim = _tex_material(f"{name}_Trim", None, [0.85, 0.83, 0.78], roughness=0.7)
    glass = _tex_material(f"{name}_Glass", None, [0.05, 0.08, 0.11], roughness=0.18)  # bright glossy panes glow like screens

    box("Walls", width, depth, wall_height, 0, 0, wall_height / 2, stone)
    # gabled roof prism (ridge along X), overhanging the walls
    hx, hy = (width + 0.5) / 2, (depth + 0.5) / 2
    zt, za = wall_height, wall_height + roof_height
    verts = [(-hx, -hy, zt), (hx, -hy, zt), (hx, hy, zt), (-hx, hy, zt), (-hx, 0, za), (hx, 0, za)]
    faces = [(0, 1, 5, 4), (3, 4, 5, 2), (0, 4, 3), (1, 2, 5)]
    mesh = bpy.data.meshes.new(f"{name}_RoofMesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    roof = bpy.data.objects.new(f"{name}_Roof", mesh)
    _scene().collection.objects.link(roof)
    roof.parent = root
    mesh.materials.append(roof_mat)
    parts["Roof"] = roof.name
    # front door + windows on the -Y face: trim frames with inset glass/panel so openings read as
    # openings, not flat decals; plus porch steps and chimney
    box("DoorFrame", 1.1, 0.10, 2.1, 0.0, -depth / 2 - 0.01, 1.05, trim)
    box("Door", 0.9, 0.10, 1.9, 0.0, -depth / 2 - 0.05, 0.95, wood)
    box("DoorPanelT", 0.60, 0.04, 0.62, 0.0, -depth / 2 - 0.105, 1.32, wood)
    box("DoorPanelB", 0.60, 0.04, 0.55, 0.0, -depth / 2 - 0.105, 0.52, wood)
    knob = add_primitive("sphere", f"{name}_DoorKnob", [0.32, -depth / 2 - 0.13, 0.95],
                         scale=[0.04, 0.04, 0.04])
    ko = _obj(knob["object"] if "object" in knob else knob["name"])
    ko.parent = root
    ko.data.materials.append(trim)
    for side, wx in (("WindowL", -width / 4 - 0.1), ("WindowR", width / 4 + 0.1)):
        box(side + "Frame", 0.9, 0.10, 1.1, wx, -depth / 2 - 0.01, 1.5, trim)
        box(side, 0.7, 0.06, 0.9, wx, -depth / 2 - 0.04, 1.5, glass)
    box("Step1", 1.4, 0.5, 0.16, 0.0, -depth / 2 - 0.45, 0.08, stone)
    box("Step2", 1.4, 0.5, 0.16, 0.0, -depth / 2 - 0.28, 0.24, stone)
    box("Chimney", 0.5, 0.5, 1.1, width / 4, depth / 6, za + 0.2, stone)
    # porch: shed-roof awning on two posts over the door - a bare door on a flat wall reads as a
    # decal; the little awning is what makes the entrance read as an entrance
    pw, pd = 1.7, 0.75
    py0, py1 = -depth / 2 - pd, -depth / 2 + 0.02
    pz0, pz1, pt = 2.02, 2.40, 0.06
    pv = [(-pw / 2, py0, pz0), (pw / 2, py0, pz0), (pw / 2, py1, pz1), (-pw / 2, py1, pz1),
          (-pw / 2, py0, pz0 - pt), (pw / 2, py0, pz0 - pt), (pw / 2, py1, pz1 - pt), (-pw / 2, py1, pz1 - pt)]
    pf = [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]
    pmesh = bpy.data.meshes.new(f"{name}_PorchMesh")
    pmesh.from_pydata(pv, [], pf)
    pmesh.update()
    porch = bpy.data.objects.new(f"{name}_Porch", pmesh)
    _scene().collection.objects.link(porch)
    porch.parent = root
    pmesh.materials.append(roof_mat)
    parts["Porch"] = porch.name
    box("PorchPostL", 0.07, 0.07, 1.95, -pw / 2 + 0.07, py0 + 0.07, 0.98, wood)
    box("PorchPostR", 0.07, 0.07, 1.95, pw / 2 - 0.07, py0 + 0.07, 0.98, wood)
    return {"cottage": root.name, "parts": parts}


def _pine(name, location, height, seed, bark_image=""):
    """Procedural pine: trunk cylinder + stacked cones. Used by add_tree when Sapling yields nothing."""
    import random
    rnd = random.Random(seed)
    root = bpy.data.objects.new(name, None)
    _scene().collection.objects.link(root)
    root.location = _vec3(location)
    bark = _tex_material(f"{name}_Bark", bark_image or None, [0.30, 0.20, 0.12], roughness=0.95,
                         tex_scale=2.0)
    foliage = _tex_material(f"{name}_Foliage", None, [0.07, 0.16, 0.05], roughness=0.9, noise_wave=0.4)
    trunk_h = height * 0.35
    tr = add_primitive("cylinder", f"{name}_Trunk", [0, 0, trunk_h / 2],
                       scale=[height * 0.03, height * 0.03, trunk_h / 2])
    tro = _obj(tr["object"] if "object" in tr else tr["name"])
    tro.parent = root
    tro.data.materials.append(bark)
    tiers = 4
    for i in range(tiers):
        frac = i / tiers
        z = trunk_h * 0.6 + (height - trunk_h * 0.6) * frac
        r = height * 0.22 * (1.0 - frac * 0.75) * rnd.uniform(0.9, 1.1)
        d = height * 0.34 * (1.0 - frac * 0.3)
        c = add_primitive("cone", f"{name}_Tier{i}", [rnd.uniform(-0.03, 0.03), rnd.uniform(-0.03, 0.03), z],
                          scale=[2 * r, 2 * r, d], size=1.0)
        co = _obj(c["object"] if "object" in c else c["name"])
        co.parent = root
        co.data.materials.append(foliage)
    return root, ["trunk+tiers"]

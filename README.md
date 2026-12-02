# blender-headless-mcp

An MCP server that drives **Blender as a headless external process**, exposing scene building, rigging, cameras, procedural modeling, kinetic typography and rendering as MCP tools. No Blender add-on install, no GUI: the server launches `blender -b` and talks to it over stdio.

Because Blender is only ever launched as a separate process (never linked or imported as a library), this project stays MIT-licensed while Blender remains GPL.

## What it can do

- **Scenes**: presets for 9:16 / 1:1 / 4:5 / 16:9 / 720p / 4K, fps and frame ranges, world colors
- **Modeling**: primitives, bmesh mesh operations (inset/extrude/subdivide/bevel), modifiers (subsurf, bevel, mirror, array, solidify, boolean...), curves and bevels, joins/separates
- **Geometry Nodes**: build node trees from a node-type catalog (`gn_node_types`), wire sockets, expose inputs, or one-call presets (`scatter`, `noise_displace`)
- **Rigging**: armatures from bone lists, a 20-bone humanoid rig, pose keyframing, IK chains with targets, bone constraints, automatic-weights skinning, per-vertex weights, rigid bone attachments, a walk-cycle generator
- **Cameras**: look-at / track-to constraints, keyframed moves (dolly/push-in), zoom (focal length), orbit, follow-path, multi-camera cuts via timeline markers, camera shake
- **Text**: 3D text and per-letter kinetic typography (`pop`, `rise`, `drop`, `typewriter`)
- **Materials & lights**: Principled BSDF builder, image textures, point/sun/spot/area lights, one-call three-point lighting
- **Animation**: keyframes with easing, noise modifiers, shape keys
- **Rendering**: EEVEE (needs a GPU/OpenGL), Cycles (CPU path tracing, works headless anywhere), Workbench (instant previews); stills and H.264 mp4 animation
- **Honesty hatch**: `bpy_describe` / `bpy_search` introspect the live Blender API, and `exec_python` runs arbitrary bpy code for anything the named tools don't cover

## Requirements

- Python 3.10+, `mcp` package
- A Blender 4.4+ / 5.x binary (tested on Blender 5.3.0). Point the server at it with `BLENDER_BIN=/path/to/blender` or have `blender` on `PATH`.
- `ffmpeg` only if you probe/encode outside Blender; Blender encodes mp4 itself.

## Running

```bash
pip install .
BLENDER_BIN=/path/to/blender blender-mcp   # stdio MCP server
```

Claude Desktop / MCP client config:

```json
{
  "mcpServers": {
    "blender": {
      "command": "blender-mcp",
      "env": { "BLENDER_BIN": "/path/to/blender" }
    }
  }
}
```

## Example session

```python
new_scene(preset="9:16", fps=24, frame_end=24)
render_settings(engine="CYCLES", samples=16)
humanoid_rig(name="Hero", height=1.8)
add_ik(armature="Hero", bone="hand.R", chain_length=2)
walk_cycle(armature="Hero", frames=24)
add_camera(name="Cam", location=[0, -7, 1.4], look_at=[0, 0, 1])
camera_look_at(camera="Cam", target="Hero")          # live track-to
camera_move(camera="Cam", to_location=[0, -4.5, 1.2], start_frame=1, end_frame=24)
three_point_lighting(target=[0, 0, 1])
render_animation(path="walk.mp4", frame_end=24)
```

See `examples/demo_walk.py` (rigged character + camera dolly) and `examples/demo_text.py` (Geometry Nodes scatter + kinetic typography + camera orbit) for complete runnable scenes.

## Architecture

```
MCP client ──stdio──▶ server.py ──subprocess stdio──▶ blender -b -P worker.py
                     (tool schema                 (JSON-lines in, results out
                      generated from               inside Blender's Python)
                      handlers.py)
```

- `blendermcp/handlers.py` — plain Python functions running inside Blender; the single source of truth for every tool
- `blendermcp/server.py` — AST-parses `handlers.py` and generates matching MCP tools, so signatures never drift
- `blendermcp/bridge.py` — process management, auto-restart, per-call timeouts
- `blendermcp/worker.py` — the in-Blender command loop

## Development

```bash
pip install -e .[test]
BLENDER_BIN=/path/to/blender pytest tests/
```

The test suite runs real Blender: scene/modeling, geometry nodes, armature/IK/binding, cameras, still+mp4 renders (verified with ffprobe), kinetic text and introspection.

## Headless render engines

EEVEE requires a GPU/OpenGL context and is unavailable on most headless servers. Use CYCLES (CPU, slower but exact) or WORKBENCH (fast flat previews) when running without a display. `blender_version` reports what the connected binary supports.

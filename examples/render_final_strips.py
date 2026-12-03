"""High-sample final stills on a shell-capped single CPU: render the frame as horizontal BORDER
STRIPS, one strip per process (each fits the ~2-minute shell cap), then PIL-composite them.

Usage:
  python3 examples/render_final_strips.py STRIP <blend> <out_prefix> <i> <n> <samples>
  python3 examples/render_final_strips.py COMBINE <out_prefix> <n> <final.png>

Why strips: a 64-sample 540x960 Cycles CPU frame is many minutes; a killed background process
loses it all. Six 24-sample strips each render in ~60s + ~25s startup, inside the cap.
OIDN denoises each strip; boundaries are exact quarter/sixth cuts, no overlap.
"""
import os
import subprocess
import sys


def render_strip(blend: str, out_prefix: str, i: int, n: int, samples: int) -> str:
    blender = os.environ.get("BLENDER_BIN", "blender")
    out = f"{out_prefix}_strip{i}"
    expr = (
        "import bpy; s=bpy.context.scene; r=s.render;"
        "r.use_border=True; r.use_crop_to_border=True;"
        f"r.border_min_y={i / n}; r.border_max_y={(i + 1) / n};"
        "r.border_min_x=0.0; r.border_max_x=1.0;"
        f"s.cycles.samples={samples}; s.cycles.use_denoising=True"
    )
    subprocess.run([blender, "-b", blend, "--python-expr", expr,
                    "-o", out, "-F", "PNG", "-f", "1"], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    generated = f"{out}0001.png"
    final = f"{out}.png"
    os.replace(generated, final)
    return final


def combine(out_prefix: str, n: int, final_path: str) -> str:
    from PIL import Image
    strips = [Image.open(f"{out_prefix}_strip{i}.png") for i in range(n)]
    w = max(s.width for s in strips)
    h = sum(s.height for s in strips)
    canvas = Image.new("RGB", (w, h))
    y = h  # Blender strip 0 is the BOTTOM band of the frame
    for s in strips:
        y -= s.height
        canvas.paste(s, (0, y))
    canvas.save(final_path)
    return final_path


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "STRIP":
        _, _, blend, out_prefix, i, n, samples = sys.argv
        print(render_strip(blend, out_prefix, int(i), int(n), int(samples)))
    elif mode == "COMBINE":
        _, _, out_prefix, n, final_path = sys.argv
        print(combine(out_prefix, int(n), final_path))
    else:
        raise SystemExit(__doc__)

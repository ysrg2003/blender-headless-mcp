"""Runs inside Blender: blender -b --factory-startup -P worker.py. JSON lines in on stdin, out on stdout."""
import json
import os
import sys
import traceback

MARK = "@@MCP@@"
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
out = sys.__stdout__
import handlers  # noqa: E402  (needs bpy, so only importable inside Blender)


def reply(obj):
    out.write("\n" + MARK + json.dumps(obj) + "\n")
    out.flush()


reply({"ready": True})
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    try:
        fn = getattr(handlers, req["cmd"])
        if req["cmd"].startswith("_"):
            raise ValueError("private handler")
        res = fn(**req.get("args", {}))
        reply({"id": req["id"], "ok": True, "result": res})
    except Exception as e:  # noqa: BLE001  report any Blender error back to the client
        reply({"id": req["id"], "ok": False, "error": f"{type(e).__name__}: {e}",
               "trace": traceback.format_exc()[-1500:]})

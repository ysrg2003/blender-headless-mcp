"""Spawns Blender headless as an external process and talks to it over JSON lines."""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading

MARK = "@@MCP@@"
WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "worker.py")


class BlenderError(RuntimeError):
    pass


def find_blender() -> str:
    for cand in (os.environ.get("BLENDER_BIN"), shutil.which("blender")):
        if cand and os.path.exists(cand):
            return cand
    raise BlenderError("Blender not found. Install Blender 4.2+ and put it on PATH or set BLENDER_BIN=/path/to/blender")


class Bridge:
    def __init__(self, blender: str | None = None):
        self.blender = blender
        self.proc: subprocess.Popen | None = None
        self._q: queue.Queue = queue.Queue()
        self._n = 0
        self._lock = threading.Lock()

    def _pump(self, proc):
        for line in proc.stdout:
            if line.startswith(MARK):
                self._q.put(json.loads(line[len(MARK):]))
        self._q.put({"eof": True})

    def start(self):
        exe = self.blender or find_blender()
        self._q = queue.Queue()
        self.proc = subprocess.Popen(
            [exe, "-b", "--factory-startup", "-noaudio", "-P", WORKER],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        threading.Thread(target=self._pump, args=(self.proc,), daemon=True).start()
        first = self._q.get(timeout=120)
        if not first.get("ready"):
            raise BlenderError("Blender worker did not start")

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def call(self, cmd: str, args: dict | None = None, timeout: float = 3600):
        with self._lock:
            if not self.alive():
                self.start()
            self._n += 1
            rid = self._n
            self.proc.stdin.write(json.dumps({"id": rid, "cmd": cmd, "args": args or {}}) + "\n")
            self.proc.stdin.flush()
            while True:
                try:
                    msg = self._q.get(timeout=timeout)
                except queue.Empty:
                    self.close()
                    raise BlenderError(f"{cmd} timed out after {timeout}s; Blender was restarted (scene state lost)")
                if msg.get("eof"):
                    self.proc = None
                    raise BlenderError(f"Blender exited during {cmd}; scene state was lost. Call new_scene or open_scene.")
                if msg.get("id") == rid:
                    break
            if not msg["ok"]:
                raise BlenderError(msg["error"])
            return msg["result"]

    def close(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                self.proc.kill()
        self.proc = None

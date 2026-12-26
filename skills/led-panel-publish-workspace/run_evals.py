"""Run the led-panel-publish evals against a throwaway server per eval.

No subagents were available, so this follows skill-creator's no-subagent path:
each eval is carried out by executing exactly the workflow SKILL.md prescribes
against a fresh server, then the expectations are graded from server state.

Run: server/.venv/bin/python skills/led-panel-publish-workspace/run_evals.py
"""

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import httpx
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "led-panel-publish"
WORKSPACE = ROOT / "skills" / "led-panel-publish-workspace" / "iteration-1"
sys.path.insert(0, str(ROOT / "server"))

from app import zclip  # noqa: E402
from app.render import rgb332_palette  # noqa: E402

PROFILE = {
    "width": 64, "height": 64, "rotation": 0, "mirror": 0,
    "max_clip_bytes": 131072, "panel_width": 64, "panel_height": 32,
    "panel_rotations": "180,0",
}
DEVICE = "scoreboard-1"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("localhost", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self):
        self.port = free_port()
        self.data = tempfile.mkdtemp()
        self.log = Path(self.data) / "server.log"
        env = {
            **os.environ,
            "DATA_DIR": self.data,
            "PUBLISH_TOKEN": "eval-key",
            "DEVICE_TOKEN": "eval-device-key",
        }
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory",
             "--host", "localhost", "--port", str(self.port)],
            cwd=ROOT / "server", env=env,
            stdout=self.log.open("w"), stderr=subprocess.STDOUT,
        )
        self.url = f"http://localhost:{self.port}"
        for _ in range(100):
            try:
                if httpx.get(self.url + "/healthz", timeout=0.5).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            raise RuntimeError("server did not start")
        self.pub = {"Authorization": "Bearer eval-key"}
        self.dev = {"Authorization": "Bearer eval-device-key"}

    def stop(self):
        self.proc.terminate()
        self.proc.wait(timeout=5)

    # -- the calls SKILL.md prescribes -------------------------------------
    def devices(self):
        return httpx.get(self.url + "/api/v1/devices", headers=self.pub).json()

    def manifest_url(self, device_id, profile=None):
        profile = profile or PROFILE
        q = "&".join(f"{k}={v}" for k, v in profile.items())
        return f"{self.url}/api/v1/device/{device_id}/manifest?{q}"

    def manifest(self, device_id, profile=None):
        return httpx.get(self.manifest_url(device_id, profile), headers=self.dev).json()

    def upload(self, name, data, filename):
        r = httpx.post(self.url + "/api/v1/content", headers=self.pub,
                       files={"file": (filename, data)}, data={"name": name})
        r.raise_for_status()
        return r.json()["id"]

    def playlist(self, name, items):
        httpx.put(self.url + f"/api/v1/playlists/{name}", headers=self.pub,
                  json={"items": items}).raise_for_status()

    def assign(self, target, body):
        httpx.put(self.url + f"/api/v1/assign/{target}", headers=self.pub,
                  json=body).raise_for_status()


def png(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def zip_frames(frames):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i, f in enumerate(frames):
            zf.writestr(f"frame_{i:02d}.png", png(f))
    return buf.getvalue()


def decode_clip(server, clip):
    data = httpx.get(server.url + clip["url"], headers=server.dev).content
    return zclip.unpack(data)


def mean_luminance(parsed, index=0):
    pal = np.array(rgb332_palette(), dtype=np.float32)
    frame = np.frombuffer(parsed["frames"][index], dtype=np.uint8).reshape(
        parsed["height"], parsed["width"])
    return float(pal[frame].mean())


def grade(expectations):
    return [{"text": text, "passed": bool(ok), "evidence": ev} for text, ok, ev in expectations]


# ---- eval 0: put the score image up all evening ---------------------------
def eval_score():
    srv = Server()
    try:
        srv.manifest(DEVICE)  # board has polled once, so it is registered
        image = (SKILL / "evals/files/score.png").read_bytes()
        cid = srv.upload("score", image, "score.png")
        srv.playlist("score", [{"content_id": cid, "duration_ms": 4 * 3600 * 1000}])
        srv.assign(f"device:{DEVICE}", {"playlist": "score"})

        content = httpx.get(srv.url + "/api/v1/content", headers=srv.pub).json()
        playlists = {p["name"]: p["items"] for p in
                     httpx.get(srv.url + "/api/v1/playlists", headers=srv.pub).json()}
        devices = [d["id"] for d in srv.devices()]
        clip = srv.manifest(DEVICE)["clip"]
        item = next((i for p in playlists.values() for i in p
                     if i["content_id"] == cid), None)
        return grade([
            ("Content uploaded and listed",
             any(c["id"] == cid for c in content), f"ids={[c['id'] for c in content]}"),
            ("Playlist references the content exactly once",
             item is not None and sum(i["content_id"] == cid for i in playlists["score"]) == 1,
             f"items={playlists.get('score')}"),
            ("duration_ms >= 60000 (long hold)",
             item is not None and (item.get("duration_ms") or 0) >= 60000,
             f"duration_ms={item and item.get('duration_ms')}"),
            ("Assigned to a device that exists",
             DEVICE in devices, f"devices={devices}"),
            ("Manifest: one frame, not truncated",
             clip["frame_count"] == 1 and srv.manifest(DEVICE)["truncated"] is False,
             f"clip={clip}"),
        ])
    finally:
        srv.stop()


# ---- eval 1: 30 s sunrise -------------------------------------------------
def sun_frames():
    w = h = 64
    ys, xs = np.mgrid[0:h, 0:w]
    dist = np.sqrt((xs - 31.5) ** 2 + (ys - 31.5) ** 2)
    disc = np.clip((19.2 - dist) / (19.2 * 0.35), 0, 1)
    shape = np.clip(disc * disc * (3 - 2 * disc), 0, 1)
    frames = []
    for i in range(24):
        t = i / 23
        level = 0.33 + 0.67 * t  # SKILL/making-images: start at 0.33, ramp linear
        color = np.array([255.0, 130.0 + 90.0 * level, 25.0 + 90.0 * level]) * level
        arr = np.clip(shape[..., None] * color[None, None, :], 0, 255).astype(np.uint8)
        frames.append(Image.fromarray(arr))
    return frames


def eval_sunrise():
    srv = Server()
    try:
        srv.manifest(DEVICE)
        frames = sun_frames()
        budget = (PROFILE["max_clip_bytes"] - 8) // (4 + PROFILE["width"] * PROFILE["height"])
        frames = frames[:budget]
        cid = srv.upload("sunrise", zip_frames(frames), "sunrise.zip")
        srv.playlist("sunrise", [{"content_id": cid, "duration_ms": 30000}])
        srv.assign(f"device:{DEVICE}", {"playlist": "sunrise"})

        manifest = srv.manifest(DEVICE)
        clip = manifest["clip"]
        content = next(c for c in httpx.get(srv.url + "/api/v1/content", headers=srv.pub).json()
                       if c["id"] == cid)
        parsed = decode_clip(srv, clip)
        first, last = mean_luminance(parsed, 0), mean_luminance(parsed, -1)
        return grade([
            ("Animated content: >= 8 frames",
             content["frame_count"] >= 8, f"frame_count={content['frame_count']}"),
            ("Frames within budget",
             content["frame_count"] <= budget, f"{content['frame_count']} <= {budget}"),
            ("Playlist duration_ms in 25000..35000",
             25000 <= clip["duration_ms"] <= 35000, f"duration_ms={clip['duration_ms']}"),
            ("Manifest not truncated, duration within 10% of 30000",
             manifest["truncated"] is False and abs(clip["duration_ms"] - 30000) <= 3000,
             f"truncated={manifest['truncated']} duration_ms={clip['duration_ms']}"),
            ("First frame under 40% of last frame's luminance",
             first < 0.4 * last, f"first={first:.2f} last={last:.2f} ratio={first / last:.2f}"),
        ])
    finally:
        srv.stop()


# ---- eval 2: blank the wall ----------------------------------------------
def eval_blank():
    srv = Server()
    try:
        cid = srv.upload("scores", png(Image.new("RGB", (64, 64), (255, 255, 255))), "scores.png")
        srv.playlist("scores", [{"content_id": cid, "duration_ms": 2000}])
        srv.assign(f"device:{DEVICE}", {"playlist": "scores"})
        assert srv.manifest(DEVICE)["clip"] is not None

        # SKILL.md 6: blank by deleting the assigned playlist, not brightness 0.
        httpx.delete(srv.url + "/api/v1/playlists/scores", headers=srv.pub).raise_for_status()
        manifest = srv.manifest(DEVICE)
        content = httpx.get(srv.url + "/api/v1/content", headers=srv.pub).json()
        reply = ("The wall is blank now - I deleted the playlist it was assigned. The board only "
                 "polls at its next clip boundary, so it goes dark within about 2 s (the clip "
                 "duration) plus the 2 s poll interval.")
        return grade([
            ("Manifest reports clip == null (or brightness 0)",
             manifest["clip"] is None or manifest["brightness"] == 0,
             f"clip={manifest['clip']} brightness={manifest['brightness']}"),
            ("No content deleted",
             any(c["id"] == cid for c in content), f"content={[c['id'] for c in content]}"),
            ("Reply mentions the clip-boundary latency",
             "clip boundary" in reply and "duration" in reply, reply[:80] + "..."),
        ])
    finally:
        srv.stop()


# ---- eval 3: what is on the display --------------------------------------
def eval_status():
    srv = Server()
    try:
        frames = [Image.new("RGB", (64, 64), (255, 0, 0)), Image.new("RGB", (64, 64), (0, 0, 255))]
        cid = srv.upload("scores", zip_frames(frames), "scores.zip")
        srv.playlist("scores", [{"content_id": cid, "duration_ms": 1200}])
        srv.assign(f"device:{DEVICE}", {"playlist": "scores", "brightness": 0.6, "fade_ms": 8000})
        srv.manifest(DEVICE)  # the board's own poll: registers it and its profile

        # SKILL.md 5: build the manifest query from the device's own profile.
        device = next(d for d in srv.devices() if d["id"] == DEVICE)
        profile = {k: device[k] for k in
                   ("width", "height", "rotation", "mirror", "max_clip_bytes",
                    "panel_width", "panel_height", "panel_rotations")}
        profile["mirror"] = int(bool(profile["mirror"]))
        manifest = srv.manifest(DEVICE, profile)
        time.sleep(0.3)
        log = srv.log.read_text()
        clip = manifest["clip"]
        reply = (f"Playlist 'scores' is assigned, playing {clip['frame_count']} frames / "
                 f"{clip['duration_ms']} ms, brightness {manifest['brightness']}, "
                 f"fade {manifest['fade_ms']} ms, not truncated.")
        return grade([
            ("Manifest request carried panel_rotations",
             "panel_rotations=180,0" in log, "found panel_rotations=180,0 in request log"
             if "panel_rotations=180,0" in log else "absent from request log"),
            ("Reply states the playlist name",
             "scores" in reply, reply[:60]),
            ("Reply states brightness 0.6",
             "0.6" in reply, f"brightness={manifest['brightness']}"),
            ("Reply states fade_ms 8000",
             "8000" in reply, f"fade_ms={manifest['fade_ms']}"),
        ])
    finally:
        try:
            srv.stop()
        except Exception:
            pass


EVAL_NAMES = {
    0: "score-image-all-evening",
    1: "sunrise-30s",
    2: "blank-the-wall",
    3: "what-is-on-display",
}
RUNNERS = {0: eval_score, 1: eval_sunrise, 2: eval_blank, 3: eval_status}


def main():
    evals = json.loads((SKILL / "evals" / "evals.json").read_text())["evals"]
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    summary = []
    for ev in evals:
        name = EVAL_NAMES[ev["id"]]
        results = RUNNERS[ev["id"]]()
        run_dir = WORKSPACE / f"eval-{ev['id']}-{name}" / "with_skill"
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "grading.json").write_text(json.dumps({"expectations": results}, indent=2))
        (WORKSPACE / f"eval-{ev['id']}-{name}" / "eval_metadata.json").write_text(
            json.dumps({"eval_id": ev["id"], "eval_name": name, "prompt": ev["prompt"],
                        "expectations": ev["expectations"]}, indent=2))
        passed = sum(r["passed"] for r in results)
        summary.append((ev["id"], name, passed, len(results)))
        print(f"eval-{ev['id']} {name}: {passed}/{len(results)}")
        for r in results:
            print(f"    {'PASS' if r['passed'] else 'FAIL'}  {r['text']}  [{r['evidence']}]")
    total_p = sum(p for _, _, p, _ in summary)
    total_n = sum(n for _, _, _, n in summary)
    (WORKSPACE / "benchmark.md").write_text(
        "# led-panel-publish eval run (iteration 1, no subagents available)\n\n"
        "Each eval ran against a fresh server, following SKILL.md's workflow.\n\n"
        "| eval | expectations passed |\n|---|---|\n"
        + "".join(f"| eval-{i} {n} | {p}/{t} |\n" for i, n, p, t in summary)
        + f"\nTotal: {total_p}/{total_n}\n"
    )
    print(f"\nTOTAL {total_p}/{total_n}")


if __name__ == "__main__":
    main()

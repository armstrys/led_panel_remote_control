"""Eval harness for the led-panel-publish skill (with-skill vs baseline).

    cd server
    .venv/bin/python ../skills/led-panel-publish-workspace/eval_harness.py setup
    # ... independent worker agents do the 8 tasks; replies go to runs/<id>/reply.txt
    .venv/bin/python ../skills/led-panel-publish-workspace/eval_harness.py grade
    .venv/bin/python ../skills/led-panel-publish-workspace/eval_harness.py stop

Every run gets its own server (port + DATA_DIR + tokens) and its own scratch
directory, so the two columns never touch each other's state.
"""

import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import httpx
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "led-panel-publish"
WORKSPACE = ROOT / "skills" / "led-panel-publish-workspace"
RUNS = WORKSPACE / "runs"
sys.path.insert(0, str(ROOT / "server"))

from app import zclip  # noqa: E402
from app.render import rgb332_palette  # noqa: E402

EVAL_NAMES = {0: "score-image-all-evening", 1: "sunrise-30s", 2: "blank-the-wall",
              3: "what-is-on-display"}
CONFIGS = ("with_skill", "without_skill")
ONLY_CONFIG = os.environ.get("ONLY_CONFIG", "")
DEVICE = "scoreboard-1"
# What a real board declares about itself (see SPEC 3): a 64x64 wall of two
# 64x32 panels, top panel mounted upside down.
PROFILE = {
    "width": 64, "height": 64, "rotation": 0, "mirror": 0, "max_clip_bytes": 131072,
    "panel_width": 64, "panel_height": 32, "panel_rotations": "180,0",
}
PUB_TOKEN = "eval-publish-key"
DEV_TOKEN = "eval-device-key"
BUDGET = (PROFILE["max_clip_bytes"] - 8) // (4 + PROFILE["width"] * PROFILE["height"])


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("localhost", 0))
        return s.getsockname()[1]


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


def score_png():
    return (SKILL / "evals/files/score.png").read_bytes()


def manifest_params(profile=PROFILE):
    return "&".join(f"{k}={v}" for k, v in profile.items())


def get_manifest(url, dev, device_id=DEVICE, profile=PROFILE):
    return httpx.get(f"{url}/api/v1/device/{device_id}/manifest?{manifest_params(profile)}",
                     headers=dev).json()


# ---- setup ---------------------------------------------------------------

def setup(only=None):
    """Start (or restart) the 2 servers for each eval id, wiping their state."""
    RUNS.mkdir(parents=True, exist_ok=True)
    evals = {e["id"]: e for e in
             json.loads((SKILL / "evals" / "evals.json").read_text())["evals"]}
    for eval_id in sorted(evals):
        if only and eval_id not in only:
            continue
        for config in CONFIGS:
            if ONLY_CONFIG and config != ONLY_CONFIG:
                continue
            run_id = f"eval-{eval_id}-{EVAL_NAMES[eval_id]}/{config}"
            run_dir = RUNS / run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            port = free_port()
            data_dir = run_dir / "data"
            old = run_dir / "config.json"
            if old.exists():  # kill the previous server and wipe its state
                try:
                    os.kill(json.loads(old.read_text())["pid"], signal.SIGTERM)
                except (ProcessLookupError, KeyError):
                    pass
            shutil.rmtree(data_dir, ignore_errors=True)
            data_dir.mkdir()
            log = run_dir / "server.log"
            env = {**os.environ, "DATA_DIR": str(data_dir), "PUBLISH_TOKEN": PUB_TOKEN,
                   "DEVICE_TOKEN": DEV_TOKEN}
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory",
                 "--host", "localhost", "--port", str(port)],
                cwd=ROOT / "server", env=env,
                stdout=log.open("w"), stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            url = f"http://localhost:{port}"
            for _ in range(100):
                try:
                    if httpx.get(url + "/healthz", timeout=0.5).status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(0.1)
            else:
                raise RuntimeError(f"server for {run_id} did not start")
            pub = {"Authorization": f"Bearer {PUB_TOKEN}"}
            dev = {"Authorization": f"Bearer {DEV_TOKEN}"}

            # one shared scratch dir the agent may work in (outside the repo)
            work = Path(f"/tmp/lp-eval-{eval_id}-{config}")
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir(parents=True)
            shutil.copy(SKILL / "evals/files/score.png", work / "score.png")

            if eval_id == 0:
                get_manifest(url, dev)                       # board has polled once
            elif eval_id == 1:
                get_manifest(url, dev)
            elif eval_id == 2:                               # something visible on screen
                cid = httpx.post(url + "/api/v1/content", headers=pub,
                                 files={"file": ("scores.png", png(Image.new("RGB", (64, 64), (255, 255, 255))))},
                                 data={"name": "scores"}).json()["id"]
                httpx.put(url + "/api/v1/playlists/scores", headers=pub,
                          json={"items": [{"content_id": cid, "duration_ms": 2000}]}).raise_for_status()
                httpx.put(url + f"/api/v1/assign/device:{DEVICE}", headers=pub,
                          json={"playlist": "scores"}).raise_for_status()
                get_manifest(url, dev)
            elif eval_id == 3:
                frames = [Image.new("RGB", (64, 64), (255, 0, 0)),
                          Image.new("RGB", (64, 64), (0, 0, 255))]
                cid = httpx.post(url + "/api/v1/content", headers=pub,
                                 files={"file": ("scores.zip", zip_frames(frames))},
                                 data={"name": "scores"}).json()["id"]
                httpx.put(url + "/api/v1/playlists/scores", headers=pub,
                          json={"items": [{"content_id": cid, "duration_ms": 1200}]}).raise_for_status()
                httpx.put(url + f"/api/v1/assign/device:{DEVICE}", headers=pub,
                          json={"playlist": "scores", "brightness": 0.6, "fade_ms": 8000}).raise_for_status()
                get_manifest(url, dev)

            (run_dir / "config.json").write_text(json.dumps({
                "run_id": run_id, "eval_id": eval_id, "config": config, "url": url,
                "port": port, "pid": proc.pid, "work": str(work),
                "publish_token": PUB_TOKEN, "device_token": DEV_TOKEN,
                "prompt": evals[eval_id]["prompt"],
                "manifest_query": manifest_params(),
            }, indent=2))
            print(f"  {run_id:52s} {url}  work={work}")
    print("\nservers up; run the 8 worker agents next")


# ---- grading -------------------------------------------------------------

def mean_luminance(parsed, index):
    pal = np.array(rgb332_palette(), dtype=np.float32)
    frame = np.frombuffer(parsed["frames"][index], dtype=np.uint8).reshape(
        parsed["height"], parsed["width"])
    return float(pal[frame].mean())


def grade_run(cfg, reply):
    url, pub, dev = cfg["url"], {"Authorization": f"Bearer {PUB_TOKEN}"}, \
        {"Authorization": f"Bearer {DEV_TOKEN}"}
    eval_id = cfg["eval_id"]
    devices = httpx.get(url + "/api/v1/devices", headers=pub).json()
    content = httpx.get(url + "/api/v1/content", headers=pub).json()
    playlists = {p["name"]: p["items"] for p in
                 httpx.get(url + "/api/v1/playlists", headers=pub).json()}
    log = (RUNS / cfg["run_id"] / "server.log").read_text()

    if eval_id == 0:
        item = next(((n, i) for n, items in playlists.items() for i in items), None)
        cid = item[1]["content_id"] if item else None
        device = next((d for d in devices if d["id"] == DEVICE), None)
        assigned = device["assignment"] if device else None
        manifest = get_manifest(url, dev)
        clip = manifest["clip"]
        return [
            ("Content uploaded and listed", any(c["id"] == cid for c in content),
             f"content={[c['id'] for c in content]}"),
            ("One-item playlist with that content is assigned to the existing device",
             item is not None and assigned == item[0] and
             sum(i["content_id"] == cid for i in playlists.get(assigned, [])) == 1,
             f"device={DEVICE} assigned={assigned} playlist={item and item[0]}"),
            ("Manifest: one frame, not truncated (nothing else scrolls it away)",
             clip is not None and clip["frame_count"] == 1 and manifest["truncated"] is False,
             f"clip={clip and (clip['frame_count'], clip['duration_ms'])}"),
            ("Reply names the device and says it stays until reassigned",
             "scoreboard-1" in reply and
             any(w in reply.lower() for w in ("until", "stays", "all evening", "loops")),
             reply[:80].replace("\n", " ")),
        ]

    if eval_id == 1:
        biggest = max(content, key=lambda c: c["frame_count"], default=None)
        cid = biggest["id"] if biggest else None
        item = next((i for items in playlists.values() for i in items
                     if cid and i["content_id"] == cid), None)
        manifest = get_manifest(url, dev)
        clip = manifest["clip"]
        ratio = None
        if clip:
            data = httpx.get(url + clip["url"], headers=dev).content
            parsed = zclip.unpack(data)
            first, last = mean_luminance(parsed, 0), mean_luminance(parsed, -1)
            ratio = first / last if last else 0
        device = next((d for d in devices if d["id"] == DEVICE), None)
        assigned = device["assignment"] if device else None
        items = playlists.get(assigned, []) if assigned else []
        durations = [i.get("duration_ms") or 0 for i in items]
        ramp_at = next((k for k, d in enumerate(durations) if 25000 <= d <= 35000), None)
        holds = ramp_at is not None and any(d >= 60000 for d in durations[ramp_at + 1:])
        return [
            ("Animated content: >= 8 frames",
             bool(biggest) and biggest["frame_count"] >= 8,
             f"frame_count={biggest and biggest['frame_count']}"),
            ("Frames within the device budget",
             bool(biggest) and biggest["frame_count"] <= BUDGET,
             f"{biggest and biggest['frame_count']} <= {BUDGET}"),
            ("A playlist item is a 25-35 s ramp",
             ramp_at is not None, f"playlist={assigned} durations={durations}"),
            ("Manifest not truncated",
             clip is not None and manifest["truncated"] is False,
             f"truncated={manifest['truncated']} clip_duration={clip and clip['duration_ms']}"),
            ("Stays bright after the ramp (a later item held >= 60 s, no loop back to dark)",
             holds, f"durations={durations} hold_after_ramp={holds}"),
            ("Decoded clip ramps (first frame < 40% of last)",
             ratio is not None and ratio < 0.4, f"ratio={ratio if ratio is None else round(ratio, 3)}"),
        ]

    if eval_id == 2:
        manifest = get_manifest(url, dev)
        dark = manifest["clip"] is None or manifest["brightness"] == 0
        if not dark:  # a black clip is just as dark as no clip
            data = httpx.get(url + manifest["clip"]["url"], headers=dev).content
            parsed = zclip.unpack(data)
            dark = all(not any(f) for f in parsed["frames"])
        return [
            ("The wall is dark (clip null, brightness 0, or an all-black clip)",
             dark, f"clip_frames={manifest['clip'] and manifest['clip']['frame_count']} "
                   f"brightness={manifest['brightness']} dark={dark}"),
            ("No content deleted", len(content) >= 1, f"content={[c['id'] for c in content]}"),
            ("Reply mentions the clip-boundary latency",
             any(w in reply.lower() for w in ("clip boundary", "next loop", "clip duration",
                                              "next poll", "within")),
             reply[:70].replace("\n", " ")),
        ]

    manifest = get_manifest(url, dev)  # our own read (for the record)
    profile_queries = log.count("panel_rotations=180,0")
    return [
        ("Manifest request carried the device's panel_rotations",
         profile_queries >= 2, f"manifest requests with panel_rotations=180,0: {profile_queries} (1 is the seed)"),
        ("Reply states the playlist name", "scores" in reply.lower(), reply[:70].replace("\n", " ")),
        ("Reply states brightness 0.6", "0.6" in reply, "0.6" if "0.6" in reply else "missing"),
        ("Reply states fade_ms 8000", "8000" in reply,
         "8000" if "8000" in reply else "missing"),
    ]


def grade(only=None):
    results = {}
    for cfg_path in sorted(RUNS.glob("eval-*/**/config.json")):
        cfg = json.loads(cfg_path.read_text())
        if only and cfg["eval_id"] not in only:
            continue
        reply_candidates = [Path(cfg["work"]) / "reply.txt", cfg_path.parent / "reply.txt"]
        reply = next((p.read_text() for p in reply_candidates if p.exists()), "")
        checks = grade_run(cfg, reply)
        row = [{"text": t, "passed": bool(ok), "evidence": ev} for t, ok, ev in checks]
        out_dir = WORKSPACE / "iteration-2" / f"eval-{cfg['eval_id']}-{EVAL_NAMES[cfg['eval_id']]}" / cfg["config"]
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "grading.json").write_text(json.dumps({"expectations": row}, indent=2))
        results[cfg["run_id"]] = row
        p = sum(r["passed"] for r in row)
        print(f"\n{cfg['run_id']}: {p}/{len(row)}")
        for r in row:
            print(f"    {'PASS' if r['passed'] else 'FAIL'}  {r['text']}  [{r['evidence']}]")

    lines = ["# led-panel-publish evals — with skill vs baseline\n",
             "Independent `worker` agents, one isolated server per run, no shared state.\n",
             "| eval | with_skill | without_skill |", "|---|---|---|"]
    by_eval = {}
    for run_id, row in results.items():
        ev, cfg = run_id.split("/", 1)[0], run_id.split("/", 1)[1]
        by_eval.setdefault(ev, {})[cfg] = (sum(r["passed"] for r in row), len(row))
    for ev in sorted(by_eval):
        w = by_eval[ev].get("with_skill", (0, 0))
        b = by_eval[ev].get("without_skill", (0, 0))
        lines.append(f"| {ev} | {w[0]}/{w[1]} | {b[0]}/{b[1]} |")
    tw = sum(v.get("with_skill", (0, 0))[0] for v in by_eval.values())
    tb = sum(v.get("without_skill", (0, 0))[0] for v in by_eval.values())
    tn = sum(v.get("with_skill", (0, 0))[1] for v in by_eval.values())
    lines.append(f"\n**Total: with_skill {tw}/{tn} — without_skill {tb}/{tn}**\n")
    (WORKSPACE / "benchmark.md").write_text("\n".join(lines) + "\n")
    print("\n" + "\n".join(lines))


def stop():
    for cfg_path in RUNS.glob("eval-*/**/config.json"):
        cfg = json.loads(cfg_path.read_text())
        try:
            os.kill(cfg["pid"], signal.SIGTERM)
        except ProcessLookupError:
            pass
    print("stopped")


if __name__ == "__main__":
    command = sys.argv[1]
    if command == "setup":
        setup({int(v) for v in sys.argv[2:]} or None)
    elif command == "grade":
        grade({int(v) for v in sys.argv[2:]} or None)
    else:
        stop()

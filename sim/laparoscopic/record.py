"""Record a run of the learned policy (or the expert) to an MP4.

Renders the endoscopic view with PyBullet's software rasteriser, so this works
on a CPU-only machine, and encodes the frames with ffmpeg.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile

import numpy as np
from PIL import Image

import env as env_module
import expert as expert_module
import policy as policy_module


def run(which: str, seed: int, out_mp4: str, fps: int = 20, width: int = 640,
        height: int = 480, artifacts: str = "artifacts"):
    env = env_module.TransferEnv(seed=seed, render=True, width=width, height=height,
                                 randomize=True)
    frames = []

    def capture(e, _step):
        frames.append(e.render_frame())

    if which == "expert":
        result = expert_module.run_episode(env, on_step=capture)
    else:
        params, norm, meta = policy_module.load(os.path.join(artifacts, "policy_bc.npz"))
        use_prev = bool(meta.get("use_prev", True))
        obs = env.reset()
        prev = np.zeros(policy_module.ACT_DIM)
        result = {"success": False, "steps": 0}
        for step in range(1, env_module.MAX_STEPS + 1):
            action = policy_module.act(params, norm(policy_module.features(obs, prev, use_prev)))
            prev = action
            obs, _, done, info = env.step(action)
            frames.append(env.render_frame())
            result = {"success": bool(env.success()), "steps": step}
            if done:
                break
        result["placement_error_mm"] = 1000.0 * env.placement_error()
        result["max_rcm_error_mm"] = 1000.0 * env.max_rcm_error

    tmp = tempfile.mkdtemp(prefix="lap-video-")
    for i, frame in enumerate(frames):
        Image.fromarray(frame).save(os.path.join(tmp, f"f{i:05d}.png"))
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps),
         "-i", os.path.join(tmp, "f%05d.png"), "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", out_mp4],
        check=True,
    )
    # A contact sheet makes the run reviewable without playing the video.
    if frames:
        picks = [frames[0], frames[len(frames) // 3], frames[2 * len(frames) // 3], frames[-1]]
        sheet = Image.new("RGB", (width * 2, height * 2), "white")
        for i, frame in enumerate(picks):
            sheet.paste(Image.fromarray(frame), ((i % 2) * width, (i // 2) * height))
        sheet.save(os.path.join(artifacts, f"frames_{which}.png"))
    env.close()
    return {"policy": which, "seed": seed, "frames": len(frames), **result}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--policy", default="learned", choices=["learned", "expert", "both"])
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="artifacts")
    args = ap.parse_args()
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(args.out, exist_ok=True)
    results = []
    which = ["expert", "learned"] if args.policy == "both" else [args.policy]
    for name in which:
        path = os.path.join(args.out, f"transfer_{name}.mp4")
        results.append(run(name, args.seed, path, artifacts=args.out))
        print(results[-1], path)
    with open(os.path.join(args.out, "record.json"), "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=2)


if __name__ == "__main__":
    main()

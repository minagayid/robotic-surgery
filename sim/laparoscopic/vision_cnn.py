"""Convolutional vision policy for the transfer task (optional, CPU-only).

This is the second vision experiment in the repository, after the linear
read-out in ``vision_baseline.py``. It exists to answer one question: does the
vision policy's failure come from the model or from the data? The answer, as
measured, is mostly the data.

Method, all on CPU:

* demonstrations are noisy expert rollouts rendered through the endoscope
  camera (action noise 0.2, as in ``train_bc.py``);
* the observation is the rendered frame box-averaged to 60x80 and cropped to
  the work box, so a 40x54x3 image;
* the model is a small convolutional encoder (16-32-32 channels, 64-unit head,
  tanh output) trained with Adam on mean squared action error;
* evaluation is closed loop in the environment on seeds nothing was fitted on.

Torch is an optional extra, not a core dependency: ``pip install -e ".[vision]"``.
Without it this script exits with a message and the rest of the repository is
unaffected.

Measured 2026-12-22, 60 demonstrations, 60 epochs (about 80 s on one CPU core),
16 closed-loop episodes per block:

| Demonstrations | Block 700-715 | Block 800-815 | Mean placement error |
|---|---|---|---|
| seed A (episodes 100-159) | 9/16 | 10/16 | 10.2 / 19.1 mm |
| seed B (episodes 600-659) | 1/16 | 6/16 | 12.3 / 11.0 mm |
| Linear read-out of the same frames, four seeds | 1-3/16 | - | 30-43 mm |
| State-only policy of ``train_bc.py`` | 40/40 (seeds 600-639) | - | 2.15 mm |

What the numbers say:

* The convolutional encoder is worth roughly three to five times the linear
  read-out on the same frames and the same demonstrations (9-10 against 1-3 of
  16), which is what a nonlinearity buys on a task with discrete phase changes.
* The demonstration seed still dominates: the same recipe with a different
  sixty demonstrations lands at 1 and 6 of 16. That is the same instability the
  linear model showed, only shifted upward, so the bottleneck is the data, not
  the architecture.
* The failures are precision failures, not blindness: mean placement error on
  the weak seed is 11-12 mm against a 3 mm success radius, so the policy gets
  the block to the right part of the pad and misses the tolerance.

Two things that did not help, both measured: one DAgger round on top of the
60-epoch model dropped it from 9/16 to 2/16, and 120 demonstrations trained for
only 35 epochs reached 0/16 at 21-29 mm, i.e. undertrained rather than
overfitted.

Nothing here is a controller. The state-only policy remains the result that
works; this is an experiment with its numbers written down.

Every checkpoint records both seeds - which demonstrations it saw and which
initialization it started from - because the second one moves the result as much
as the first. ``--runs N`` trains N models with different training seeds and
reports the distribution rather than a single sample.

Usage:
    python3 vision_cnn.py --episodes 60 --epochs 60 --eval-episodes 16
    python3 vision_cnn.py --episodes 60 --epochs 60 --runs 4 --eval-blocks 700,800
"""

from __future__ import annotations

import argparse
import json
import os
import time

import numpy as np

import env as env_module
import expert as expert_module

WIDTH, HEIGHT = 160, 120
GRID = (60, 80)
CROP_Y, CROP_X = 10, 13


def frame_features(frame: np.ndarray) -> np.ndarray:
    """Box-average a rendered frame to GRID and crop it to the work box."""
    h, w = GRID
    fy, fx = frame.shape[0] // h, frame.shape[1] // w
    small = frame[:fy * h, :fx * w].reshape(h, fy, w, fx, 3).mean(axis=(1, 3))
    return small[CROP_Y:-CROP_Y, CROP_X:-CROP_X].astype(np.uint8)


def collect(episodes: int, seed0: int, sigma: float, rng: np.random.Generator,
            success_only: bool = False):
    """Demonstrations from the scripted expert, optionally only successful ones.

    With action noise the expert itself fails often (89 of 150 rollouts at sigma
    0.2), and a failed rollout is a trajectory where the phase machine is stuck
    or recovering. ``success_only`` drops those, which is the control that
    separates "more data" from "more bad data".
    """
    frames, acts = [], []
    kept = 0
    for i in range(episodes):
        env = env_module.TransferEnv(seed=seed0 + i, render=True, width=WIDTH,
                                     height=HEIGHT, randomize=True)
        ex = expert_module.ExpertPolicy()
        ex.reset()
        obs = env.reset()
        ep_frames, ep_acts = [], []
        for step in range(1, env_module.MAX_STEPS + 1):
            action = ex.act(obs, env.jaw, step)
            ep_frames.append(frame_features(env.render_frame()))
            ep_acts.append(action.astype(np.float32))
            used = action
            if sigma > 0.0:
                used = np.clip(action + rng.normal(0.0, sigma, 4), -1.0, 1.0)
            obs, _, _, info = env.step(used)
            if info["success"] or ex.done:
                break
        if not success_only or env.success():
            frames.extend(ep_frames)
            acts.extend(ep_acts)
            kept += 1
        env.close()
    print(f"  kept {kept} of {episodes} rollouts", flush=True)
    return np.stack(frames), np.stack(acts)


def _torch():
    try:
        import torch
    except ImportError as exc:  # pragma: no cover - only without the extra
        raise SystemExit(
            "vision_cnn needs torch, which is an optional extra here: "
            'pip install -e ".[vision]"'
        ) from exc
    return torch


def build_net(h: int, w: int, hidden: int = 64):
    torch = _torch()
    nn = torch.nn

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            conv = nn.Sequential(
                nn.Conv2d(3, 16, 5, stride=2, padding=2), nn.ReLU(),
                nn.Conv2d(16, 32, 3, stride=2, padding=1), nn.ReLU(),
                nn.Conv2d(32, 32, 3, stride=2, padding=1), nn.ReLU(),
                nn.Flatten(),
            )
            with torch.no_grad():
                flat = conv(torch.zeros(1, 3, h, w)).shape[1]
            self.body = nn.Sequential(conv, nn.Linear(flat, hidden), nn.ReLU(),
                                      nn.Linear(hidden, 4), nn.Tanh())

        def forward(self, x):
            return self.body(x)

        def act(self, frame: np.ndarray) -> np.ndarray:
            with torch.no_grad():
                x = torch.from_numpy(frame.astype(np.float32) / 255.0).permute(2, 0, 1)[None]
                return self(x)[0].numpy().clip(-1.0, 1.0)

    return Net()


def train_net(net, frames: np.ndarray, acts: np.ndarray, epochs: int, seed: int = 0,
              batch: int = 128, lr: float = 1e-3, state: dict | None = None) -> dict:
    """Train for ``epochs`` more epochs, optionally continuing a saved state.

    ``state`` carries the optimizer, the generator and the epoch count, so a run
    split across several invocations is the same run: this sandbox has one CPU
    core and a per-invocation time limit, and a 300-episode set needs more than
    one of them.
    """
    torch = _torch()
    torch.manual_seed(seed)
    # keep the frames as uint8 and scale them per batch: a 300-episode set is
    # 60k frames, and a float32 copy of that does not fit in the memory this
    # experiment is meant to run in
    x = torch.from_numpy(np.ascontiguousarray(frames))
    y = torch.from_numpy(np.asarray(acts, dtype=np.float32))
    opt = torch.optim.Adam(net.parameters(), lr=lr)
    loss_fn = torch.nn.MSELoss()
    gen = torch.Generator().manual_seed(seed)
    done = 0
    if state is not None:
        opt.load_state_dict(state["opt"])
        gen.set_state(state["gen"])
        done = int(state["epochs"])
    n = len(x)
    for epoch in range(epochs):
        order = torch.randperm(n, generator=gen)
        total = 0.0
        for start in range(0, n, batch):
            idx = order[start:start + batch]
            xb = x[idx].float().div_(255.0).permute(0, 3, 1, 2)
            opt.zero_grad()
            loss = loss_fn(net(xb), y[idx])
            loss.backward()
            opt.step()
            total += float(loss) * len(idx)
        if (epoch + 1) % 20 == 0 or epoch + 1 == epochs:
            print(f"  epoch {done + epoch + 1} loss {total / n:.5f}", flush=True)
    return {"opt": opt.state_dict(), "gen": gen.get_state(), "epochs": done + epochs}


def evaluate(net, episodes: int, seed0: int) -> dict:
    successes, errors = 0, []
    for i in range(episodes):
        env = env_module.TransferEnv(seed=seed0 + i, render=True, width=WIDTH,
                                     height=HEIGHT, randomize=True)
        env.reset()
        for step in range(1, env_module.MAX_STEPS + 1):
            _, _, done, _ = env.step(net.act(frame_features(env.render_frame())))
            if done:
                break
        successes += int(env.success())
        errors.append(1000.0 * env.placement_error())
        env.close()
    return {"episodes": episodes, "success": successes,
            "success_rate": round(successes / episodes, 3),
            "mean_placement_error_mm": round(float(np.mean(errors)), 1)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=60)
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--demo-noise", type=float, default=0.2)
    ap.add_argument("--success-only", action="store_true",
                    help="keep only rollouts the expert completed")
    ap.add_argument("--runs", type=int, default=1,
                    help="train this many models with different training seeds and report "
                         "the distribution; one run is a sample, not a result")
    ap.add_argument("--eval-episodes", type=int, default=16)
    ap.add_argument("--eval-seed0", type=int, default=700)
    ap.add_argument("--eval-blocks", default=None,
                    help="comma-separated block starts, e.g. 700,800; overrides --eval-seed0")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--cache", default=None,
                    help="npz file of collected frames and actions, reused across runs")
    ap.add_argument("--collect-only", action="store_true",
                    help="collect (or reuse) the demonstrations and stop")
    ap.add_argument("--resume", action="store_true",
                    help="continue training the checkpoint already at --model-path")
    ap.add_argument("--model-path", default=None, help="where to save or resume the weights")
    ap.add_argument("--report", default=None, help="where to write the run report")
    args = ap.parse_args()

    _torch()
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs("artifacts", exist_ok=True)
    t0 = time.time()
    rng = np.random.default_rng(4242 + args.seed)

    if args.cache and os.path.exists(args.cache):
        cached = np.load(args.cache)
        frames, acts = cached["frames"], cached["acts"]
        print(f"reused {args.cache}: {frames.shape}", flush=True)
    else:
        frames, acts = collect(args.episodes, seed0=100 + args.seed, sigma=args.demo_noise,
                               rng=rng, success_only=args.success_only)
        if args.cache:
            np.savez_compressed(args.cache, frames=frames, acts=acts)
            print(f"wrote {args.cache}: {frames.shape}", flush=True)
    if args.collect_only:
        return
    blocks = ([int(b) for b in args.eval_blocks.split(",")] if args.eval_blocks
              else [args.eval_seed0])
    runs = []
    for r in range(args.runs):
        train_seed = args.seed + r
        model_path = args.model_path
        if model_path and args.runs > 1:
            model_path = model_path.replace(".pt", f"_seed{train_seed}.pt")
        net = build_net(frames.shape[1], frames.shape[2])
        state = None
        if args.resume and model_path and os.path.exists(model_path):
            import torch
            ckpt = torch.load(model_path)
            net.load_state_dict(ckpt["model"])
            state = ckpt
            print(f"resumed {model_path} at {ckpt['epochs']} epochs", flush=True)
        state = train_net(net, frames, acts, args.epochs, seed=train_seed, state=state)
        if model_path:
            import torch
            # the artifact records both seeds: which demonstrations it saw and
            # which initialization it started from, because the second one moves
            # the result as much as the first
            torch.save({"model": net.state_dict(), **state,
                        "train_seed": train_seed, "demo_seed0": 100 + args.seed,
                        "episodes": args.episodes, "epochs": state["epochs"]}, model_path)
        results = {f"block_{b}": evaluate(net, args.eval_episodes, b) for b in blocks}
        runs.append({"train_seed": train_seed, "results": results})
        print(json.dumps(runs[-1]), flush=True)

    report = {"episodes": args.episodes, "epochs": args.epochs, "frames": int(len(frames)),
              "demo_noise": args.demo_noise, "demo_seed0": 100 + args.seed,
              "success_only": args.success_only,
              "eval_blocks": [[b, b + args.eval_episodes - 1] for b in blocks],
              "runs": runs, "seconds": round(time.time() - t0, 1)}
    print(json.dumps(report, indent=2))
    if args.runs > 1:
        per_block: dict[str, list[int]] = {}
        for run in runs:
            for key, value in run["results"].items():
                per_block.setdefault(key, []).append(value["success"])
        report["distribution"] = {
            key: {"successes": v, "min": min(v), "max": max(v),
                  "mean": round(sum(v) / len(v), 2)} for key, v in per_block.items()}
        print(json.dumps(report["distribution"], indent=2))

    out = args.report or os.path.join("artifacts", "vision_cnn.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print("wrote", out)


if __name__ == "__main__":
    main()

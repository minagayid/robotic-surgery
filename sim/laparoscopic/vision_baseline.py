"""Vision-only baseline for the transfer task: what a linear read-out of the
endoscope frames reaches, and why it is not enough.

This is an analysis script, not a shipped controller. It exists because the
repository had no vision-based policy at all: every learned policy here reads
the 11-number state, and the learning pipeline's policy is nearest-neighbour
retrieval over mock records. This script closes that gap as far as a
dependency-free linear model can, and records the ceiling it hits.

Method, all on CPU and with no framework:

* demonstrations are expert rollouts in ``env.TransferEnv`` with action noise
  (recovery data, as in ``train_bc.py``);
* the observation is the rendered frame from the endoscope camera, box-averaged
  to 60x80 and cropped to the work box, which is about 6,700 numbers;
* the policy is a fixed random projection to 1024 dimensions and a ridge
  read-out fitted in closed form, which is the strongest linear model available
  without a framework;
* evaluation is closed loop in the environment on seeds nothing was fitted on.

Measured 2026-12-22 on one CPU core, 30 demonstration episodes and 16
closed-loop episodes (seeds 700-715), four different demonstration seeds:

| Model | Closed-loop success | Mean placement error |
|---|---|---|
| Linear read-out, 60x80 frames | 1-3 of 16 | 30-43 mm |
| The same model, one earlier crop variant | 7 of 16 | 34 mm |
| State-only policy of ``train_bc.py`` | 40/40 (seeds 600-639) | 2.15 mm |

The spread across seeds is the first result: this is not a policy that either
works or does not, it is a policy whose behaviour depends on which 30
demonstrations it saw and on details as small as where the crop falls.

The failures are not near misses: the block is usually never picked up. Two
causes are visible in the numbers rather than inferred. At a 15x20 grid the 10 mm block is
under two pixels and an exploratory run of the same model never picked it up at
all (0 of 20, mean placement error equal to the pad separation, i.e. the block
never left the source pad). At 60x80 the block is about five pixels, the policy reaches it and sometimes completes, and the
remaining failures come from the phase boundaries: a linear model averages the
expert's discrete switches (open, descend, close, lift, carry, lower, release)
into one smooth command, so the jaws close on the way down and the block is
knocked off its pad. Iterative relabelling does not fix that, because the fix
would be a nonlinearity the model does not have.

What would move it: a convolutional encoder trained end to end, which needs a
framework this repository deliberately does not depend on, or a camera with
enough resolution that the block is a stable shape rather than five pixels, or
several hundred demonstrations. None of those is a flag on this script.

Usage:
    python3 vision_baseline.py --episodes 30 --eval-episodes 16
    python3 vision_baseline.py --episodes 30 --eval-episodes 16 --dagger 2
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
FEAT = (60, 80)
PROJ_DIM = 1024
RIDGE = 1.0


def frame_features(frame: np.ndarray, grid: tuple[int, int] = FEAT) -> np.ndarray:
    """Box-average a rendered frame to ``grid`` and crop it to the work box.

    The crop keeps the pads and the instrument and throws away the walls, which
    is where the resolution budget would otherwise go.
    """
    h, w = grid
    H, W = frame.shape[:2]
    fy, fx = H // h, W // w
    small = frame[:fy * h, :fx * w].reshape(h, fy, w, fx, 3).mean(axis=(1, 3))
    cy, cx = max(1, h // 6), max(1, w // 6)
    return small[cy:-cy, cx:-cx].reshape(-1).astype(np.float32) / 255.0


class LinearVisionPolicy:
    """Fixed random projection plus a ridge read-out, fitted in closed form."""

    def __init__(self, dim: int = PROJ_DIM, seed: int = 0,
                 grid: tuple[int, int] = FEAT):
        self.rng = np.random.default_rng(seed)
        self.dim = dim
        self.grid = grid
        self.proj: np.ndarray | None = None
        self.weights: np.ndarray | None = None

    def fit(self, x: np.ndarray, y: np.ndarray) -> "LinearVisionPolicy":
        self.proj = self.rng.normal(0.0, 1.0 / np.sqrt(x.shape[1]),
                                    size=(x.shape[1], self.dim)).astype(np.float32)
        z = x @ self.proj
        a = np.concatenate([z, np.ones((len(z), 1), np.float32)], axis=1)
        self.weights = np.linalg.solve(a.T @ a + RIDGE * np.eye(a.shape[1]), a.T @ y)
        return self

    def act(self, frame: np.ndarray) -> np.ndarray:
        z = frame_features(frame, self.grid).reshape(1, -1) @ self.proj
        a = np.concatenate([z, np.ones((1, 1), np.float32)], axis=1)
        return np.clip(a @ self.weights, -1.0, 1.0)[0]


def collect(episodes: int, seed0: int, sigma: float, rng: np.random.Generator,
            grid: tuple[int, int] = FEAT):
    xs, ys = [], []
    for i in range(episodes):
        env = env_module.TransferEnv(seed=seed0 + i, render=True, width=WIDTH,
                                     height=HEIGHT, randomize=True)
        ex = expert_module.ExpertPolicy()
        ex.reset()
        obs = env.reset()
        for step in range(1, env_module.MAX_STEPS + 1):
            action = ex.act(obs, env.jaw, step)
            xs.append(frame_features(env.render_frame(), grid))
            ys.append(action.copy())
            used = action
            if sigma > 0.0:
                used = np.clip(action + rng.normal(0.0, sigma, 4), -1.0, 1.0)
            obs, _, _, info = env.step(used)
            if info["success"] or ex.done:
                break
        env.close()
    return np.asarray(xs), np.asarray(ys)


def dagger_round(policy: LinearVisionPolicy, episodes: int, seed0: int, beta: float,
                 rng: np.random.Generator, grid: tuple[int, int] = FEAT):
    xs, ys = [], []
    for i in range(episodes):
        env = env_module.TransferEnv(seed=seed0 + i, render=True, width=WIDTH,
                                     height=HEIGHT, randomize=True)
        ex = expert_module.ExpertPolicy()
        ex.reset()
        obs = env.reset()
        for step in range(1, env_module.MAX_STEPS + 1):
            expert_action = ex.act(obs, env.jaw, step)
            frame = env.render_frame()
            xs.append(frame_features(frame, grid))
            ys.append(expert_action.copy())
            used = expert_action if rng.random() < beta else policy.act(frame)
            obs, _, _, info = env.step(used)
            if info["success"] or ex.done:
                break
        env.close()
    return np.asarray(xs), np.asarray(ys)


def evaluate(policy: LinearVisionPolicy, episodes: int, seed0: int) -> dict:
    successes, errors, steps = 0, [], []
    for i in range(episodes):
        env = env_module.TransferEnv(seed=seed0 + i, render=True, width=WIDTH,
                                     height=HEIGHT, randomize=True)
        env.reset()
        for step in range(1, env_module.MAX_STEPS + 1):
            _, _, done, _ = env.step(policy.act(env.render_frame()))
            if done:
                break
        successes += int(env.success())
        errors.append(1000.0 * env.placement_error())
        steps.append(step)
        env.close()
    return {"episodes": episodes, "success": successes,
            "success_rate": round(successes / episodes, 3),
            "mean_placement_error_mm": round(float(np.mean(errors)), 1),
            "median_steps": float(np.median(steps))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=30)
    ap.add_argument("--eval-episodes", type=int, default=16)
    ap.add_argument("--eval-seed0", type=int, default=700)
    ap.add_argument("--demo-noise", type=float, default=0.2)
    ap.add_argument("--dagger", type=int, default=0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--grid", default="60x80",
                    help="feature grid for the frame, e.g. 60x80 or 15x20")
    args = ap.parse_args()

    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    gh, gw = (int(v) for v in args.grid.lower().split("x"))
    grid = (gh, gw)
    rng = np.random.default_rng(4242 + args.seed)
    t0 = time.time()

    x, y = collect(args.episodes, seed0=100 + args.seed, sigma=args.demo_noise, rng=rng,
                   grid=grid)
    policy = LinearVisionPolicy(seed=args.seed, grid=grid).fit(x, y)
    report = {"episodes": args.episodes, "samples": int(len(x)), "grid": args.grid,
              "features": int(x.shape[1]), "rounds": [],
              "eval_block": [args.eval_seed0, args.eval_seed0 + args.eval_episodes - 1]}
    report["rounds"].append({"name": "linear", **evaluate(policy, args.eval_episodes,
                                                         args.eval_seed0)})
    print(json.dumps(report["rounds"][-1]), flush=True)

    for r in range(args.dagger):
        nx, ny = dagger_round(policy, args.episodes // 2, seed0=300 + 40 * r + args.seed,
                             beta=0.5, rng=rng, grid=grid)
        x = np.concatenate([x, nx])
        y = np.concatenate([y, ny])
        policy = LinearVisionPolicy(seed=args.seed, grid=grid).fit(x, y)
        score = evaluate(policy, args.eval_episodes, args.eval_seed0)
        report["rounds"].append({"name": f"dagger{r + 1}", "samples": int(len(x)), **score})
        print(json.dumps(report["rounds"][-1]), flush=True)

    report["seconds"] = round(time.time() - t0, 1)
    report["note"] = ("A linear read-out of the rendered frames does not close this "
                      "loop; see the module docstring and docs/LAPAROSCOPIC_SIM.md.")
    out = os.path.join("artifacts", "vision_baseline.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print("wrote", out, "in", report["seconds"], "s")


if __name__ == "__main__":
    main()

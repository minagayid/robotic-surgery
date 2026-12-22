"""Measure a learned policy across both engines, and train one against the port.

The two environments in this repository share an observation and action
interface, which is what makes a cross-engine measurement possible at all. This
script runs a policy trained in one engine in both, and can train a fresh policy
against the MuJoCo port with the same recipe the PyBullet policy used.

    python3 sim/mujoco/transfer.py --engines mujoco,pybullet --episodes 40
    python3 sim/mujoco/transfer.py --train-on mujoco --out artifacts/policy_mujoco.npz

Measured 2026-12-23, seeds 600-639, 40 episodes per cell:

| Policy | In PyBullet | In the MuJoCo port |
|---|---|---|
| Trained in PyBullet (`policy_bc_recovery.npz`) | 40/40, 2.15 mm | 36/40, 6.62 mm |
| Trained in MuJoCo (`policy_mujoco.npz`) | 30/40, 16.09 mm | 40/40, 0.35 mm |

The training seed moves these numbers as much as the grasp does: see the
three-seed table in docs/MUJOCO_PORT.md, which is the comparison that isolates
the port's grasp mechanism.

Before the port's tip offset was fixed (see docs/MUJOCO_PORT.md), the
PyBullet-trained policy scored 0/40 in the port with a mean placement error of
59.76 mm - the pad separation, i.e. the block never left its pad.

Nothing here is a controller or a clinical claim. Both environments are
simulations of a block on a pad.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LAP = os.path.join(os.path.dirname(HERE), "laparoscopic")
sys.path.insert(0, LAP)
sys.path.insert(0, HERE)

import expert as expert_module  # noqa: E402
import policy as policy_module  # noqa: E402
import train_bc  # noqa: E402
from env import MAX_STEPS  # noqa: E402

DEFAULT_WEIGHTS = os.path.join(LAP, "artifacts", "policy_bc_recovery.npz")


def make_env(engine: str, seed: int, randomize: bool = True):
    if engine == "mujoco":
        from mj_env import MJTransferEnv
        return MJTransferEnv(seed=seed, render=False, randomize=randomize)
    from env import TransferEnv
    return TransferEnv(seed=seed, render=False, randomize=randomize)


def evaluate(params, norm, engine: str, episodes: int, seed0: int) -> dict:
    """Closed-loop episodes of a state-only policy in one engine."""
    successes, errors, steps = 0, [], []
    for i in range(episodes):
        env = make_env(engine, seed0 + i)
        obs = env.reset()
        prev = np.zeros(policy_module.ACT_DIM)
        for step in range(1, MAX_STEPS + 1):
            action = policy_module.act(
                params, norm(policy_module.features(obs, prev, use_prev=False)))
            prev = action
            obs, _, done, _ = env.step(action)
            if done:
                break
        successes += int(env.success())
        errors.append(1000.0 * env.placement_error())
        steps.append(step)
        env.close()
    return {"engine": engine, "episodes": episodes, "success": successes,
            "success_rate": round(successes / episodes, 3),
            "mean_placement_error_mm": round(float(np.mean(errors)), 2),
            "median_steps": float(np.median(steps))}


def collect(engine: str, episodes: int, seed0: int, sigma: float,
            rng: np.random.Generator):
    """Noisy expert demonstrations in one engine, as train_bc.py collects them."""
    observations, actions = [], []
    for i in range(episodes):
        env = make_env(engine, seed0 + i)
        expert = expert_module.ExpertPolicy()
        expert.reset()
        obs = env.reset()
        for step in range(1, MAX_STEPS + 1):
            action = expert.act(obs, env.jaw, step)
            observations.append(obs.copy())
            actions.append(action.copy())
            used = action
            if sigma > 0.0:
                used = np.clip(action + rng.normal(0.0, sigma, policy_module.ACT_DIM),
                               -1.0, 1.0)
            obs, _, _, info = env.step(used)
            if info["success"] or expert.done:
                break
        env.close()
    return np.asarray(observations), np.asarray(actions)


def train_on(engine: str, episodes: int, seed: int, sigma: float, out: str) -> dict:
    rng = np.random.default_rng(4242 + seed)
    obs, acts = collect(engine, episodes, seed0=100 + seed, sigma=sigma, rng=rng)
    norm = policy_module.RunningNorm(dim=policy_module.OBS_STATE_DIM)
    norm.fit(obs)
    params, history = train_bc.train(obs, acts, norm, seed=seed, epochs=150, lr=2e-3,
                                     hidden=64)
    policy_module.save(out, params, norm, extra={"use_prev": 0, "engine": 0 if engine ==
                                                 "pybullet" else 1, "episodes": episodes})
    return {"trained_on": engine, "episodes": episodes, "samples": int(len(obs)),
            "final_loss": round(history[-1], 5), "weights": out}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weights", default=DEFAULT_WEIGHTS)
    ap.add_argument("--engines", default="mujoco,pybullet")
    ap.add_argument("--episodes", type=int, default=40)
    ap.add_argument("--seed0", type=int, default=600)
    ap.add_argument("--train-on", choices=("mujoco", "pybullet"), default=None)
    ap.add_argument("--train-episodes", type=int, default=160)
    ap.add_argument("--demo-noise", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=os.path.join(HERE, "artifacts", "policy_mujoco.npz"))
    args = ap.parse_args()

    if args.train_on:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        print(json.dumps(train_on(args.train_on, args.train_episodes, args.seed,
                                  args.demo_noise, args.out)), flush=True)
        args.weights = args.out

    params, norm, meta = policy_module.load(args.weights)
    use_prev = bool(meta.get("use_prev", False))
    if use_prev:
        raise SystemExit("this script evaluates state-only policies; "
                         f"{args.weights} was trained with the previous action as input")
    rows = [evaluate(params, norm, engine.strip(), args.episodes, args.seed0)
            for engine in args.engines.split(",") if engine.strip()]
    for row in rows:
        print(json.dumps(row), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

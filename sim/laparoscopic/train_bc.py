"""Train the laparoscopic transfer policy by imitation, then DAgger.

Stage 1 collects demonstrations from the scripted expert and fits the network
to them. Stage 2 runs the learned policy in the environment, asks the expert
what it would have done in each state the policy actually visits, and retrains
on the combined data. That second stage is what stops small errors from
compounding into failures.

Everything runs on CPU: no GPU, no framework beyond NumPy.
"""

from __future__ import annotations

import argparse
import json
import os
import time

import numpy as np

import env as env_module
import expert as expert_module
import policy as policy_module

ZERO_ACTION = np.zeros(policy_module.ACT_DIM)


def collect_expert(episodes: int, seed0: int) -> tuple[np.ndarray, np.ndarray, dict]:
    obs_all, act_all = [], []
    successes = 0
    for i in range(episodes):
        env = env_module.TransferEnv(seed=seed0 + i, render=False, randomize=True)
        ex = expert_module.ExpertPolicy()
        ex.reset()
        obs = env.reset()
        prev = ZERO_ACTION
        for step in range(1, env_module.MAX_STEPS + 1):
            action = ex.act(obs, env.jaw, step)
            obs_all.append(policy_module.augment(obs, prev))
            act_all.append(action.copy())
            prev = action
            obs, _, _, info = env.step(action)
            if info["success"] or ex.done:
                break
        successes += int(env.success())
        env.close()
    return (np.asarray(obs_all), np.asarray(act_all),
            {"episodes": episodes, "success": successes})


def dagger_round(params, norm, episodes: int, seed0: int, beta: float = 0.4):
    """Run the learned policy, label the visited states with the expert."""
    obs_all, act_all = [], []
    successes = 0
    for i in range(episodes):
        env = env_module.TransferEnv(seed=seed0 + i, render=False, randomize=True)
        ex = expert_module.ExpertPolicy()
        ex.reset()
        obs = env.reset()
        prev = ZERO_ACTION
        rng = np.random.default_rng(seed0 + i)
        for step in range(1, env_module.MAX_STEPS + 1):
            expert_action = ex.act(obs, env.jaw, step)
            obs_all.append(policy_module.augment(obs, prev))
            act_all.append(expert_action.copy())
            learned = policy_module.act(params, norm(policy_module.augment(obs, prev)))
            # beta keeps the expert in charge early and hands over as it learns
            action = expert_action if rng.random() < beta else learned
            prev = action
            obs, _, _, info = env.step(action)
            if info["success"] or ex.done:
                break
        successes += int(env.success())
        env.close()
    return np.asarray(obs_all), np.asarray(act_all), successes


def train(obs: np.ndarray, acts: np.ndarray, norm, seed: int = 0,
          epochs: int = 80, lr: float = 2e-3, batch: int = 128, hidden: int = 64):
    rng = np.random.default_rng(seed)
    params = policy_module.init_params(rng, hidden)
    x = norm(obs)
    y = acts
    n = len(x)
    m = {k: np.zeros_like(v) for k, v in params.items()}
    v = {k: np.zeros_like(v) for k, v in params.items()}
    b1, b2 = 0.9, 0.999
    step = 0
    history = []
    for epoch in range(epochs):
        order = rng.permutation(n)
        total, batches = 0.0, 0
        for start in range(0, n, batch):
            idx = order[start:start + batch]
            xb, yb = x[idx], y[idx]
            h1 = np.tanh(xb @ params["w1"] + params["b1"])
            h2 = np.tanh(h1 @ params["w2"] + params["b2"])
            out = np.tanh(h2 @ params["w3"] + params["b3"])
            err = out - yb
            total += float(np.mean(err ** 2))
            batches += 1
            d3 = err * (1 - out ** 2) / len(idx)
            g = {"w3": h2.T @ d3, "b3": d3.sum(axis=0)}
            d2 = (d3 @ params["w3"].T) * (1 - h2 ** 2)
            g["w2"] = h1.T @ d2
            g["b2"] = d2.sum(axis=0)
            d1 = (d2 @ params["w2"].T) * (1 - h1 ** 2)
            g["w1"] = xb.T @ d1
            g["b1"] = d1.sum(axis=0)
            step += 1
            for k in params:
                m[k] = b1 * m[k] + (1 - b1) * g[k]
                v[k] = b2 * v[k] + (1 - b2) * g[k] ** 2
                mhat = m[k] / (1 - b1 ** step)
                vhat = v[k] / (1 - b2 ** step)
                params[k] -= lr * mhat / (np.sqrt(vhat) + 1e-8)
        history.append(total / max(batches, 1))
    return params, history


def evaluate(params, norm, episodes: int, seed0: int, noise: float = 0.0) -> dict:
    results = []
    for i in range(episodes):
        env = env_module.TransferEnv(seed=seed0 + i, render=False, randomize=True)
        rng = np.random.default_rng(1000 + seed0 + i)
        obs = env.reset()
        prev = ZERO_ACTION
        steps = 0
        for steps in range(1, env_module.MAX_STEPS + 1):
            noisy = obs + rng.normal(0.0, noise, size=obs.shape) if noise else obs
            action = policy_module.act(params, norm(policy_module.augment(noisy, prev)))
            prev = action
            obs, _, done, info = env.step(action)
            if done:
                break
        results.append({
            "success": bool(env.success()),
            "steps": steps,
            "placement_error_mm": 1000.0 * env.placement_error(),
            "max_rcm_error_mm": 1000.0 * env.max_rcm_error,
        })
        env.close()
    n_ok = sum(r["success"] for r in results)
    return {
        "episodes": episodes,
        "success": n_ok,
        "success_rate": n_ok / episodes,
        "median_steps": float(np.median([r["steps"] for r in results])),
        "mean_placement_error_mm": float(np.mean([r["placement_error_mm"] for r in results])),
        "max_rcm_error_mm": float(np.max([r["max_rcm_error_mm"] for r in results])),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=24)
    ap.add_argument("--dagger", type=int, default=3)
    ap.add_argument("--epochs", type=int, default=80)
    ap.add_argument("--eval-episodes", type=int, default=20)
    ap.add_argument("--out", default="artifacts/policy_bc.npz")
    args = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    os.chdir(here)
    os.makedirs("artifacts", exist_ok=True)
    t0 = time.time()

    obs, acts, expert_stats = collect_expert(args.episodes, seed0=100)
    print("expert demonstrations:", obs.shape, expert_stats)
    norm = policy_module.RunningNorm()
    norm.fit(obs)
    params, hist = train(obs, acts, norm, epochs=args.epochs)
    print("stage 1 loss %.5f" % hist[-1])
    report = {"expert": expert_stats, "stage1_loss": hist[-1], "rounds": []}
    report["rounds"].append({"name": "bc", **evaluate(params, norm, args.eval_episodes, 500)})
    print("after BC:", report["rounds"][-1])
    best = report["rounds"][-1]
    best_params = {k: v.copy() for k, v in params.items()}
    best_norm = policy_module.RunningNorm(norm.mean.copy(), norm.std.copy())

    for r in range(args.dagger):
        new_obs, new_acts, _ = dagger_round(params, norm, args.episodes, seed0=200 + 50 * r,
                                            beta=max(0.1, 0.6 - 0.2 * r))
        obs = np.concatenate([obs, new_obs])
        acts = np.concatenate([acts, new_acts])
        norm.fit(obs)
        params, hist = train(obs, acts, norm, epochs=args.epochs, seed=r + 1)
        score = evaluate(params, norm, args.eval_episodes, 500)
        report["rounds"].append({"name": f"dagger{r + 1}", **score})
        print(f"after DAgger {r + 1}:", score, "data", obs.shape)
        if (score["success_rate"] > best["success_rate"]
                or (score["success_rate"] == best["success_rate"]
                    and score["mean_placement_error_mm"] < best["mean_placement_error_mm"])):
            best = score
            best_params = {k: v.copy() for k, v in params.items()}
            best_norm = policy_module.RunningNorm(norm.mean.copy(), norm.std.copy())
            print("  new best, keeping these weights")

    params = best_params
    norm = best_norm
    report["best"] = best
    report["noise_eval"] = evaluate(params, norm, args.eval_episodes, 500, noise=0.0005)
    print("with 0.5 mm observation noise:", report["noise_eval"])
    report["train_seconds"] = round(time.time() - t0, 1)
    report["samples"] = int(len(obs))
    policy_module.save(args.out, params, norm,
                       extra={"samples": len(obs), "rounds": len(report["rounds"])})
    with open("artifacts/train_report.json", "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print("saved", args.out, "in", report["train_seconds"], "s")


if __name__ == "__main__":
    main()

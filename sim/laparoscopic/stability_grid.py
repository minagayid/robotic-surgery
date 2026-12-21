"""Does the learned policy's score survive a re-run? A grid, with the split written down.

The published 17/20 was measured on the same episodes the checkpoint was chosen
on, and re-running the training script on a current machine did not reproduce
it. This script does the thing that makes a number trustworthy: train a grid of
configurations, choose one on a validation block, and report the chosen
checkpoint on a held-out block that nothing in the selection ever saw.

    validation   seeds 400-419   used only to choose epochs and seed
    held out     seeds 600-619   evaluated once, for the chosen configuration only

Every configuration is recorded as it finishes, so the grid can be run in
slices: pass --budget-seconds and re-run the same command to continue.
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
import train_bc

VALIDATION_SEED = 400
HELD_OUT_SEED = 600
EPISODES = 20


def train_once(epochs: int, seed_offset: int, episodes: int = 24, dagger: int = 3,
               validation_episodes: int = EPISODES) -> tuple[dict, policy_module.RunningNorm, dict]:
    """The shipped pipeline, returning the checkpoint chosen on its own eval."""
    obs, acts, expert_stats = train_bc.collect_expert(episodes, seed0=100 + seed_offset)
    norm = policy_module.RunningNorm()
    norm.fit(obs)
    params, hist = train_bc.train(obs, acts, norm, epochs=epochs, seed=seed_offset)
    rounds = [{"name": "bc", **train_bc.evaluate(params, norm, validation_episodes, VALIDATION_SEED)}]
    best_params = {k: v.copy() for k, v in params.items()}
    best_norm = policy_module.RunningNorm(norm.mean.copy(), norm.std.copy())
    best = rounds[-1]
    for r in range(dagger):
        new_obs, new_acts, _ = train_bc.dagger_round(
            params, norm, episodes, seed0=200 + 50 * r + seed_offset, beta=max(0.1, 0.6 - 0.2 * r)
        )
        obs = np.concatenate([obs, new_obs])
        acts = np.concatenate([acts, new_acts])
        norm.fit(obs)
        params, hist = train_bc.train(obs, acts, norm, epochs=epochs, seed=r + 1 + seed_offset)
        score = train_bc.evaluate(params, norm, validation_episodes, VALIDATION_SEED)
        rounds.append({"name": f"dagger{r + 1}", **score})
        if (score["success_rate"] > best["success_rate"]
                or (score["success_rate"] == best["success_rate"]
                    and score["mean_placement_error_mm"] < best["mean_placement_error_mm"])):
            best = score
            best_params = {k: v.copy() for k, v in params.items()}
            best_norm = policy_module.RunningNorm(norm.mean.copy(), norm.std.copy())
    return best_params, best_norm, {"expert": expert_stats, "rounds": rounds, "best": best}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", default="80,120,160")
    ap.add_argument("--seeds", default="0,1000,2000")
    ap.add_argument("--budget-seconds", type=int, default=600)
    ap.add_argument("--out", default="artifacts/stability_grid.json")
    ap.add_argument("--validation-episodes", type=int, default=EPISODES)
    ap.add_argument("--held-out-episodes", type=int, default=EPISODES)
    ap.add_argument("--weights-dir", default="artifacts/grid")
    args = ap.parse_args()
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(args.weights_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)

    grid = {"validation_seed": VALIDATION_SEED, "held_out_seed": HELD_OUT_SEED,
            "episodes": EPISODES, "validation_episodes": args.validation_episodes,
            "held_out_episodes": args.held_out_episodes, "configs": {}, "chosen": None,
            "held_out": None}
    if os.path.exists(args.out):
        with open(args.out, encoding="utf-8") as fh:
            grid = json.load(fh)

    started = time.time()
    deadline = started + args.budget_seconds
    for epochs in [int(x) for x in args.epochs.split(",")]:
        for seed_offset in [int(x) for x in args.seeds.split(",")]:
            key = f"epochs{epochs}_seed{seed_offset}"
            if key in grid["configs"]:
                continue
            if time.time() > deadline:
                print(f"budget reached, {key} and later not started")
                with open(args.out, "w", encoding="utf-8") as fh:
                    json.dump(grid, fh, indent=2, sort_keys=True)
                return 0
            t0 = time.time()
            params, norm, report = train_once(epochs, seed_offset, validation_episodes=args.validation_episodes)
            policy_module.save(os.path.join(args.weights_dir, key + ".npz"), params, norm)
            grid["configs"][key] = {
                "epochs": epochs,
                "seed_offset": seed_offset,
                "validation_success": report["best"]["success"],
                "validation_error_mm": round(report["best"]["mean_placement_error_mm"], 3),
                "round_success": [r["success"] for r in report["rounds"]],
                "seconds": round(time.time() - t0, 1),
            }
            print(key, grid["configs"][key], flush=True)
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(grid, fh, indent=2, sort_keys=True)

    if grid["configs"]:
        best_key = max(grid["configs"], key=lambda k: (grid["configs"][k]["validation_success"],
                                                       -grid["configs"][k]["validation_error_mm"]))
        grid["chosen"] = best_key
        if grid["held_out"] is None or grid["held_out"].get("config") != best_key:
            params, norm, _ = policy_module.load(os.path.join(args.weights_dir, best_key + ".npz"))
            result = train_bc.evaluate(params, norm, args.held_out_episodes, HELD_OUT_SEED)
            grid["held_out"] = {"config": best_key, **result}
            print("held out:", grid["held_out"], flush=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(grid, fh, indent=2, sort_keys=True)
    print(f"used {round(time.time() - started, 1)} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

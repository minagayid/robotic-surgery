"""Evaluate a trained laparoscopic transfer policy, or the scripted expert."""

from __future__ import annotations

import argparse
import json
import os

import env as env_module
import expert as expert_module
import policy as policy_module
import train_bc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=20)
    ap.add_argument("--seed0", type=int, default=500)
    ap.add_argument("--weights", default="artifacts/policy_bc.npz")
    ap.add_argument("--noise", type=float, default=0.0,
                    help="observation noise standard deviation in metres")
    ap.add_argument("--expert", action="store_true", help="evaluate the scripted expert")
    args = ap.parse_args()
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

    if args.expert:
        rows = []
        for i in range(args.episodes):
            env = env_module.TransferEnv(seed=args.seed0 + i, render=False, randomize=True)
            rows.append(expert_module.run_episode(env))
            env.close()
        n_ok = sum(r["success"] for r in rows)
        result = {
            "policy": "expert",
            "episodes": args.episodes,
            "success": n_ok,
            "success_rate": n_ok / args.episodes,
            "median_steps": float(sorted(r["steps"] for r in rows)[len(rows) // 2]),
            "mean_placement_error_mm": sum(r["placement_error_mm"] for r in rows) / len(rows),
            "max_rcm_error_mm": max(r["max_rcm_error_mm"] for r in rows),
        }
    else:
        params, norm, meta = policy_module.load(args.weights)
        result = train_bc.evaluate(params, norm, args.episodes, args.seed0, noise=args.noise,
                                   use_prev=bool(meta.get("use_prev", True)))
        result["policy"] = "learned"
        result["weights"] = args.weights
        result["noise_m"] = args.noise
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

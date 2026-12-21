"""Run the same seeded episodes on both environments and print the comparison.

This is the check that makes docs/MUJOCO_PORT.md reproducible from the
repository: one command, twenty seeded episodes, the repository's own scripted
expert, both physics engines.

    python3 sim/mujoco/compare.py --episodes 20
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "laparoscopic"))
sys.path.insert(0, HERE)

import expert as expert_module  # noqa: E402


def run(engine: str, episodes: int, seed0: int) -> dict:
    if engine == "mujoco":
        from mj_env import MJTransferEnv as Env
    else:
        from env import TransferEnv as Env
    rows = []
    for i in range(episodes):
        env = Env(seed=seed0 + i, render=False, randomize=True)
        rows.append(expert_module.run_episode(env))
        env.close()
    n_ok = sum(r["success"] for r in rows)
    steps = sorted(r["steps"] for r in rows)
    errors = [r["placement_error_mm"] for r in rows]
    return {
        "engine": engine,
        "episodes": episodes,
        "success": n_ok,
        "median_steps": float(steps[len(steps) // 2]),
        "mean_placement_error_mm": round(sum(errors) / len(errors), 3),
        "worst_placement_error_mm": round(max(errors), 3),
        "max_rcm_error_mm": max(r["max_rcm_error_mm"] for r in rows),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=20)
    ap.add_argument("--seed0", type=int, default=300)
    ap.add_argument("--engines", default="mujoco,pybullet")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    results = [run(engine.strip(), args.episodes, args.seed0)
               for engine in args.engines.split(",") if engine.strip()]
    for row in results:
        print(f"{row['engine']:9s} success {row['success']:2d}/{row['episodes']}  "
              f"median steps {row['median_steps']:5.0f}  mean error {row['mean_placement_error_mm']:6.2f} mm  "
              f"worst {row['worst_placement_error_mm']:6.2f} mm  RCM {row['max_rcm_error_mm']:.1e} mm")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({"seed0": args.seed0, "results": results}, fh, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

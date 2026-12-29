"""A scripted expert for the two-instrument suturing task.

It does what a surgeon's hands do, in the same order, with no learning: grasp the
needle at its tail, lift it out of the tray, carry it to the handover point, let
the second instrument take it by the middle, release, and roll the needle
through the membrane.

The expert is not the point. It exists so the task can be run, scored and
compared between changes; a policy that learns this is a later question. What
matters here is that every step is a pose the instrument kinematics can reach and
that the numbers at the end come from the physics, not from the script.

    python3 sim/mujoco/suture_expert.py --episodes 10
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "laparoscopic"))
sys.path.insert(0, HERE)

from suture_env import (  # noqa: E402
    DRIVE_CENTRE,
    HANDOVER_CENTRE,
    NEEDLE_RADIUS,
    SutureEnv,
)

APPROACH_HEIGHT = 0.020
HANDOVER_HEIGHT = 0.058


def _middle_site(centre: np.ndarray, theta: float) -> np.ndarray:
    """Where the second instrument holds the needle: the arc's middle, rotated."""
    return centre + NEEDLE_RADIUS * np.array([math.cos(theta), 0.0, -math.sin(theta)])


def _needle_middle(env: "SutureEnv", theta: float, nominal_centre: np.ndarray) -> np.ndarray:
    """Where instrument B should hold the needle, read from the needle itself.

    `_middle_site` assumes the needle sits in its nominal rest frame. Once the
    first instrument has carried it, the needle has rolled with that tip, and in
    the measured episode the site body came out 180 degrees round, on the
    opposite side of the needle from where the nominal arc put it: 16 mm of aim
    error for an 8 mm radius. So the site is read from the site body and rotated
    about the needle's own axis instead of being assumed.
    """
    if not env.dynamic_tips:
        return _middle_site(nominal_centre, theta)
    centre = np.array(env.data.xpos[env.needle_body], float)
    rot = np.array(env.data.xmat[env.needle_body], float).reshape(3, 3)
    local = rot.T @ (np.array(env.grasp_site(1), float) - centre)
    c, s = math.cos(theta), math.sin(theta)
    return centre + rot @ np.array([c * local[0] + s * local[2], local[1],
                                    -s * local[0] + c * local[2]])


def _tail_site(centre: np.ndarray, theta: float) -> np.ndarray:
    angle = math.radians(-45.0) - theta
    return centre + NEEDLE_RADIUS * np.array([math.cos(angle), 0.0, math.sin(angle)])


def _move(env: SutureEnv, which: int, target: np.ndarray, roll: float | None = None,
          steps: int = 3, max_step: float = 0.0015) -> None:
    """Move a tool to a target in small increments.

    Teleporting a mocap body drags the welded needle with it in one physics step,
    which is not a motion any instrument can make and throws the solver into NaN.
    The expert therefore walks there at 1.5 mm per control step, which is 75 mm/s
    at 50 Hz - brisk for a surgeon, gentle for the solver.
    """
    start = np.array(env.tip_a if which == 0 else env.tip_b, dtype=float)
    start_roll = env.roll_a if which == 0 else env.roll_b
    delta = np.asarray(target, dtype=float) - start
    count = max(steps, int(math.ceil(float(np.linalg.norm(delta)) / max_step)))
    for index in range(1, count + 1):
        position = start + delta * (index / count)
        angle = None if roll is None else start_roll + (roll - start_roll) * (index / count)
        env.move_tool(which, position, angle)
        env.settle(1)


def _close_on_site(env: SutureEnv, which: int, tol: float = 0.0008,
                   max_steps: int = 80) -> float:
    """Walk the tip onto the site it is about to grasp, then close the jaw.

    The weld freezes whatever offset exists at the instant the jaw closes, so a
    fixed step count bakes the approach error into the grasp: measured at 11.6 mm
    with four steps, which came back out as a 9.6 mm entry error after the
    handover. Under dynamic tips the tip is a servo and can be chased; the
    kinematic path keeps its fixed step counts so its numbers stay reproducible.
    """
    if not env.dynamic_tips:
        return 0.0
    gap = float("inf")
    body = env.model.body("tipA" if which == 0 else "tipB").id
    for _ in range(max_steps):
        site = np.array(env.grasp_site(which), dtype=float)
        tip = np.array(env.data.xpos[body], dtype=float)
        gap = float(np.linalg.norm(site - tip))
        if gap <= tol:
            return gap
        current = np.array(env.tip_a if which == 0 else env.tip_b, dtype=float)
        env.move_tool(which, current + (site - tip), None)
        env.settle(1)
    return gap


def run_episode(env: SutureEnv, draw: bool = False) -> dict:
    env.reset()
    needle_centre = np.array(env.data.xpos[env.needle_body], dtype=float)

    # 1. Approach the tail from above, then close on it.
    tail = _tail_site(needle_centre, 0.0)
    _move(env, 0, tail + np.array([0.0, 0.0, APPROACH_HEIGHT]), steps=4)
    _move(env, 0, tail, steps=4)
    _close_on_site(env, 0)
    env.jaw_a = 0.0
    env.settle(3)
    picked = env.held_a

    # 2. Lift clear of the tray, then carry to the handover point.
    _move(env, 0, tail + np.array([0.0, 0.0, APPROACH_HEIGHT]), steps=4)
    handover_tail = _tail_site(HANDOVER_CENTRE, 0.0)
    _move(env, 0, handover_tail + np.array([0.0, 0.0, 0.010]), steps=6)
    _move(env, 0, handover_tail, steps=6)

    # 3. The second instrument takes the middle of the needle.
    middle = _needle_middle(env, 0.0, HANDOVER_CENTRE)
    _move(env, 1, middle + np.array([0.0, 0.0, 0.020]), steps=6)
    _move(env, 1, middle, steps=6)
    _close_on_site(env, 1)
    env.jaw_b = 0.0
    env.settle(3)
    took_over = env.held_b

    # 4. The first instrument lets go; from here the needle is the second's.
    env.jaw_a = 1.0
    env.settle(3)
    released = not env.held_a and env.held_b

    # 5. Turn the needle clear of the membrane before lowering it: at zero roll
    #    the tail hangs 0.3 mm above the surface, which is not clearance.
    for theta in np.linspace(0.0, -math.radians(45.0), 6):
        _move(env, 1, _needle_middle(env, float(theta), HANDOVER_CENTRE), float(theta), steps=2)

    # 6. Lower the arc centre to the drive height, then roll the needle so the
    #    tip sweeps down through the membrane at the entry point.
    for fraction in np.linspace(0.0, 1.0, 8):
        centre = HANDOVER_CENTRE + fraction * (DRIVE_CENTRE - HANDOVER_CENTRE)
        theta = -math.radians(45.0)
        _move(env, 1, _needle_middle(env, theta, centre), theta, steps=2)

    for theta in np.linspace(-math.radians(45.0), math.radians(135.0), 40):
        _move(env, 1, _needle_middle(env, float(theta), DRIVE_CENTRE), float(theta), steps=2)
        if env.puncture and env.bite_depth_mm() >= 2.0:
            break

    # 7. Optional: keep rolling past the puncture. This is the draw a stitch needs,
    #    and it is off by default because it is a measurement, not a completed task:
    #    the thread hangs from the tail and the tail sweeps past the wound without
    #    entering it. `--draw` reports how near it came.
    through_max, closest = 0.0, float("inf")
    if draw:
        # Out to 255 degrees: the tail sweeps over the wound around 230 and the
        # thread dips through it there. Stopping at 180 was too early to see it.
        for theta in np.linspace(math.radians(140.0), math.radians(255.0), 24):
            _move(env, 1, _needle_middle(env, float(theta), DRIVE_CENTRE), float(theta), steps=2)
            through_max = max(through_max, env.thread_through_mm())
            closest = min(closest, env.thread_closest_mm())

    info = env.info()
    info.update({
        "thread_through_max_mm": round(through_max, 3),
        "draw_closest_mm": round(closest, 3) if closest != float("inf") else None,
        "picked": bool(picked),
        "took_over": bool(took_over),
        "released": bool(released),
        "needle_final": [round(float(value), 5) for value in env.data.xpos[env.needle_body]],
        "thread_segments": int(env.has_thread) * 18,
    })
    return info


def evaluate(episodes: int = 10, seed0: int = 700, thread: bool = True, tissue: bool = True,
             draw: bool = False) -> dict:
    rows = []
    for index in range(episodes):
        env = SutureEnv(seed=seed0 + index, thread=thread, tissue=tissue)
        rows.append(run_episode(env, draw=draw))
        env.close()
    complete = sum(row["complete"] for row in rows)
    handovers = sum(row["handover"] for row in rows)
    punctures = sum(row["puncture"] for row in rows)
    entries = [row["entry_error_mm"] for row in rows if row["entry_error_mm"] is not None]
    depths = [row["bite_depth_mm"] for row in rows]
    stretches = [row["thread_stretch"] for row in rows]
    return {
        "episodes": episodes,
        "complete": complete,
        "handover": handovers,
        "puncture": punctures,
        "median_steps": float(sorted(row["steps"] for row in rows)[len(rows) // 2]),
        "mean_entry_error_mm": round(float(np.mean(entries)), 3) if entries else None,
        "worst_entry_error_mm": round(float(np.max(entries)), 3) if entries else None,
        "mean_bite_depth_mm": round(float(np.mean(depths)), 3),
        "worst_bite_depth_mm": round(float(np.max(depths)), 3),
        "max_rcm_error_mm": max(row["max_rcm_error_mm"] for row in rows),
        "max_thread_stretch": max(stretches),
        "thread_attached": all(row["thread_attached"] for row in rows) if thread else None,
        "draw": bool(draw),
        "worst_thread_through_mm": max((row["thread_through_max_mm"] for row in rows), default=None),
        "closest_thread_mm": min((row["draw_closest_mm"] for row in rows if row["draw_closest_mm"] is not None), default=None),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--episodes", type=int, default=10)
    parser.add_argument("--seed0", type=int, default=700)
    parser.add_argument("--no-thread", action="store_true")
    parser.add_argument("--draw", action="store_true",
                        help="keep rolling past the puncture and report how near the thread came to the wound")
    parser.add_argument("--no-tissue", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = evaluate(args.episodes, args.seed0, thread=not args.no_thread, tissue=not args.no_tissue,
                      draw=args.draw)
    if args.json:
        print(json.dumps(report, separators=(",", ":")))
    else:
        print(f"suturing  episodes {report['episodes']}  complete {report['complete']}/{report['episodes']}  "
              f"handover {report['handover']}  puncture {report['puncture']}  median steps {report['median_steps']:.0f}")
        print(f"          entry error mean {report['mean_entry_error_mm']} mm worst {report['worst_entry_error_mm']} mm  "
              f"bite depth mean {report['mean_bite_depth_mm']} mm worst {report['worst_bite_depth_mm']} mm")
        print(f"          max RCM error {report['max_rcm_error_mm']:.2e} mm  max thread stretch {report['max_thread_stretch']:.3f}x  "
              f"thread attached {report['thread_attached']}")
        if report["draw"]:
            print(f"          draw: thread through the wound {report['worst_thread_through_mm']} mm  "
                  f"closest approach {report['closest_thread_mm']} mm (the wound's radius is 3.0 mm)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

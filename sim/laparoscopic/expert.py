"""Scripted expert for the laparoscopic block-transfer task.

The expert is a phase machine driven by proportional tip control. It is the
baseline the learned policy is measured against, and it is the source of the
demonstrations the policy is trained on. It reads the same observation the
policy reads; it is not given joint angles or the simulation state directly.

Phases:
    0 approach   move to 30 mm above the block, jaws open
    1 descend    lower the jaws to the block's mid-height
    2 close      close the jaws on the block
    3 lift       raise the block clear of the pad
    4 transfer   carry it above the target pad
    5 lower      lower the block until it rests on the target pad
    6 release    open the jaws and let the block settle
    7 retreat    withdraw the instrument
"""

from __future__ import annotations

import numpy as np

from env import ACTION_XY, ACTION_Z, BLOCK_HALF, PAD_TOP

APPROACH_HEIGHT = 0.030
LIFT_HEIGHT = 0.045
RELEASE_HEIGHT = PAD_TOP + BLOCK_HALF + 0.0004
POSITION_TOL = 0.0  # continuous proportional law: no dead zone to imitate


def _servo(error: np.ndarray, scale: float = 2.0) -> np.ndarray:
    """Proportional tip command with a dead zone so the arm settles."""
    out = np.zeros(4)
    for i in range(3):
        step = ACTION_XY if i < 2 else ACTION_Z
        if abs(error[i]) < POSITION_TOL:
            continue
        out[i] = float(np.clip(error[i] / (scale * step), -1.0, 1.0))
    return out


class ExpertPolicy:
    """Deterministic phase machine. Same inputs as the learned policy."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.phase = 0
        self.wait = 0
        self.done = False
        self.block_xy: np.ndarray | None = None
        self.block_z: float | None = None

    def act(self, obs: np.ndarray, jaw: float, steps: int) -> np.ndarray:
        tip = obs[0:3]
        block = tip + obs[3:6]
        target = tip + obs[6:9]
        if self.block_xy is None:
            self.block_xy = block[0:2].copy()
            self.block_z = float(block[2])
        bx, by = self.block_xy
        bz = self.block_z

        if self.phase == 0:
            goal = np.array([bx, by, bz + APPROACH_HEIGHT])
            action = _servo(goal - tip)
            action[3] = 1.0 if jaw < 0.98 else 0.0
            if np.linalg.norm((goal - tip)[0:2]) < 0.0004 and jaw > 0.95:
                self.phase = 1
        elif self.phase == 1:
            goal = np.array([bx, by, bz + 0.0002])
            action = _servo(goal - tip)
            action[3] = 0.0
            if np.linalg.norm(goal - tip) < 0.0004:
                self.phase, self.wait = 2, 0
        elif self.phase == 2:
            action = np.zeros(4)
            action[3] = -1.0
            self.wait += 1
            if jaw < 0.03 and self.wait > 6:
                self.phase, self.wait = 3, 0
        elif self.phase == 3:
            goal = np.array([bx, by, bz + LIFT_HEIGHT])
            action = _servo(goal - tip)
            action[3] = 0.0
            if np.linalg.norm(goal - tip) < 0.0004:
                self.phase = 4
        elif self.phase == 4:
            goal = np.array([target[0], target[1], bz + LIFT_HEIGHT])
            action = _servo(goal - tip)
            action[3] = 0.0
            if np.linalg.norm((goal - tip)[0:2]) < 0.0004:
                self.phase = 5
        elif self.phase == 5:
            goal = np.array([target[0], target[1], RELEASE_HEIGHT])
            action = _servo(goal - tip)
            action[3] = 0.0
            # The block reaches the pad before the tip can follow it, so this
            # phase closes on the lateral error and the block's own height, and
            # then waits a few steps for the block to settle under the jaws
            # before letting go.
            if (np.linalg.norm((goal - tip)[0:2]) < 0.0006
                    and block[2] < RELEASE_HEIGHT + 0.0010):
                self.phase, self.wait = 6, 0
        elif self.phase == 6:
            action = np.zeros(4)
            action[3] = 1.0
            self.wait += 1
            if jaw > 0.9 and self.wait > 8:
                self.phase, self.wait = 7, 0
        elif self.phase == 7:
            goal = np.array([target[0], target[1], RELEASE_HEIGHT + LIFT_HEIGHT])
            action = _servo(goal - tip)
            action[3] = 0.0
            if np.linalg.norm(goal - tip) < 0.0004:
                self.done = True
                action = np.zeros(4)
        else:
            action = np.zeros(4)
        return np.asarray(action, dtype=float)


def run_episode(env, expert: ExpertPolicy | None = None, max_steps: int = 350,
                on_step=None):
    """Run one episode with the scripted expert. Returns a metrics dict."""
    expert = expert or ExpertPolicy()
    expert.reset()
    obs = env.reset()
    steps = 0
    for steps in range(1, max_steps + 1):
        action = expert.act(obs, env.jaw, steps)
        obs, _, done, info = env.step(action)
        if on_step is not None:
            on_step(env, steps)
        if info["success"] or expert.done:
            break
    return {
        "success": bool(env.success()),
        "steps": steps,
        "placement_error_mm": 1000.0 * env.placement_error(),
        "max_rcm_error_mm": 1000.0 * env.max_rcm_error,
    }

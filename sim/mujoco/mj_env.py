"""The laparoscopic block-transfer task in MuJoCo, matching the PyBullet interface.

This is the port docs/MUJOCO_PORT.md describes. It exists because the task the
project needs next - suturing with two instruments and a handover - is beyond
what the PyBullet environment supports, and MuJoCo is the free, CPU-only stack
that can carry it.

It reproduces the interface of ``sim/laparoscopic/env.py``: the same 11-number
observation, the same 4-number action, 20 Hz control with 240 Hz physics, the
same block, pads, task and success criterion, so the repository's own scripted
expert and imitation pipeline run against it unchanged. The observation was not
the same quantity until 2026-12-22: the port tracked the insertion joint rather
than the tool tip, so every number was 129 mm away in z and a policy trained in
the other engine scored 0 of 40 here. See docs/MUJOCO_PORT.md.

Where it differs from the PyBullet environment, and why, is written down in
docs/MUJOCO_PORT.md: the grip is a compliant weld rather than a contact or a
kinematic carry (a rigid weld on a 10 g body throws it metres, and force-limited
jaw pads extrude the block), the contact impedance is tight so that a
friction of 6.0 is stable (the solver's default puts a 10 g block through the
floor), and the instrument's
tip is placed by the same analytic remote-centre-of-motion kinematics the
PyBullet environment commands, with the tip body acting as a marker.

Nothing here is a clinical claim. It is a simulated block on a simulated pad.
"""

from __future__ import annotations

import math
import os

import mujoco
import numpy as np

from env import (
    ACTION_XY,
    ACTION_Z,
    BLOCK_HALF,
    BLOCK_REST_Z,
    JAW_RATE,
    MAX_STEPS,
    PAD_TOP,
    PITCH_LIMIT,
    SHAFT_TO_TIP,
    SIM_HZ,
    SOURCE_XY,
    SUBSTEPS,
    TARGET_XY,
    TIP_MAX,
    TIP_MIN,
    TROCAR_HEIGHT,
    YAW_LIMIT,
    _cone_clamp,
    joints_to_tip,
)

SCENE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scene.xml")
GRIP_RADIUS = 0.006  # the jaws count as gripping within this distance of the block


class MJTransferEnv:
    """Same task, same interface, MuJoCo physics."""

    def __init__(self, seed: int = 0, render: bool = False, width: int = 640,
                 height: int = 480, randomize: bool = True):
        self.model = mujoco.MjModel.from_xml_path(SCENE)
        self.model.opt.timestep = 1.0 / SIM_HZ
        self.data = mujoco.MjData(self.model)
        self.render = render
        self.randomize = randomize
        self.rng = np.random.default_rng(seed)
        self.width, self.height = width, height
        self.block_qpos = self.model.jnt_qposadr[self.model.joint("block_free").id]
        self.block_qvel = self.model.jnt_dofadr[self.model.joint("block_free").id]
        self.tip_mocap = self.model.body_mocapid[self.model.body("tip").id]
        self.grasp_eq = self.model.equality("grasp").id
        self.reset()

    # ---------------------------------------------------------------- scene
    def reset(self, block_xy: tuple[float, float] | None = None,
              target_xy: tuple[float, float] | None = None) -> np.ndarray:
        jitter = 0.002 if self.randomize else 0.0
        if block_xy is None:
            block_xy = (SOURCE_XY[0] + self.rng.uniform(-jitter, jitter),
                        SOURCE_XY[1] + self.rng.uniform(-jitter, jitter))
        if target_xy is None:
            target_xy = (TARGET_XY[0] + self.rng.uniform(-jitter, jitter),
                         TARGET_XY[1] + self.rng.uniform(-jitter, jitter))
        self.target = np.array([target_xy[0], target_xy[1], PAD_TOP])
        # Move the target pad marker under the jittered target.
        pad = self.model.geom("pad_target").id
        self.model.geom_pos[pad] = [target_xy[0], target_xy[1], PAD_TOP / 2]
        q = self.block_qpos
        self.data.qpos[q:q + 3] = [block_xy[0], block_xy[1], BLOCK_REST_Z]
        self.data.qpos[q + 3:q + 7] = [1.0, 0.0, 0.0, 0.0]
        self.data.qvel[self.block_qvel:self.block_qvel + 6] = 0.0
        # The tracked point is the tool tip, not the shaft root: the tip sits
        # SHAFT_TO_TIP beyond the insertion joint, and the PyBullet environment
        # reports the same point. Starting at the insertion joint instead put
        # every observation 129 mm away in z and no policy trained there ran
        # here. See docs/MUJOCO_PORT.md.
        self.tip = joints_to_tip(0.0, 0.0, 0.10 + SHAFT_TO_TIP)
        self.jaw = 1.0
        self.held = False
        self.data.eq_active[self.grasp_eq] = 0
        self.steps = 0
        self.max_rcm_error = 0.0
        self._place_tip()
        mujoco.mj_forward(self.model, self.data)
        for _ in range(20):  # let the block settle on its pad
            mujoco.mj_step(self.model, self.data)
        self._place_tip()
        return self.observation()

    def _place_tip(self) -> None:
        self.data.mocap_pos[self.tip_mocap] = self.tip
        self.data.mocap_quat[self.tip_mocap] = [1.0, 0.0, 0.0, 0.0]

    # ------------------------------------------------------------- readouts
    def block_position(self) -> np.ndarray:
        return np.array(self.data.qpos[self.block_qpos:self.block_qpos + 3])

    def tip_position(self) -> np.ndarray:
        return np.array(self.tip)

    def observation(self) -> np.ndarray:
        tip = self.tip_position()
        block = self.block_position()
        return np.concatenate([tip, block - tip, self.target - tip,
                               [self.jaw, float(self.held)]]).astype(np.float64)

    def placement_error(self) -> float:
        block = self.block_position()
        return float(math.hypot(block[0] - self.target[0], block[1] - self.target[1]))

    def success(self) -> bool:
        block = self.block_position()
        on_pad = block[2] < PAD_TOP + BLOCK_HALF + 0.002
        clear = float(np.linalg.norm(self.tip - block)) > 0.03
        return bool(self.placement_error() < 0.0030 and on_pad and clear and self.jaw > 0.6)

    def _rcm_error(self) -> float:
        """Distance from the trocar to the shaft axis; exact by construction here."""
        trocar = np.array([0.0, 0.0, TROCAR_HEIGHT])
        axis = self.tip - trocar
        norm = float(np.linalg.norm(axis))
        if norm < 1e-9:
            return norm
        return float(np.linalg.norm(np.cross(trocar - self.tip, axis / norm)))

    # --------------------------------------------------------------- control
    def step(self, action: np.ndarray):
        action = np.clip(np.asarray(action, dtype=float), -1.0, 1.0)
        self.tip = _cone_clamp(self.tip + np.array([action[0] * ACTION_XY,
                                                    action[1] * ACTION_XY,
                                                    action[2] * ACTION_Z]))
        self.jaw = float(np.clip(self.jaw + action[3] * JAW_RATE, 0.0, 1.0))
        self._update_grasp()
        for _ in range(SUBSTEPS):
            self._place_tip()
            mujoco.mj_step(self.model, self.data)
        self._place_tip()
        self.steps += 1
        self.max_rcm_error = max(self.max_rcm_error, self._rcm_error())
        info = {"success": self.success(), "steps": self.steps}
        done = bool(info["success"] or self.steps >= MAX_STEPS)
        return self.observation(), 1.0 if info["success"] else -0.01, done, info

    def _update_grasp(self) -> None:
        """Switch the compliant weld in scene.xml on when the jaws close on the block.

        Until 2026-12-23 the block was teleported to a fixed offset from the tip on
        every substep, so the grasp could not fail and the dynamics a policy met
        here were not the dynamics of any other engine. The weld is a constraint
        with finite stiffness: the block lags when the tip accelerates, swings on
        the jaws, and comes out when the load beats the stiffness. A rigid weld
        (the solver default, 2 ms of stiffness time) throws a 10 g block metres;
        the 0.2 ms in scene.xml does not.
        """
        block = self.block_position()
        near = float(np.linalg.norm(block - self.tip)) < GRIP_RADIUS
        closed = bool(self.jaw < 0.5 and near)
        if closed and not self.held:
            # weld data: anchor (3), relative position (3), relative quaternion (3),
            # then the impedance and torque scales. The offset belongs in slots 3-6;
            # in the anchor slot the weld drags the block to the world origin.
            eq = self.model.eq_data[self.grasp_eq]
            eq[0:3] = [0.0, 0.0, 0.0]
            eq[3:6] = block - self.tip
            eq[6:9] = [1.0, 0.0, 0.0]
            self.data.eq_active[self.grasp_eq] = 1
        elif not closed and self.held:
            self.data.eq_active[self.grasp_eq] = 0
        self.held = closed

    # --------------------------------------------------------------- camera
    def render_frame(self) -> np.ndarray:
        renderer = mujoco.Renderer(self.model, self.height, self.width)
        camera = mujoco.MjvCamera()
        camera.lookat = np.array([-0.030, 0.0, 0.0])
        camera.distance = 0.46
        camera.azimuth = 90.0
        camera.elevation = -90.0
        renderer.update_scene(self.data, camera)
        frame = renderer.render()
        renderer.close()
        return frame

    def close(self) -> None:
        return None

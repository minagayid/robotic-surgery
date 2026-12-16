"""Laparoscopic transfer environment on PyBullet, CPU only.

The task is a peg-transfer-style dexterity drill reduced to one instrument:
grasp a small block off a source pad, carry it across the work box, and set it
down inside a marked target pad.

The manipulated object is a block rather than a ring. A ring is what the
Fundamentals of Laparoscopic Surgery drill uses, but a parallel-jaw pinch on a
round tube rolls out of the jaws in this contact model, so the block is the
honest choice for a reproducible task. See docs/LAPAROSCOPIC_SIM.md.

Everything here is simulation. It is a research testbed, not a validated
surgical model, and nothing in it is a clinical claim.

Rendering uses PyBullet's TinyRenderer, a software rasteriser, so the whole
environment runs headless on a machine with no GPU.

Coordinate frame: world Z is up, the camera looks down into the work box the
way an endoscope looks into a body cavity, and the instrument enters through
a trocar at (0, 0, TROCAR_HEIGHT) and pivots about it.
"""

from __future__ import annotations

import math
import os
import tempfile

import numpy as np

TROCAR_HEIGHT = 0.30  # metres above the work-box floor

# Instrument limits, mirrored from assets/psm_lite.urdf.
INSERT_MIN, INSERT_MAX = 0.06, 0.29  # joint values: trocar to shaft root
SHAFT_TO_TIP = 0.129  # the jaw pivot sits this far beyond the insertion joint
TIP_MIN = INSERT_MIN + SHAFT_TO_TIP
TIP_MAX = 0.30  # tip just above the work-box floor
YAW_LIMIT = 1.1
PITCH_LIMIT = 0.9
JAW_CLOSED_Q = 0.0010  # joint value: jaw faces 2 mm from the shaft axis
JAW_OPEN_Q = 0.0115  # joint value: jaw faces 12.5 mm from the shaft axis

# Work-box layout.
PAD_TOP = 0.015
PAD_HALF = 0.010
BLOCK_HALF = 0.005  # a 10 mm block
BLOCK_MASS = 0.010  # 10 g
BLOCK_REST_Z = PAD_TOP + BLOCK_HALF
PAD_SEPARATION = 0.060  # 60 mm between the two work pads
SOURCE_XY = (-0.030, -0.030)
TARGET_XY = (-0.030, 0.030)

CONTROL_HZ = 20
SIM_HZ = 240
SUBSTEPS = SIM_HZ // CONTROL_HZ
MAX_STEPS = 350

# Action scaling: a normalised action of 1.0 moves the tip this far per step.
ACTION_XY = 0.0020  # metres
ACTION_Z = 0.0020
JAW_RATE = 0.25  # fraction of full jaw travel per step
JAW_FORCE_N = 80.0  # closing force limit of the jaws
JAW_POSITION_GAIN = 0.5  # stiff enough to hold a clamped object
JAW_VELOCITY_GAIN = 0.5
JAW_SPEED = 0.03  # m/s jaw travel speed


def joints_to_tip(yaw: float, pitch: float, insertion: float) -> np.ndarray:
    """Forward kinematics of the RCM instrument: tip position in world metres."""
    return np.array(
        [
            -math.sin(pitch) * math.cos(yaw) * insertion,
            -math.sin(pitch) * math.sin(yaw) * insertion,
            TROCAR_HEIGHT - math.cos(pitch) * insertion,
        ]
    )


def _cone_clamp(target: np.ndarray) -> np.ndarray:
    """Clamp a tip target into the region the RCM instrument can actually reach.

    A trocar-mounted instrument reaches a cone in front of it: the polar angle
    is bounded by the pitch limit, the azimuth by the yaw limit, and the depth
    by the insertion range.
    """
    rel = np.asarray(target, dtype=float) - np.array([0.0, 0.0, TROCAR_HEIGHT])
    dist = float(np.linalg.norm(rel))
    if dist < 1e-9:
        return np.array([0.0, 0.0, TROCAR_HEIGHT - TIP_MIN])
    u = rel / dist
    polar = min(math.acos(float(np.clip(-u[2], -1.0, 1.0))), PITCH_LIMIT)
    azimuth = 0.0 if math.hypot(u[0], u[1]) < 1e-12 else math.atan2(-u[1], -u[0])
    azimuth = float(np.clip(azimuth, -YAW_LIMIT, YAW_LIMIT))
    dist = float(np.clip(dist, TIP_MIN, TIP_MAX))
    return joints_to_tip(azimuth, polar, dist)


def tip_to_joints(tip: np.ndarray) -> tuple[float, float, float]:
    """Analytic inverse kinematics for the RCM instrument.

    The tip sits on a ray from the trocar, so the three RCM joints determine
    the tip position exactly: yaw and pitch set the ray, insertion sets how
    far along it the tip lies. The insertion value returned is the joint
    coordinate, the distance from the trocar to the shaft root.
    """
    tip = _cone_clamp(np.asarray(tip, dtype=float))
    rel = tip - np.array([0.0, 0.0, TROCAR_HEIGHT])
    dist = float(np.linalg.norm(rel))
    if dist < 1e-9:
        return 0.0, 0.0, INSERT_MIN
    u = rel / dist
    pitch = math.acos(float(np.clip(-u[2], -1.0, 1.0)))
    sin_pitch = math.sin(pitch)
    yaw = 0.0 if sin_pitch < 1e-9 else math.atan2(-u[1], -u[0])
    return yaw, pitch, dist - SHAFT_TO_TIP


class TransferEnv:
    """Single-instrument laparoscopic block transfer.

    Observation (11 numbers):
        tip xyz, block-minus-tip xyz, target-minus-tip xyz, jaw opening
        (normalised), block-held flag.

    Action (4 numbers): normalised tip displacement (x, y, z) and a jaw
    opening command. Actions are executed by the RCM inverse kinematics and
    position-controlled joints, which is how a dVRK-class instrument is
    driven at the tip in Cartesian space.
    """

    def __init__(self, seed: int = 0, render: bool = False, width: int = 640,
                 height: int = 480, randomize: bool = True):
        import pybullet as p  # imported here so the module can be imported without pybullet

        self._p = p
        self.width, self.height = width, height
        self.render = render
        self.randomize = randomize
        self.rng = np.random.default_rng(seed)
        self.client = p.connect(p.DIRECT)
        p.setGravity(0, 0, -9.81, physicsClientId=self.client)
        p.setTimeStep(1.0 / SIM_HZ, physicsClientId=self.client)
        p.setPhysicsEngineParameter(numSolverIterations=100, physicsClientId=self.client)
        self._build_scene()
        self._build_robot()
        self.reset()

    # ------------------------------------------------------------------ scene
    def _build_scene(self) -> None:
        p = self._p
        c = self.client
        box = p.createCollisionShape(p.GEOM_BOX, halfExtents=[0.09, 0.09, 0.005], physicsClientId=c)
        vis = p.createVisualShape(
            p.GEOM_BOX, halfExtents=[0.09, 0.09, 0.005],
            rgbaColor=[0.90, 0.88, 0.84, 1], physicsClientId=c
        )
        self.floor = p.createMultiBody(0, box, vis, [0, 0, -0.005], physicsClientId=c)
        p.changeDynamics(self.floor, -1, lateralFriction=1.0, physicsClientId=c)

        # Low walls keep the block in view if it is knocked off a pad.
        wall_t = 0.004
        wall_x = p.createCollisionShape(p.GEOM_BOX, halfExtents=[0.09, wall_t, 0.03], physicsClientId=c)
        wall_y = p.createCollisionShape(p.GEOM_BOX, halfExtents=[wall_t, 0.09, 0.03], physicsClientId=c)
        wall_vis = p.createVisualShape(
            p.GEOM_BOX, halfExtents=[0.09, wall_t, 0.03],
            rgbaColor=[0.78, 0.76, 0.72, 1], physicsClientId=c
        )
        for pos, shape in (
            ([0, 0.09, 0.03], wall_x), ([0, -0.09, 0.03], wall_x),
            ([0.09, 0, 0.03], wall_y), ([-0.09, 0, 0.03], wall_y),
        ):
            p.createMultiBody(0, shape, wall_vis, pos, physicsClientId=c)

        pad_shape = p.createCollisionShape(
            p.GEOM_BOX, halfExtents=[PAD_HALF, PAD_HALF, PAD_TOP / 2], physicsClientId=c)
        pad_vis = p.createVisualShape(
            p.GEOM_BOX, halfExtents=[PAD_HALF, PAD_HALF, PAD_TOP / 2],
            rgbaColor=[0.33, 0.42, 0.52, 1], physicsClientId=c)
        for xy in (SOURCE_XY, TARGET_XY):
            p.createMultiBody(0, pad_shape, pad_vis, [xy[0], xy[1], PAD_TOP / 2],
                              physicsClientId=c)

        # A flat marker on the target pad, so the target is visible in the video.
        mark_vis = p.createVisualShape(
            p.GEOM_CYLINDER, radius=0.0045, length=0.0004,
            rgbaColor=[0.95, 0.55, 0.20, 1], physicsClientId=c)
        self.target_marker = p.createMultiBody(
            0, -1, mark_vis, [TARGET_XY[0], TARGET_XY[1], PAD_TOP + 0.0002],
            physicsClientId=c)

        block_vis = p.createVisualShape(
            p.GEOM_BOX, halfExtents=[BLOCK_HALF, BLOCK_HALF, BLOCK_HALF],
            rgbaColor=[0.20, 0.55, 0.85, 1], physicsClientId=c)
        block_shape = p.createCollisionShape(
            p.GEOM_BOX, halfExtents=[BLOCK_HALF, BLOCK_HALF, BLOCK_HALF], physicsClientId=c)
        self.block = p.createMultiBody(
            BLOCK_MASS, block_shape, block_vis,
            [SOURCE_XY[0], SOURCE_XY[1], BLOCK_REST_Z], physicsClientId=c)
        p.changeDynamics(self.block, -1, mass=BLOCK_MASS, lateralFriction=6.0,
                         spinningFriction=0.02, restitution=0.0,
                         linearDamping=0.02, angularDamping=0.05, physicsClientId=c)

    def _build_robot(self) -> None:
        p = self._p
        urdf = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "psm_lite.urdf")
        self.robot = p.loadURDF(urdf, basePosition=[0, 0, TROCAR_HEIGHT],
                                useFixedBase=True, physicsClientId=self.client)
        self.joints = {}
        for j in range(p.getNumJoints(self.robot, physicsClientId=self.client)):
            info = p.getJointInfo(self.robot, j, physicsClientId=self.client)
            self.joints[info[1].decode()] = j
        self.tip_link = self.joints["tip"]
        for name in ("yaw", "pitch", "insertion", "jaw_left", "jaw_right"):
            p.changeDynamics(self.robot, self.joints[name], lateralFriction=6.0,
                             jointDamping=0.05, physicsClientId=self.client)

    # --------------------------------------------------------------- dynamics
    def reset(self, block_xy: tuple[float, float] | None = None,
              target_xy: tuple[float, float] | None = None) -> np.ndarray:
        p = self._p
        c = self.client
        jitter = 0.002 if self.randomize else 0.0
        if block_xy is None:
            block_xy = (SOURCE_XY[0] + self.rng.uniform(-jitter, jitter),
                        SOURCE_XY[1] + self.rng.uniform(-jitter, jitter))
        if target_xy is None:
            target_xy = (TARGET_XY[0] + self.rng.uniform(-jitter, jitter),
                         TARGET_XY[1] + self.rng.uniform(-jitter, jitter))
        self.target = np.array([target_xy[0], target_xy[1], PAD_TOP])
        p.resetBasePositionAndOrientation(
            self.target_marker, [target_xy[0], target_xy[1], PAD_TOP + 0.0002],
            [0, 0, 0, 1], physicsClientId=c)
        # The instrument has no roll joint, so its jaws close along the azimuth
        # of its approach. The block is presented square to that azimuth, which
        # is what a scrub nurse handing an instrument a block would do.
        yaw_align = math.atan2(-block_xy[1], -block_xy[0])
        quat = [0.0, 0.0, math.sin(yaw_align / 2.0), math.cos(yaw_align / 2.0)]
        p.resetBasePositionAndOrientation(
            self.block, [block_xy[0], block_xy[1], BLOCK_REST_Z], quat,
            physicsClientId=c)
        p.resetBaseVelocity(self.block, [0, 0, 0], [0, 0, 0], physicsClientId=c)
        for name, q in (("yaw", 0.0), ("pitch", 0.0), ("insertion", 0.10),
                        ("jaw_left", JAW_OPEN_Q), ("jaw_right", JAW_OPEN_Q)):
            p.resetJointState(self.robot, self.joints[name], q, physicsClientId=c)
        self.steps = 0
        self.held = False
        self._grasp_cid = None
        self.max_rcm_error = 0.0
        self.jaw = 1.0
        self._set_jaw(self.jaw)
        for _ in range(20):  # let the block settle on its pad
            p.stepSimulation(physicsClientId=c)
        self.tip = self.tip_position()
        return self.observation()

    def _set_jaw(self, frac: float) -> None:
        """Drive the jaws to an opening fraction with position control.

        The closed target sits slightly inside the object's faces, so the jaws
        hold a steady clamping force against the object instead of stepping
        inward past it.
        """
        self.jaw = float(np.clip(frac, 0.0, 1.0))
        q_target = JAW_CLOSED_Q + self.jaw * (JAW_OPEN_Q - JAW_CLOSED_Q)
        for name in ("jaw_left", "jaw_right"):
            self._p.setJointMotorControl2(
                self.robot, self.joints[name], self._p.POSITION_CONTROL,
                targetPosition=q_target, force=JAW_FORCE_N,
                positionGain=JAW_POSITION_GAIN, velocityGain=JAW_VELOCITY_GAIN,
                physicsClientId=self.client,
            )

    def tip_position(self) -> np.ndarray:
        state = self._p.getLinkState(self.robot, self.tip_link, computeForwardKinematics=True,
                                     physicsClientId=self.client)
        return np.array(state[0])

    def block_position(self) -> np.ndarray:
        pos, _ = self._p.getBasePositionAndOrientation(self.block, physicsClientId=self.client)
        return np.array(pos)

    def observation(self) -> np.ndarray:
        tip = self.tip_position()
        block = self.block_position()
        return np.concatenate(
            [tip, block - tip, self.target - tip, [self.jaw, float(self.held)]]
        ).astype(np.float64)

    def step(self, action: np.ndarray):
        p = self._p
        c = self.client
        action = np.clip(np.asarray(action, dtype=float), -1.0, 1.0)
        target_tip = self.tip_position() + np.array(
            [action[0] * ACTION_XY, action[1] * ACTION_XY, action[2] * ACTION_Z]
        )
        yaw, pitch, insertion = tip_to_joints(target_tip)
        p.setJointMotorControl2(self.robot, self.joints["yaw"], p.POSITION_CONTROL,
                                targetPosition=yaw, force=60, physicsClientId=c)
        p.setJointMotorControl2(self.robot, self.joints["pitch"], p.POSITION_CONTROL,
                                targetPosition=pitch, force=60, physicsClientId=c)
        p.setJointMotorControl2(self.robot, self.joints["insertion"], p.POSITION_CONTROL,
                                targetPosition=insertion, force=60, physicsClientId=c)
        self._set_jaw(self.jaw + action[3] * JAW_RATE)
        for _ in range(SUBSTEPS):
            p.stepSimulation(physicsClientId=c)
        self.steps += 1
        self.max_rcm_error = max(self.max_rcm_error, self._rcm_error())
        self._update_grasp()
        info = {"success": self.success(), "steps": self.steps}
        reward = 1.0 if info["success"] else -0.01
        done = bool(info["success"] or self.steps >= MAX_STEPS)
        return self.observation(), reward, done, info

    def _update_grasp(self) -> None:
        """Model the grasp as a stiff constraint while the jaws are closed.

        Contact-only grasping of a small object is numerically marginal in this
        contact model, so closing the jaws on an object that is between them
        creates a fixed constraint and opening them removes it. The approach,
        the jaw timing, the transport, the release and the placement are real
        physics; slip and deformation inside the jaws are not simulated. This
        is stated in docs/LAPAROSCOPIC_SIM.md.
        """
        p = self._p
        c = self.client
        tip = self.tip_position()
        block = self.block_position()
        between = (np.linalg.norm(block[0:2] - tip[0:2]) < 0.006
                   and abs(block[2] - tip[2]) < 0.006)
        if self.jaw < 0.5 and between and self._grasp_cid is None:
            link = self.joints["insertion"]
            state = p.getLinkState(self.robot, link, computeForwardKinematics=True,
                                   physicsClientId=c)
            inv_pos, inv_orn = p.invertTransform(state[4], state[5])
            b_pos, b_orn = p.getBasePositionAndOrientation(self.block, physicsClientId=c)
            rel_pos, rel_orn = p.multiplyTransforms(inv_pos, inv_orn, b_pos, b_orn)
            self._grasp_cid = p.createConstraint(
                self.robot, link, self.block, -1, p.JOINT_FIXED, [0, 0, 0],
                rel_pos, [0, 0, 0], childFrameOrientation=rel_orn,
                physicsClientId=c,
            )
            for name in ("jaw_left", "jaw_right"):
                p.setCollisionFilterPair(self.robot, self.block, self.joints[name], -1,
                                         0, physicsClientId=c)
            self.held = True
        elif self.jaw > 0.6 and self._grasp_cid is not None:
            p.removeConstraint(self._grasp_cid, physicsClientId=c)
            self._grasp_cid = None
            for name in ("jaw_left", "jaw_right"):
                p.setCollisionFilterPair(self.robot, self.block, self.joints[name], -1,
                                         1, physicsClientId=c)
            self.held = False

    def _rcm_error(self) -> float:
        """Distance from the trocar to the shaft axis: zero for an ideal RCM."""
        tip = self.tip_position()
        trocar = np.array([0.0, 0.0, TROCAR_HEIGHT])
        axis = tip - trocar
        norm = np.linalg.norm(axis)
        if norm < 1e-9:
            return float(norm)
        return float(np.linalg.norm(np.cross(trocar - tip, axis / norm)))

    def placement_error(self) -> float:
        block = self.block_position()
        return float(math.hypot(block[0] - self.target[0], block[1] - self.target[1]))

    def success(self) -> bool:
        block = self.block_position()
        on_pad = block[2] < PAD_TOP + BLOCK_HALF + 0.002
        clear = np.linalg.norm(self.tip_position() - block) > 0.03
        return bool(self.placement_error() < 0.0030 and on_pad and clear and self.jaw > 0.6)

    # ---------------------------------------------------------------- camera
    def camera(self):
        """Endoscope-style view: from above the trocar looking down into the box."""
        p = self._p
        view = p.computeViewMatrix(
            cameraEyePosition=[-0.030, 0.0, 0.46],
            cameraTargetPosition=[-0.030, 0.0, 0.0],
            cameraUpVector=[0.0, 1.0, 0.0],
            physicsClientId=self.client,
        )
        proj = p.computeProjectionMatrixFOV(
            fov=26.0, aspect=self.width / self.height, nearVal=0.05, farVal=1.0,
            physicsClientId=self.client,
        )
        return view, proj

    def render_frame(self) -> np.ndarray:
        p = self._p
        view, proj = self.camera()
        _, _, rgb, _, _ = p.getCameraImage(
            self.width, self.height, viewMatrix=view, projectionMatrix=proj,
            renderer=p.ER_TINY_RENDERER, physicsClientId=self.client,
        )
        return np.asarray(rgb, dtype=np.uint8)[:, :, :3]

    def close(self) -> None:
        try:
            self._p.disconnect(physicsClientId=self.client)
        except Exception:
            pass

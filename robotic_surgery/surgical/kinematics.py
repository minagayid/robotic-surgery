"""Serial-chain kinematics: forward kinematics, Jacobians, and damped-least-squares IK.

The solver is deterministic: the same seed pose, target, and iteration budget
produce the same joint vector on every run. That property is what makes the
recorded sessions replayable.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from .linalg import (
    Mat3,
    Transform,
    Vec3,
    add,
    clamp,
    cross,
    mat_transpose,
    mat_vec,
    norm,
    rot_axis,
    scale,
    solve_linear,
    sub,
)

REVOLUTE = "revolute"
PRISMATIC = "prismatic"


@dataclass(frozen=True)
class JointSpec:
    """One joint of a serial chain. Revolute angles in radians, prismatic in metres."""

    name: str
    kind: str
    axis: Vec3
    origin: Vec3 = (0.0, 0.0, 0.0)
    low: float = -math.pi
    high: float = math.pi
    max_velocity: float = 1.0
    max_acceleration: float = 4.0
    max_torque: float = 20.0

    def __post_init__(self) -> None:
        if self.kind not in {REVOLUTE, PRISMATIC}:
            raise ValueError(f"unsupported joint kind: {self.kind}")
        if not self.name or not self.name.strip():
            raise ValueError("joint name must not be empty")
        if not math.isfinite(self.low) or not math.isfinite(self.high) or self.low >= self.high:
            raise ValueError(f"joint {self.name} has invalid limits")
        if norm(self.axis) < 1e-9:
            raise ValueError(f"joint {self.name} axis must be non-zero")
        if self.max_velocity <= 0 or self.max_acceleration <= 0 or self.max_torque <= 0:
            raise ValueError(f"joint {self.name} motion limits must be positive")

    def clamp(self, value: float) -> float:
        return clamp(float(value), self.low, self.high)


@dataclass(frozen=True)
class IKResult:
    joints: tuple[float, ...]
    position_error_m: float
    orientation_error_rad: float
    iterations: int
    converged: bool
    limit_clamped: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "joints": list(self.joints),
            "position_error_m": self.position_error_m,
            "orientation_error_rad": self.orientation_error_rad,
            "iterations": self.iterations,
            "converged": self.converged,
            "limit_clamped": self.limit_clamped,
        }


class SerialChain:
    """A rigid serial chain built from joint specs, each with its own offset."""

    def __init__(self, joints: Sequence[JointSpec]) -> None:
        if not joints:
            raise ValueError("a chain needs at least one joint")
        self.joints = tuple(joints)

    @property
    def dof(self) -> int:
        return len(self.joints)

    def _joint_transform(self, joint: JointSpec, value: float) -> Transform:
        offset = Transform(translation=joint.origin)
        if joint.kind == REVOLUTE:
            motion = Transform(rotation=rot_axis(joint.axis, value))
        else:
            motion = Transform(translation=scale(joint.axis, value))
        return offset.compose(motion)

    def forward(self, joints: Sequence[float]) -> Transform:
        if len(joints) != self.dof:
            raise ValueError(f"expected {self.dof} joint values, got {len(joints)}")
        frame = Transform()
        for joint, value in zip(self.joints, joints):
            frame = frame.compose(self._joint_transform(joint, float(value)))
        return frame

    def frames(self, joints: Sequence[float]) -> list[Transform]:
        """World-frame transform of every joint frame, in chain order."""
        if len(joints) != self.dof:
            raise ValueError(f"expected {self.dof} joint values, got {len(joints)}")
        out: list[Transform] = []
        frame = Transform()
        for joint, value in zip(self.joints, joints):
            frame = frame.compose(self._joint_transform(joint, float(value)))
            out.append(frame)
        return out

    def jacobian(self, joints: Sequence[float]) -> list[list[float]]:
        """6xN geometric Jacobian in the chain base frame."""
        tip = self.forward(joints).translation
        frames = self.frames(joints)
        rows: list[list[float]] = [[] for _ in range(6)]
        previous = Transform()
        for index, (joint, value, frame) in enumerate(zip(self.joints, joints, frames)):
            origin = frame.apply((0.0, 0.0, 0.0))
            axis_world = previous.apply_vector(joint.axis)
            if joint.kind == REVOLUTE:
                linear = cross(axis_world, sub(tip, origin))
                angular = axis_world
            else:
                linear = axis_world
                angular = (0.0, 0.0, 0.0)
            rows[0].append(linear[0])
            rows[1].append(linear[1])
            rows[2].append(linear[2])
            rows[3].append(angular[0])
            rows[4].append(angular[1])
            rows[5].append(angular[2])
            previous = frame
        return rows

    def inverse(
        self,
        target: Transform,
        seed: Sequence[float],
        *,
        max_iterations: int = 120,
        tolerance_m: float = 1e-4,
        tolerance_rad: float = 1e-3,
        damping: float = 0.05,
        step_limit: float = 0.35,
    ) -> IKResult:
        if len(seed) != self.dof:
            raise ValueError("seed must match chain dof")
        if max_iterations < 1:
            raise ValueError("max_iterations must be positive")
        q = [float(value) for value in seed]
        clamped_any = False
        position_error = math.inf
        orientation_error = math.inf
        iterations = 0
        for iterations in range(1, max_iterations + 1):
            frame = self.forward(q)
            position_error = norm(sub(target.translation, frame.translation))
            rotation_delta = mat_transpose(frame.rotation)
            error_rot = mat_vec(rotation_delta, (0.0, 0.0, 0.0))
            # Orientation error as the axis-angle vector of R_target * R_current^T.
            rel = _mul3(target.rotation, mat_transpose(frame.rotation))
            axis, angle = _axis_angle(rel)
            orientation_error = angle
            if position_error <= tolerance_m and orientation_error <= tolerance_rad:
                break
            error = [
                target.translation[0] - frame.translation[0],
                target.translation[1] - frame.translation[1],
                target.translation[2] - frame.translation[2],
                axis[0] * angle,
                axis[1] * angle,
                axis[2] * angle,
            ]
            jac = self.jacobian(q)
            step = _dls_step(jac, error, damping)
            if step is None:
                break
            largest = max(abs(value) for value in step)
            if largest > step_limit:
                step = [value * step_limit / largest for value in step]
            for index, delta in enumerate(step):
                joint = self.joints[index]
                updated = joint.clamp(q[index] + delta)
                if updated != q[index] + delta:
                    clamped_any = True
                q[index] = updated
            _ = error_rot
        frame = self.forward(q)
        position_error = norm(sub(target.translation, frame.translation))
        rel = _mul3(target.rotation, mat_transpose(frame.rotation))
        _, orientation_error = _axis_angle(rel)
        converged = position_error <= tolerance_m and orientation_error <= tolerance_rad
        return IKResult(tuple(q), position_error, orientation_error, iterations, converged, clamped_any)


def _mul3(a: Mat3, b: Mat3) -> Mat3:
    return tuple(
        tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3)
    )  # type: ignore[return-value]


def _axis_angle(rotation: Mat3) -> tuple[Vec3, float]:
    trace = rotation[0][0] + rotation[1][1] + rotation[2][2]
    angle = math.acos(clamp((trace - 1.0) / 2.0, -1.0, 1.0))
    if angle < 1e-9:
        return (0.0, 0.0, 1.0), 0.0
    if abs(math.pi - angle) < 1e-6:
        # Near pi the symmetric part is used to recover the axis.
        x = math.sqrt(max(0.0, (rotation[0][0] + 1.0) / 2.0))
        y = math.sqrt(max(0.0, (rotation[1][1] + 1.0) / 2.0))
        z = math.sqrt(max(0.0, (rotation[2][2] + 1.0) / 2.0))
        return (x, y, z), angle
    axis = (
        rotation[2][1] - rotation[1][2],
        rotation[0][2] - rotation[2][0],
        rotation[1][0] - rotation[0][1],
    )
    return _normalize(axis), angle


def _normalize(vector: Vec3) -> Vec3:
    length = norm(vector)
    if length < 1e-12:
        return (0.0, 0.0, 1.0)
    return scale(vector, 1.0 / length)


def _dls_step(jacobian: list[list[float]], error: Sequence[float], damping: float) -> list[float] | None:
    """dq = J^T (J J^T + lambda^2 I)^-1 e, solved without numpy."""
    rows = len(jacobian)
    cols = len(jacobian[0])
    if len(error) != rows:
        raise ValueError("error vector must match jacobian rows")
    jjt = [[sum(jacobian[i][k] * jacobian[j][k] for k in range(cols)) for j in range(rows)] for i in range(rows)]
    for i in range(rows):
        jjt[i][i] += damping * damping
    try:
        y = solve_linear(jjt, list(error))
    except ValueError:
        return None
    return [sum(jacobian[i][k] * y[i] for i in range(rows)) for k in range(cols)]


def chain_joint_limits(chain: SerialChain) -> list[tuple[float, float]]:
    return [(joint.low, joint.high) for joint in chain.joints]


def interpolate_joints(start: Sequence[float], end: Sequence[float], fraction: float) -> tuple[float, ...]:
    t = clamp(float(fraction), 0.0, 1.0)
    return tuple(a + (b - a) * t for a, b in zip(start, end))


def add_vectors(a: Vec3, b: Vec3) -> Vec3:
    return add(a, b)

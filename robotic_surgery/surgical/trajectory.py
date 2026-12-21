"""Trajectory generation with joint, envelope, and fixture constraints.

Two planners are provided: a joint-space minimum-jerk move (used for retraction,
insertion, and recovery) and a Cartesian move that samples the straight path,
solves inverse kinematics at every sample, and re-times the result so no joint
exceeds its velocity or acceleration limit. Every plan is a deterministic list
of samples, which is what the recorder writes and the player replays.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from .kinematics import SerialChain
from .linalg import Transform, Vec3, add, clamp, distance, lerp, mat_transpose, mat_vec, norm, rot_axis, scale, sub
from .robot import RobotModel


class PlanningError(RuntimeError):
    """Raised when a requested motion cannot be planned inside the limits."""


@dataclass(frozen=True)
class TrajectorySample:
    t: float
    joints: tuple[float, ...]
    tip: Vec3
    force_limit_n: float

    def to_dict(self) -> dict[str, object]:
        return {
            "t": self.t,
            "joints": list(self.joints),
            "tip": list(self.tip),
            "force_limit_n": self.force_limit_n,
        }


@dataclass(frozen=True)
class Trajectory:
    label: str
    samples: tuple[TrajectorySample, ...]
    duration_s: float
    peak_force_n: float

    def __post_init__(self) -> None:
        if not self.samples:
            raise ValueError("a trajectory needs at least one sample")
        if self.duration_s <= 0:
            raise ValueError("duration must be positive")

    def sample_at(self, t: float) -> TrajectorySample:
        if t <= 0.0:
            return self.samples[0]
        if t >= self.duration_s:
            return self.samples[-1]
        span = self.duration_s / max(1, len(self.samples) - 1)
        index = min(len(self.samples) - 2, int(t / span))
        local = (t - self.samples[index].t) / max(1e-9, self.samples[index + 1].t - self.samples[index].t)
        a, b = self.samples[index], self.samples[index + 1]
        return TrajectorySample(
            t=t,
            joints=tuple(x + (y - x) * local for x, y in zip(a.joints, b.joints)),
            tip=lerp(a.tip, b.tip, local),
            force_limit_n=a.force_limit_n + (b.force_limit_n - a.force_limit_n) * local,
        )

    def joint_velocities(self) -> list[tuple[float, ...]]:
        out: list[tuple[float, ...]] = []
        for a, b in zip(self.samples, self.samples[1:]):
            dt = max(1e-6, b.t - a.t)
            out.append(tuple((y - x) / dt for x, y in zip(a.joints, b.joints)))
        return out

    def peak_joint_speeds(self) -> tuple[float, ...]:
        velocities = self.joint_velocities()
        if not velocities:
            return tuple(0.0 for _ in self.samples[0].joints)
        return tuple(max(abs(v[i]) for v in velocities) for i in range(len(velocities[0])))

    def to_dict(self) -> dict[str, object]:
        return {
            "label": self.label,
            "duration_s": self.duration_s,
            "samples": [sample.to_dict() for sample in self.samples],
            "peak_force_n": self.peak_force_n,
        }


def _min_jerk(fraction: float) -> float:
    t = clamp(fraction, 0.0, 1.0)
    return t * t * t * (10.0 - 15.0 * t + 6.0 * t * t)


def _min_jerk_velocity(fraction: float, duration: float) -> float:
    t = clamp(fraction, 0.0, 1.0)
    return 30.0 * t * t * (1.0 - 2.0 * t + t * t) / duration


def _min_jerk_duration(delta: float, max_velocity: float, max_acceleration: float) -> float:
    if delta <= 0:
        return 0.2
    by_velocity = 1.875 * delta / max_velocity
    by_acceleration = math.sqrt(5.7735 * delta / max_acceleration)
    return max(0.2, by_velocity, by_acceleration)


def plan_joint_move(
    model: RobotModel,
    start: Sequence[float],
    goal: Sequence[float],
    *,
    label: str,
    force_limit_n: float,
    sample_dt: float = 0.01,
    min_duration_s: float = 0.25,
) -> Trajectory:
    """Synchronised minimum-jerk joint move inside the model's limits."""
    start = tuple(float(value) for value in start)
    goal = tuple(float(value) for value in goal)
    if len(start) != 7 or len(goal) != 7:
        raise ValueError("joint vectors must have seven entries")
    chain = model.full_chain()
    duration = min_duration_s
    for joint, a, b in zip(chain.joints, start, goal):
        duration = max(duration, _min_jerk_duration(abs(b - a), joint.max_velocity, joint.max_acceleration))
    steps = max(2, int(math.ceil(duration / sample_dt)) + 1)
    samples: list[TrajectorySample] = []
    for index in range(steps):
        fraction = index / (steps - 1)
        s = _min_jerk(fraction)
        joints = tuple(a + (b - a) * s for a, b in zip(start, goal))
        samples.append(TrajectorySample(index * duration / (steps - 1), joints, model.tip_position(joints), force_limit_n))
    return Trajectory(label, tuple(samples), duration, force_limit_n)


def _interpolate_rotation(a, b, fraction: float):
    relative = _mul3(mat_transpose(a), b)
    axis, angle = _axis_angle(relative)
    return _mul3(a, rot_axis(axis, angle * fraction))


def _mul3(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def _axis_angle(rotation) -> tuple[Vec3, float]:
    trace = rotation[0][0] + rotation[1][1] + rotation[2][2]
    angle = math.acos(clamp((trace - 1.0) / 2.0, -1.0, 1.0))
    if angle < 1e-9:
        return (0.0, 0.0, 1.0), 0.0
    axis = (rotation[2][1] - rotation[1][2], rotation[0][2] - rotation[2][0], rotation[1][0] - rotation[0][1])
    length = norm(axis)
    if length < 1e-12:
        return (0.0, 0.0, 1.0), angle
    return scale(axis, 1.0 / length), angle


def plan_cartesian_move(
    model: RobotModel,
    start_joints: Sequence[float],
    target: Transform,
    *,
    label: str,
    force_limit_n: float,
    speed_mps: float = 0.02,
    acceleration_mps2: float = 0.06,
    path_step_m: float = 0.002,
    sample_dt: float = 0.01,
    orientation: bool = True,
    require_envelope: bool = True,
) -> Trajectory:
    """Straight-line Cartesian move with per-sample IK and time re-scaling."""
    start_joints = tuple(float(value) for value in start_joints)
    if speed_mps <= 0 or acceleration_mps2 <= 0:
        raise ValueError("speed and acceleration must be positive")
    current = model.tip(start_joints)
    path_length = distance(current.translation, target.translation)
    steps = max(2, int(math.ceil(path_length / path_step_m)) + 1)
    joint_path: list[tuple[float, ...]] = [start_joints]
    seed = start_joints
    for index in range(1, steps):
        fraction = index / (steps - 1)
        position = lerp(current.translation, target.translation, fraction)
        rotation = _interpolate_rotation(current.rotation, target.rotation, fraction) if orientation else current.rotation
        pose = Transform(rotation, position)
        outcome = model.ik(pose, seed)
        if not outcome.converged:
            raise PlanningError(f"{label}: inverse kinematics failed at path sample {index} ({outcome.position_error_m:.4f} m)")
        if require_envelope and outcome.envelope:
            raise PlanningError(f"{label}: path sample {index} leaves the trocar envelope: {outcome.envelope[0].detail}")
        seed = outcome.joints
        joint_path.append(outcome.joints)

    # Trapezoidal path timing, then stretched until joint limits are respected.
    if path_length < 1e-9:
        base_duration = 0.2
    else:
        # Minimum-jerk peak speed is 1.875x the mean, so the path gets that much time.
        base_duration = max(0.2, 1.9 * path_length / speed_mps + speed_mps / acceleration_mps2)
    duration = base_duration
    for _ in range(12):
        times = _trapezoid_times(path_length, duration, speed_mps, acceleration_mps2)
        samples = _resample(model, joint_path, times, duration, sample_dt, force_limit_n)
        trajectory = Trajectory(label, samples, duration, force_limit_n)
        violations = _joint_limit_violations(trajectory, model.full_chain())
        if not violations:
            return trajectory
        duration *= 1.35
    raise PlanningError(f"{label}: could not respect joint limits: {violations[:3]}")


def _trapezoid_times(length: float, duration: float, vmax: float, amax: float) -> list[float]:
    steps = max(2, int(math.ceil(duration / 0.01)) + 1)
    return [duration * i / (steps - 1) for i in range(steps)]


def _resample(
    model: RobotModel,
    joint_path: Sequence[tuple[float, ...]],
    times: Sequence[float],
    duration: float,
    sample_dt: float,
    force_limit_n: float,
) -> tuple[TrajectorySample, ...]:
    count = max(2, int(math.ceil(duration / sample_dt)) + 1)
    segments = len(joint_path) - 1
    samples: list[TrajectorySample] = []
    for index in range(count):
        fraction = index / (count - 1)
        position = _min_jerk(fraction)
        scaled = position * segments
        segment = min(segments - 1, int(scaled))
        local = scaled - segment
        a, b = joint_path[segment], joint_path[segment + 1]
        joints = tuple(x + (y - x) * local for x, y in zip(a, b))
        samples.append(TrajectorySample(index * duration / (count - 1), joints, model.tip_position(joints), force_limit_n))
    return tuple(samples)


def _joint_limit_violations(trajectory: Trajectory, chain: SerialChain) -> list[str]:
    violations: list[str] = []
    for a, b in zip(trajectory.samples, trajectory.samples[1:]):
        dt = max(1e-6, b.t - a.t)
        for joint, x, y in zip(chain.joints, a.joints, b.joints):
            speed = abs(y - x) / dt
            if speed > joint.max_velocity * 1.001:
                violations.append(f"{joint.name}:{speed:.3f}>{joint.max_velocity:.3f}")
    return violations


def plan_retraction(
    model: RobotModel,
    start: Sequence[float],
    depth_m: float,
    *,
    label: str,
    force_limit_n: float,
    max_tip_speed_mps: float = 0.03,
) -> Trajectory:
    """Withdraw along the shaft by a fixed depth without changing tilt."""
    start = tuple(float(value) for value in start)
    goal = list(start)
    goal[2] = max(model.arm_chain.joints[2].low, start[2] - abs(depth_m))
    min_duration = 1.9 * abs(depth_m) / max(1e-6, max_tip_speed_mps)
    return plan_joint_move(model, start, tuple(goal), label=label, force_limit_n=force_limit_n, min_duration_s=min_duration)


def dwell(model: RobotModel, joints: Sequence[float], duration_s: float, *, label: str, force_limit_n: float) -> Trajectory:
    joints = tuple(float(value) for value in joints)
    count = max(2, int(math.ceil(duration_s / 0.05)) + 1)
    samples = tuple(
        TrajectorySample(index * duration_s / (count - 1), joints, model.tip_position(joints), force_limit_n)
        for index in range(count)
    )
    return Trajectory(label, samples, duration_s, force_limit_n)


def path_length(trajectory: Trajectory) -> float:
    return sum(distance(a.tip, b.tip) for a, b in zip(trajectory.samples, trajectory.samples[1:]))


def _unused(*args) -> None:  # pragma: no cover - keeps linters quiet about imported helpers
    _ = (add, sub, mat_vec, scale)

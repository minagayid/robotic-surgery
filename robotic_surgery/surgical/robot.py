"""Patient-side manipulator models for the three supported specialties.

Geometry follows the dVRK-style remote-centre layout: the first two joints
rotate about a fixed trocar point, the third inserts the instrument shaft
through it, and the distal joints carry the wrist and jaws. Because the shaft
is built along the insertion axis that starts at the remote centre, the
remote-centre constraint is structural rather than a soft controller goal, and
``rcm_error`` is a check on the model rather than a correction.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence

from .kinematics import PRISMATIC, REVOLUTE, JointSpec, SerialChain
from .linalg import Transform, Vec3, add, cross, dot, normalize, scale, sub, norm

TWO_PI = 2.0 * math.pi


@dataclass(frozen=True)
class RcmEnvelope:
    """Cone-and-depth envelope around the trocar that the shaft may occupy."""

    max_tilt_rad: float
    min_depth_m: float
    max_depth_m: float

    def __post_init__(self) -> None:
        if not 0.0 < self.max_tilt_rad < math.pi / 2:
            raise ValueError("max_tilt_rad must be between 0 and pi/2")
        if not 0.0 < self.min_depth_m < self.max_depth_m:
            raise ValueError("depth limits must be positive and ordered")


@dataclass(frozen=True)
class EnvelopeViolation:
    kind: str
    magnitude: float
    detail: str

    def to_dict(self) -> dict[str, object]:
        return {"kind": self.kind, "magnitude": self.magnitude, "detail": self.detail}


def _psm_joints(*, insertion: tuple[float, float], wrist: float, jaw: float, velocity_scale: float = 1.0) -> list[JointSpec]:
    return [
        JointSpec("yaw", REVOLUTE, (0.0, 0.0, 1.0), low=-1.45, high=1.45, max_velocity=0.9 * velocity_scale, max_acceleration=3.0, max_torque=40.0),
        JointSpec("pitch", REVOLUTE, (0.0, 1.0, 0.0), low=-1.35, high=1.35, max_velocity=0.9 * velocity_scale, max_acceleration=3.0, max_torque=40.0),
        JointSpec("insertion", PRISMATIC, (1.0, 0.0, 0.0), low=insertion[0], high=insertion[1], max_velocity=0.12 * velocity_scale, max_acceleration=0.5, max_torque=60.0),
        JointSpec("roll", REVOLUTE, (1.0, 0.0, 0.0), low=-TWO_PI, high=TWO_PI, max_velocity=3.0 * velocity_scale, max_acceleration=12.0, max_torque=6.0),
        JointSpec("wrist_pitch", REVOLUTE, (0.0, 0.0, 1.0), origin=(0.010, 0.0, 0.0), low=-wrist, high=wrist, max_velocity=2.4 * velocity_scale, max_acceleration=10.0, max_torque=3.0),
        JointSpec("wrist_yaw", REVOLUTE, (0.0, 1.0, 0.0), origin=(0.014, 0.0, 0.0), low=-wrist, high=wrist, max_velocity=2.4 * velocity_scale, max_acceleration=10.0, max_torque=3.0),
        JointSpec("jaw", REVOLUTE, (0.0, 0.0, 1.0), origin=(0.0, 0.0, 0.0), low=0.0, high=jaw, max_velocity=1.5, max_acceleration=8.0, max_torque=1.5),
    ]


@dataclass(frozen=True)
class RobotModel:
    """One patient-side manipulator with its arm chain and jaw joint."""

    name: str
    specialty: str
    arm_chain: SerialChain
    jaw_joint: JointSpec
    envelope: RcmEnvelope
    base: Transform = field(default_factory=Transform)
    home: tuple[float, ...] = ()
    nominal_axis: Vec3 = (1.0, 0.0, 0.0)
    # Forward kinematics for the last few joint vectors. One command asks for the
    # tip at the state and at the commanded joints several times over - the patient
    # side, the supervisor, the envelope check - and the answer is a pure function
    # of the joints, so it is computed once per joint vector and reused. Transforms
    # are frozen, so a cached value cannot be mutated by a caller.
    _tip_cache: dict[tuple[float, ...], Transform] = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.arm_chain.dof != 6:
            raise ValueError("arm chain must have six joints (jaw is separate)")
        if self.home and len(self.home) != 7:
            raise ValueError("home pose must cover six arm joints and the jaw")
        if not self.home:
            object.__setattr__(self, "home", (0.0, 0.0, 0.20, 0.0, 0.0, 0.0, 0.6))

    @property
    def dof(self) -> int:
        return 7

    @property
    def rcm_local(self) -> Vec3:
        return (0.0, 0.0, 0.0)

    @property
    def rcm_world(self) -> Vec3:
        return self.base.apply(self.rcm_local)

    def arm(self, joints: Sequence[float]) -> tuple[float, ...]:
        if len(joints) != 7:
            raise ValueError("joint vector must cover six arm joints and the jaw")
        return tuple(float(value) for value in joints[:6])

    def full_chain(self) -> SerialChain:
        return SerialChain([*self.arm_chain.joints, self.jaw_joint])

    def tip(self, joints: Sequence[float]) -> Transform:
        key = tuple(float(value) for value in joints)
        cached = self._tip_cache.get(key)
        if cached is None:
            cached = self.base.compose(self.full_chain().forward(key))
            if len(self._tip_cache) >= 128:
                self._tip_cache.clear()
            self._tip_cache[key] = cached
        return cached

    def arm_tip(self, joints: Sequence[float]) -> Transform:
        return self.base.compose(self.arm_chain.forward(self.arm(joints)))

    def tip_position(self, joints: Sequence[float]) -> Vec3:
        return self.tip(joints).translation

    def shaft_frame(self, joints: Sequence[float]) -> Transform:
        """Frame of the instrument shaft at the remote centre (x is the shaft)."""
        frames = self.arm_chain.frames(self.arm(joints))
        return self.base.compose(frames[2])

    def shaft_direction(self, joints: Sequence[float]) -> Vec3:
        return self.shaft_frame(joints).apply_vector((1.0, 0.0, 0.0))

    def insertion_depth(self, joints: Sequence[float]) -> float:
        return float(self.arm(joints)[2])

    def rcm_error(self, joints: Sequence[float]) -> float:
        """Perpendicular distance from the trocar point to the shaft axis."""
        frame = self.shaft_frame(joints)
        direction = frame.apply_vector((1.0, 0.0, 0.0))
        to_trocar = sub(self.rcm_world, frame.translation)
        return norm(sub(to_trocar, scale(direction, dot(to_trocar, direction))))

    def tilt(self, joints: Sequence[float]) -> float:
        direction = self.shaft_direction(joints)
        reference = self.base.apply_vector(normalize(self.nominal_axis))
        return math.acos(max(-1.0, min(1.0, dot(direction, reference))))

    def envelope_violations(self, joints: Sequence[float]) -> list[EnvelopeViolation]:
        out: list[EnvelopeViolation] = []
        tilt = self.tilt(joints)
        if tilt > self.envelope.max_tilt_rad:
            out.append(EnvelopeViolation("tilt", tilt, f"shaft tilt {math.degrees(tilt):.1f} deg exceeds {math.degrees(self.envelope.max_tilt_rad):.1f} deg"))
        depth = norm(sub(self.tip_position(joints), self.rcm_world))
        if depth < self.envelope.min_depth_m:
            out.append(EnvelopeViolation("depth_low", self.envelope.min_depth_m - depth, "insertion shallower than the envelope"))
        if depth > self.envelope.max_depth_m:
            out.append(EnvelopeViolation("depth_high", depth - self.envelope.max_depth_m, "insertion deeper than the envelope"))
        rcm = self.rcm_error(joints)
        if rcm > 1e-6:
            out.append(EnvelopeViolation("rcm", rcm, "shaft misses the trocar point"))
        return out

    def joint_violations(self, joints: Sequence[float]) -> list[tuple[str, float]]:
        out: list[tuple[str, float]] = []
        chain = self.full_chain()
        for joint, value in zip(chain.joints, joints):
            if value < joint.low - 1e-9 or value > joint.high + 1e-9:
                out.append((joint.name, float(value)))
        return out

    def clamped(self, joints: Sequence[float]) -> tuple[float, ...]:
        chain = self.full_chain()
        return tuple(joint.clamp(value) for joint, value in zip(chain.joints, joints))

    def tip_pose_target(self, position: Vec3, rotation=None) -> Transform:
        from .linalg import mat_identity

        return Transform(rotation or mat_identity(), position)

    def ik(self, target: Transform, seed: Sequence[float], **kwargs) -> "IKOutcome":
        from .kinematics import IKResult

        local = self.base.inverse().compose(target)
        result: IKResult = self.arm_chain.inverse(local, self.arm(seed), **kwargs)
        joints = tuple(result.joints) + (float(seed[6]) if len(seed) > 6 else 0.6,)
        return IKOutcome(result, joints, self)

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "specialty": self.specialty,
            "dof": self.dof,
            "rcm_world": list(self.rcm_world),
            "envelope": {
                "max_tilt_rad": self.envelope.max_tilt_rad,
                "min_depth_m": self.envelope.min_depth_m,
                "max_depth_m": self.envelope.max_depth_m,
            },
            "joints": [
                {
                    "name": joint.name,
                    "kind": joint.kind,
                    "low": joint.low,
                    "high": joint.high,
                    "max_velocity": joint.max_velocity,
                }
                for joint in self.full_chain().joints
            ],
        }


@dataclass(frozen=True)
class IKOutcome:
    result: object
    joints: tuple[float, ...]
    model: RobotModel

    @property
    def converged(self) -> bool:
        return bool(getattr(self.result, "converged", False))

    @property
    def position_error_m(self) -> float:
        return float(getattr(self.result, "position_error_m", math.inf))

    @property
    def orientation_error_rad(self) -> float:
        return float(getattr(self.result, "orientation_error_rad", math.inf))

    @property
    def envelope(self) -> list[EnvelopeViolation]:
        return self.model.envelope_violations(self.joints)

    def to_dict(self) -> dict[str, object]:
        return {
            "joints": list(self.joints),
            "converged": self.converged,
            "position_error_m": self.position_error_m,
            "orientation_error_rad": self.orientation_error_rad,
            "envelope": [item.to_dict() for item in self.envelope],
        }


def general_surgery_robot() -> RobotModel:
    """7-DOF laparoscopic PSM for abdominal and thoracic procedures."""

    return RobotModel(
        name="psm-general",
        specialty="general",
        arm_chain=SerialChain(_psm_joints(insertion=(0.12, 0.30), wrist=1.2, jaw=1.3)[:6]),
        jaw_joint=_psm_joints(insertion=(0.12, 0.30), wrist=1.2, jaw=1.3)[6],
        envelope=RcmEnvelope(max_tilt_rad=math.radians(55.0), min_depth_m=0.12, max_depth_m=0.30),
        home=(0.0, 0.0, 0.20, 0.0, 0.0, 0.0, 0.6),
    )


def dental_surgery_robot() -> RobotModel:
    """Fine-scale PSM for intraoral implant and restorative work."""

    return RobotModel(
        name="psm-dental",
        specialty="dental",
        arm_chain=SerialChain(_psm_joints(insertion=(0.05, 0.16), wrist=0.9, jaw=0.9, velocity_scale=0.35)[:6]),
        jaw_joint=_psm_joints(insertion=(0.05, 0.16), wrist=0.9, jaw=0.9, velocity_scale=0.35)[6],
        envelope=RcmEnvelope(max_tilt_rad=math.radians(35.0), min_depth_m=0.05, max_depth_m=0.16),
        home=(0.0, 0.0, 0.09, 0.0, 0.0, 0.0, 0.4),
    )


def veterinary_surgery_robot() -> RobotModel:
    """Larger-workspace PSM for canine and feline abdominal surgery."""

    return RobotModel(
        name="psm-veterinary",
        specialty="veterinary",
        arm_chain=SerialChain(_psm_joints(insertion=(0.085, 0.32), wrist=1.35, jaw=1.4, velocity_scale=0.8)[:6]),
        jaw_joint=_psm_joints(insertion=(0.085, 0.32), wrist=1.35, jaw=1.4, velocity_scale=0.8)[6],
        envelope=RcmEnvelope(max_tilt_rad=math.radians(60.0), min_depth_m=0.10, max_depth_m=0.32),
        home=(0.0, 0.0, 0.19, 0.0, 0.0, 0.0, 0.7),
    )


SPECIALTY_ROBOTS = {
    "general": general_surgery_robot,
    "dental": dental_surgery_robot,
    "veterinary": veterinary_surgery_robot,
}


def robot_for_specialty(specialty: str) -> RobotModel:
    try:
        return SPECIALTY_ROBOTS[specialty]()
    except KeyError as exc:
        raise ValueError(f"unsupported specialty: {specialty}") from exc


def workspace_points(model: RobotModel, samples: int = 12) -> list[Vec3]:
    """A deterministic sampling of the reachable tip cloud inside the envelope."""
    points: list[Vec3] = []
    home = model.home
    for yaw in range(-2, 3):
        for pitch in range(-2, 3):
            joints = list(home)
            joints[0] = home[0] + yaw * 0.28
            joints[1] = home[1] + pitch * 0.2
            for depth in (model.envelope.min_depth_m + 0.03, (model.envelope.min_depth_m + model.envelope.max_depth_m) / 2, model.envelope.max_depth_m - 0.05):
                joints[2] = depth
                if len(points) >= samples:
                    return points
                points.append(model.tip_position(tuple(joints)))
    return points

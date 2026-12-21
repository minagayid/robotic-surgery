"""Close the loop: tracked pixels become the state the supervisor acts on.

``PoseGuardedController`` takes a camera image, recovers the tip position on the
phantom, solves inverse kinematics for that position, and asks the supervisor to
authorize a commanded move. If the tracking is invalid, the command is refused
before the supervisor is even consulted, because a controller that acts on a
stale or missing pose is worse than one that stops.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .linalg import Transform, Vec3, distance, normalize, sub
from .perception import FiducialTarget, Image, PhantomCalibration, TrackedTip, explain, track_tip
from .robot import RobotModel
from .supervisor import Command, CommandDecision, SurgicalSupervisor, SystemState


def tip_pose_for(model: RobotModel, tip: Vec3, reference: tuple[float, ...] | None = None) -> Transform:
    """Pose whose shaft points from the trocar at the requested tip.

    The roll about the shaft is taken from a reference pose (the model's home
    pose by default) rather than invented, so inverse kinematics starts close to
    a reachable wrist configuration instead of fighting a 90-degree roll.
    """
    x_axis = normalize(sub(tip, model.rcm_world))
    home = reference or model.home
    reference_rotation = model.tip(home).rotation
    reference_x = (reference_rotation[0][0], reference_rotation[1][0], reference_rotation[2][0])
    axis = (
        reference_x[1] * x_axis[2] - reference_x[2] * x_axis[1],
        reference_x[2] * x_axis[0] - reference_x[0] * x_axis[2],
        reference_x[0] * x_axis[1] - reference_x[1] * x_axis[0],
    )
    dot = max(-1.0, min(1.0, sum(a * b for a, b in zip(reference_x, x_axis))))
    angle = math.acos(dot)
    if angle < 1e-9 or math.hypot(*axis) < 1e-12:
        rotation = reference_rotation
    else:
        from .linalg import mat_mul, rot_axis

        rotation = mat_mul(rot_axis(axis, angle), reference_rotation)
    return Transform(rotation, tip)


@dataclass(frozen=True)
class TrackedState:
    tracked: TrackedTip
    tip_robot: Vec3 | None
    joints: tuple[float, ...] | None
    state: SystemState | None
    reason: str = ""

    @property
    def usable(self) -> bool:
        return self.state is not None and self.tracked.valid

    @property
    def message(self) -> str:
        """Plain-language version of why the state is unusable, if it is."""
        return explain(self.reason) if not self.usable else ""

    def to_dict(self) -> dict[str, object]:
        return {
            "tracked": self.tracked.to_dict(),
            "tip_robot": list(self.tip_robot) if self.tip_robot else None,
            "joints": list(self.joints) if self.joints else None,
            "usable": self.usable,
            "reason": self.reason,
            "message": self.message,
        }


def solve_tip(model: RobotModel, tip: Vec3, seed: tuple[float, ...]):
    """Inverse kinematics from several seeds, keeping the least contorted solution.

    A single seed can land in a local minimum where the arm reaches the point by
    tilting the shaft and bending the wrist back. Those solutions are rejected by
    the trocar envelope, so the solver tries a direct-line seed and the caller's
    seed as well, and keeps the converged solution with the smallest shaft tilt.
    """
    offset = sub(tip, model.rcm_world)
    distance_m = math.sqrt(sum(value * value for value in offset))
    direct = (
        math.atan2(offset[1], offset[0]),
        -math.asin(max(-1.0, min(1.0, offset[2] / max(1e-6, distance_m)))),
        max(model.arm_chain.joints[2].low, min(model.arm_chain.joints[2].high, distance_m - 0.02)),
        0.0,
        0.0,
        0.0,
        seed[6] if len(seed) > 6 else 0.6,
    )
    best = None
    for candidate_seed in (direct, tuple(seed), model.home):
        outcome = model.ik(tip_pose_for(model, tip, candidate_seed), candidate_seed, max_iterations=200)
        if not outcome.converged:
            continue
        tilt = model.tilt(outcome.joints)
        if best is None or (not outcome.envelope and (best.envelope or tilt < model.tilt(best.joints))):
            best = outcome
    return best


def state_from_image(
    image: Image,
    *,
    target: FiducialTarget,
    calibration: PhantomCalibration,
    model: RobotModel,
    seed: tuple[float, ...],
    timestamp_ns: int,
    heartbeat_seq: int = 1,
    force_n: float = 0.0,
    instrument_id: str = "",
) -> TrackedState:
    tracked = track_tip(image, target)
    if not tracked.valid:
        return TrackedState(tracked, None, None, None, f"tracking_invalid:{tracked.reason}")
    tip_robot = calibration.to_robot(tracked.x_mm, tracked.y_mm)
    outcome = solve_tip(model, tip_robot, seed)
    if outcome is None:
        return TrackedState(tracked, tip_robot, None, None, "inverse_kinematics_failed")
    if outcome.envelope:
        return TrackedState(tracked, tip_robot, outcome.joints, None, f"envelope:{outcome.envelope[0].kind}")
    state = SystemState(
        timestamp_ns=timestamp_ns,
        calibration_id="registered",
        joints=outcome.joints,
        sensor_health=(True,) * 7,
        force_n=force_n,
        instrument_id=instrument_id,
        heartbeat_seq=heartbeat_seq,
    )
    return TrackedState(tracked, tip_robot, outcome.joints, state)


@dataclass
class PoseGuardedController:
    """A controller whose state comes from a camera frame, not from a constant."""

    model: RobotModel
    supervisor: SurgicalSupervisor
    target: FiducialTarget
    calibration: PhantomCalibration
    sequence: int = 0
    history: list[dict[str, object]] = field(default_factory=list)

    def tracked_state(self, image: Image, *, timestamp_ns: int, seed: tuple[float, ...] | None = None, force_n: float = 0.0) -> TrackedState:
        seed = seed or self.model.home
        return state_from_image(
            image,
            target=self.target,
            calibration=self.calibration,
            model=self.model,
            seed=seed,
            timestamp_ns=timestamp_ns,
            force_n=force_n,
        )

    def command(self, image: Image, target_tip_robot: Vec3, *, phase_id: str, step_id: str, instrument_id: str, timestamp_ns: int, duration_s: float = 1.0, force_limit_n: float = 5.0, autonomy: str = "S2") -> tuple[CommandDecision, TrackedState]:
        tracked_state = self.tracked_state(image, timestamp_ns=timestamp_ns)
        if not tracked_state.usable:
            decision = CommandDecision(
                "rejected",
                (f"tracked_pose_unusable:{tracked_state.reason}",),
                sequence=0,
                timestamp_ns=timestamp_ns,
                effective_joints=self.model.home,
                effective_tip=None,
            )
            self.history.append({"decision": decision.to_dict(), "tracked": tracked_state.to_dict()})
            return decision, tracked_state
        assert tracked_state.state is not None
        outcome = self.model.ik(tip_pose_for(self.model, target_tip_robot, tracked_state.state.joints), tracked_state.state.joints)
        if not outcome.converged:
            decision = CommandDecision("rejected", ("target_unreachable",), 0, timestamp_ns, tracked_state.state.joints, None)
            self.history.append({"decision": decision.to_dict(), "tracked": tracked_state.to_dict()})
            return decision, tracked_state
        self.sequence += 1
        command = Command(
            sequence=self.sequence,
            issued_at_ns=timestamp_ns,
            instrument_id=instrument_id,
            target_joints=outcome.joints,
            duration_s=duration_s,
            force_limit_n=force_limit_n,
            phase_id=phase_id,
            step_id=step_id,
            autonomy_level=autonomy,
        )
        self.supervisor.heartbeat(tracked_state.state)
        decision = self.supervisor.authorize(command, tracked_state.state, now_ns=timestamp_ns)
        self.history.append({"decision": decision.to_dict(), "tracked": tracked_state.to_dict(), "command": command.to_dict()})
        return decision, tracked_state


def tip_error_mm(tracked: TrackedTip, expected_mm: tuple[float, float]) -> float:
    return math.dist((tracked.x_mm, tracked.y_mm), expected_mm)


def robot_distance_m(a: Vec3, b: Vec3) -> float:
    return distance(a, b)

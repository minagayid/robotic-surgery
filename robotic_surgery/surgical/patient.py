"""A deterministic simulated patient side: tissue, contact force, blood loss, and drives.

The model is deliberately simple and honest about it: tissue bodies are
spheres with a linear stiffness, contact force is a penalty spring, blood loss
is a linear rate per metre of penetration past a threshold, and the drives
follow the commanded joints without dynamics. It exists to exercise the whole
command path, force and blood-loss supervision, and procedure engine. It is not
a validated biomechanical model: there is no hemodynamics, no coagulation, and
no clinical loss threshold anywhere in it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Iterable, Sequence

from .linalg import Vec3, distance, sub
from .robot import RobotModel
from .supervisor import CommandDecision, SystemState

# The longest travel a single drive step may cover before the patient side splits
# it into sub-steps for the force-rate guard. The overshoot a guard can still miss
# is one sub-step's worth of loading, so this is the resolution of the guarantee:
# at 25 um a 100 kN/m structure can load at most 2.5 N inside one sub-step.
SUBSTEP_TRAVEL_M = 25e-6
MAX_SUBSTEPS = 32


@dataclass(frozen=True)
class TissueBody:
    """A spherical tissue or protected structure with a contact stiffness."""

    name: str
    center: Vec3
    radius_m: float
    stiffness_n_per_m: float
    kind: str = "tissue"
    # A body bleeds only when it declares a rate. The rate is per metre of
    # penetration past ``bleed_threshold_m``, so a tip resting inside the body
    # bleeds and a tip touching its surface does not. Zero means the body is not
    # a bleeding structure, which is the state of every body in every pack.
    bleed_rate_ml_per_s_per_m: float = 0.0
    bleed_threshold_m: float = 0.0

    def __post_init__(self) -> None:
        if self.radius_m <= 0 or self.stiffness_n_per_m < 0:
            raise ValueError("tissue body geometry and stiffness must be non-negative")
        if self.bleed_rate_ml_per_s_per_m < 0 or self.bleed_threshold_m < 0:
            raise ValueError("bleed rate and threshold must be non-negative")

    def penetration(self, point: Vec3) -> float:
        return max(0.0, self.radius_m - distance(point, self.center))

    def force_at(self, point: Vec3) -> float:
        return self.stiffness_n_per_m * self.penetration(point)

    def bleed_rate_ml_per_s(self, point: Vec3) -> float:
        """Millilitres per second lost at this tip position, zero if it is closed."""
        if self.bleed_rate_ml_per_s_per_m <= 0.0:
            return 0.0
        beyond = self.penetration(point) - self.bleed_threshold_m
        if beyond <= 0.0:
            return 0.0
        return self.bleed_rate_ml_per_s_per_m * beyond

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "center": list(self.center),
            "radius_m": self.radius_m,
            "stiffness_n_per_m": self.stiffness_n_per_m,
            "kind": self.kind,
            "bleed_rate_ml_per_s_per_m": self.bleed_rate_ml_per_s_per_m,
            "bleed_threshold_m": self.bleed_threshold_m,
        }


@dataclass
class ExecutionRecord:
    sequence: int
    joints: tuple[float, ...]
    tip: Vec3
    force_n: float
    energy_j: float
    rpm: float
    status: str
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "sequence": self.sequence,
            "joints": list(self.joints),
            "tip": list(self.tip),
            "force_n": self.force_n,
            "energy_j": self.energy_j,
            "rpm": self.rpm,
            "status": self.status,
            "reasons": list(self.reasons),
        }


@dataclass
class SimulatedPatientSide:
    """Joint state, contact force, energy accounting, and a deterministic clock."""

    model: RobotModel
    bodies: tuple[TissueBody, ...]
    joints: tuple[float, ...]
    calibration_id: str = "registered"
    instrument_id: str = ""
    time_ns: int = 0
    heartbeat_seq: int = 1
    emergency_stop: bool = False
    sensor_health: tuple[bool, ...] = field(default_factory=lambda: (True,) * 7)
    energy_j: float = 0.0
    max_observed_force_n: float = 0.0
    blood_loss_ml: float = 0.0
    # Vessels this case has opened, by name, with the rate each one bleeds at. A
    # vessel that has been punctured keeps bleeding after the tip leaves it: there
    # is no coagulation in this model and nothing closes a vessel again.
    open_vessels: dict[str, float] = field(default_factory=dict)
    # Vessels a control action has closed. A closed vessel stays closed: without
    # this the tip sitting in it would open it again on the next step and the
    # control would look like it never happened.
    closed_vessels: set[str] = field(default_factory=set)
    bleeding_controlled: bool = False
    loss_at_control_ml: float = 0.0
    history: list[ExecutionRecord] = field(default_factory=list)

    def __post_init__(self) -> None:
        if len(self.joints) != 7:
            raise ValueError("patient side needs seven joints")

    # ------------------------------------------------------------------ read
    def tip(self) -> Vec3:
        return self.model.tip_position(self.joints)

    def contact_force(self) -> float:
        tip = self.tip()
        return sum(body.force_at(tip) for body in self.bodies)

    def bleed_rate_ml_per_s(self) -> float:
        """Loss rate from vessels this case has already opened."""
        return sum(self.open_vessels.values())

    def control_bleeding(self, instrument_id: str) -> dict[str, object]:
        """Close every vessel this case has opened, and record what it cost.

        A surgeon does not walk away from an open vessel, and neither should the
        case: the loss stops here and the amount lost up to this moment is recorded.
        What this is not: cautery. There is no thermal model, no coagulation time and
        no chance of the control failing. It is a named instrument closing a named
        vessel, and the report says which.
        """
        closed = sorted(self.open_vessels)
        loss = self.blood_loss_ml
        self.closed_vessels.update(closed)
        self.open_vessels.clear()
        self.bleeding_controlled = bool(closed)
        self.loss_at_control_ml = loss
        return {
            "instrument": instrument_id,
            "closed": closed,
            "loss_at_control_ml": round(loss, 3),
        }

    def _update_open_vessels(self) -> None:
        """Open any vessel the tip has just pushed past its threshold."""
        tip = self.tip()
        for body in self.bodies:
            if body.name in self.closed_vessels:
                continue
            rate = body.bleed_rate_ml_per_s(tip)
            if rate > self.open_vessels.get(body.name, 0.0):
                self.open_vessels[body.name] = rate

    def state(self) -> SystemState:
        force = self.contact_force()
        self.max_observed_force_n = max(self.max_observed_force_n, force)
        return SystemState(
            timestamp_ns=self.time_ns,
            calibration_id=self.calibration_id,
            joints=self.joints,
            sensor_health=self.sensor_health,
            force_n=force,
            instrument_id=self.instrument_id,
            heartbeat_seq=self.heartbeat_seq,
            emergency_stop=self.emergency_stop,
            blood_loss_ml=self.blood_loss_ml,
            bleed_rate_ml_per_s=self.bleed_rate_ml_per_s(),
        )

    # --------------------------------------------------------------- command
    def execute(
        self,
        decision: CommandDecision,
        *,
        duration_s: float,
        energy_w: float = 0.0,
        rpm: float = 0.0,
        guard: Callable[[float, float, float], str | None] | None = None,
    ) -> ExecutionRecord:
        if not decision.allowed:
            record = ExecutionRecord(decision.sequence, self.joints, self.tip(), self.contact_force(), 0.0, 0.0, decision.status, decision.reasons)
            self.history.append(record)
            return record
        start = self.joints
        target = tuple(decision.effective_joints)
        travel = distance(self.model.tip_position(start), self.model.tip_position(target))
        # A command is one discrete jump of the drives, but tissue does not load in
        # discrete jumps. Splitting a long step into sub-steps lets a guard see the
        # force rise *inside* the step and stop the drives there, instead of only
        # being able to refuse the next command once the step has already landed.
        substeps = 1 if travel <= SUBSTEP_TRAVEL_M else min(MAX_SUBSTEPS, int(math.ceil(travel / SUBSTEP_TRAVEL_M)))
        stopped_reason: str | None = None
        if substeps > 1 and guard is not None:
            force_before = self.contact_force()
            start_tip = self.model.tip_position(start)
            target_tip = self.model.tip_position(target)
            for index in range(1, substeps + 1):
                fraction = index / substeps
                self.joints = tuple(a + (b - a) * fraction for a, b in zip(start, target))
                now_tip = self.model.tip_position(self.joints)
                force_now = self.contact_force()
                remaining = distance(now_tip, target_tip)
                reason = guard(force_before, force_now, distance(start_tip, now_tip) / index, remaining)
                if reason is not None:
                    stopped_reason = reason
                    break
                force_before = force_now
        if stopped_reason is None:
            self.joints = target
        self.time_ns += max(1, int(duration_s * 1_000_000_000))
        self.heartbeat_seq += 1
        # Volume lost while the tip sits in this position for this long. The rate is
        # read after the move, at the tip the drives actually reached.
        self._update_open_vessels()
        self.blood_loss_ml += self.bleed_rate_ml_per_s() * duration_s
        delivered = energy_w * duration_s
        self.energy_j += delivered
        record = ExecutionRecord(
            decision.sequence,
            self.joints,
            self.tip(),
            self.contact_force(),
            delivered,
            rpm,
            "stopped" if stopped_reason is not None else decision.status,
            (stopped_reason,) if stopped_reason is not None else decision.reasons,
        )
        self.history.append(record)
        return record

    def set_sensor_health(self, index: int, healthy: bool) -> None:
        if not 0 <= index < len(self.sensor_health):
            raise IndexError("sensor index out of range")
        values = list(self.sensor_health)
        values[index] = bool(healthy)
        self.sensor_health = tuple(values)

    def trigger_estop(self) -> None:
        self.emergency_stop = True

    def clear_estop(self) -> None:
        self.emergency_stop = False

    def nearest_structure(self) -> tuple[str, float] | None:
        tip = self.tip()
        candidates = [(body.name, distance(tip, body.center) - body.radius_m) for body in self.bodies]
        if not candidates:
            return None
        return min(candidates, key=lambda item: item[1])

    def snapshot(self) -> dict[str, object]:
        return {
            "time_ns": self.time_ns,
            "joints": list(self.joints),
            "tip": list(self.tip()),
            "force_n": self.contact_force(),
            "max_observed_force_n": self.max_observed_force_n,
            "energy_j": self.energy_j,
            "blood_loss_ml": self.blood_loss_ml,
            "open_vessels": dict(self.open_vessels),
            "bleeding_controlled": self.bleeding_controlled,
            "closed_vessels": sorted(self.closed_vessels),
            "loss_at_control_ml": self.loss_at_control_ml,
            "calibration_id": self.calibration_id,
            "instrument_id": self.instrument_id,
            "bodies": [body.to_dict() for body in self.bodies],
        }


def bodies_from_specs(specs: Iterable[dict]) -> tuple[TissueBody, ...]:
    out: list[TissueBody] = []
    for spec in specs:
        center = tuple(float(value) for value in spec["center"])
        if len(center) != 3:
            raise ValueError("tissue body center must be three numbers")
        out.append(
            TissueBody(
                name=str(spec["name"]),
                center=center,  # type: ignore[arg-type]
                radius_m=float(spec.get("radius_m", 0.01)),
                stiffness_n_per_m=float(spec.get("stiffness_n_per_m", 400.0)),
                kind=str(spec.get("kind", "tissue")),
            )
        )
    return tuple(out)


def distance_to_bodies(point: Vec3, bodies: Sequence[TissueBody]) -> float:
    if not bodies:
        return math.inf
    return min(distance(point, body.center) - body.radius_m for body in bodies)


def displacement(a: Vec3, b: Vec3) -> Vec3:
    return sub(a, b)

"""A deterministic simulated patient side: tissue, contact force, and drives.

The model is deliberately simple and honest about it: tissue bodies are
spheres with a linear stiffness, contact force is a penalty spring, and the
drives follow the commanded joints without dynamics. It exists to exercise the
whole command path, force supervision, and procedure engine. It is not a
validated biomechanical model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from .linalg import Vec3, distance, sub
from .robot import RobotModel
from .supervisor import CommandDecision, SystemState


@dataclass(frozen=True)
class TissueBody:
    """A spherical tissue or protected structure with a contact stiffness."""

    name: str
    center: Vec3
    radius_m: float
    stiffness_n_per_m: float
    kind: str = "tissue"

    def __post_init__(self) -> None:
        if self.radius_m <= 0 or self.stiffness_n_per_m < 0:
            raise ValueError("tissue body geometry and stiffness must be non-negative")

    def penetration(self, point: Vec3) -> float:
        return max(0.0, self.radius_m - distance(point, self.center))

    def force_at(self, point: Vec3) -> float:
        return self.stiffness_n_per_m * self.penetration(point)

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "center": list(self.center),
            "radius_m": self.radius_m,
            "stiffness_n_per_m": self.stiffness_n_per_m,
            "kind": self.kind,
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
        )

    # --------------------------------------------------------------- command
    def execute(self, decision: CommandDecision, *, duration_s: float, energy_w: float = 0.0, rpm: float = 0.0) -> ExecutionRecord:
        if not decision.allowed:
            record = ExecutionRecord(decision.sequence, self.joints, self.tip(), self.contact_force(), 0.0, 0.0, decision.status, decision.reasons)
            self.history.append(record)
            return record
        self.joints = tuple(decision.effective_joints)
        self.time_ns += max(1, int(duration_s * 1_000_000_000))
        self.heartbeat_seq += 1
        delivered = energy_w * duration_s
        self.energy_j += delivered
        record = ExecutionRecord(
            decision.sequence,
            self.joints,
            self.tip(),
            self.contact_force(),
            delivered,
            rpm,
            decision.status,
            decision.reasons,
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

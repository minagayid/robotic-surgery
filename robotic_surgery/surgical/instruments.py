"""Instrument catalogue, seating, energy control, and accounting.

The instrument layer is what stops the software from asking a grasper to drill
or a single-use drill to work a second case. Every motion command names an
instrument; the supervisor refuses anything the seated instrument cannot do.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Iterable, Mapping


KINDS = (
    "grasper",
    "needle_driver",
    "scissors",
    "bipolar",
    "monopolar_hook",
    "suction_irrigation",
    "camera",
    "drill",
    "elevator",
    "retractor",
    "clip_applier",
    "suture_cutter",
    "specimen_bag",
    "probe",
)


@dataclass(frozen=True)
class InstrumentSpec:
    """Static capability of one instrument model."""

    instrument_id: str
    name: str
    kind: str
    shaft_diameter_mm: float
    shaft_length_mm: float
    wrist_dof: int
    max_tip_force_n: float
    max_torque_ncm: float = 0.0
    max_energy_w: float = 0.0
    max_rpm: float = 0.0
    single_use: bool = True
    max_uses: int = 1
    specialties: tuple[str, ...] = ("general",)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unsupported instrument kind: {self.kind}")
        if self.shaft_diameter_mm <= 0 or self.shaft_length_mm <= 0:
            raise ValueError("instrument geometry must be positive")
        if self.max_tip_force_n <= 0:
            raise ValueError("instruments need a positive tip force limit")
        if self.max_uses < 1:
            raise ValueError("max_uses must be at least one")
        if self.single_use and self.max_uses != 1:
            raise ValueError("single-use instruments have exactly one use")
        if not self.specialties:
            raise ValueError("instrument must list at least one specialty")

    def supports(self, specialty: str) -> bool:
        return specialty in self.specialties

    def to_dict(self) -> dict[str, object]:
        return {
            "instrument_id": self.instrument_id,
            "name": self.name,
            "kind": self.kind,
            "shaft_diameter_mm": self.shaft_diameter_mm,
            "shaft_length_mm": self.shaft_length_mm,
            "wrist_dof": self.wrist_dof,
            "max_tip_force_n": self.max_tip_force_n,
            "max_torque_ncm": self.max_torque_ncm,
            "max_energy_w": self.max_energy_w,
            "max_rpm": self.max_rpm,
            "single_use": self.single_use,
            "max_uses": self.max_uses,
            "specialties": list(self.specialties),
        }


CATALOGUE: dict[str, InstrumentSpec] = {
    spec.instrument_id: spec
    for spec in (
        InstrumentSpec("grasper_maryland_5", "Maryland dissecting grasper 5 mm", "grasper", 5.0, 330.0, 2, 12.0, max_uses=20, single_use=False, specialties=("general", "veterinary")),
        InstrumentSpec("grasper_bipolar_5", "Bipolar forceps 5 mm", "bipolar", 5.0, 330.0, 2, 15.0, max_energy_w=40.0, max_uses=20, single_use=False, specialties=("general", "veterinary")),
        InstrumentSpec("needle_driver_5", "Large needle driver 5 mm", "needle_driver", 5.0, 330.0, 2, 18.0, max_uses=20, single_use=False, specialties=("general", "veterinary")),
        InstrumentSpec("scissors_mono_5", "Monopolar curved scissors 5 mm", "scissors", 5.0, 330.0, 2, 8.0, max_energy_w=60.0, max_uses=20, single_use=False, specialties=("general", "veterinary")),
        InstrumentSpec("hook_mono_5", "Monopolar L-hook 5 mm", "monopolar_hook", 5.0, 330.0, 1, 6.0, max_energy_w=60.0, max_uses=20, single_use=False, specialties=("general",)),
        InstrumentSpec("clip_applier_10", "Medium clip applier 10 mm", "clip_applier", 10.0, 330.0, 1, 15.0, max_uses=1, specialties=("general",)),
        InstrumentSpec("suction_irrigation_5", "Suction-irrigation 5 mm", "suction_irrigation", 5.0, 330.0, 0, 5.0, max_uses=10, single_use=False, specialties=("general", "veterinary", "dental")),
        InstrumentSpec("camera_30_10", "30-degree stereo endoscope 10 mm", "camera", 10.0, 330.0, 0, 6.0, max_uses=50, single_use=False, specialties=("general", "veterinary")),
        InstrumentSpec("specimen_bag_12", "Specimen retrieval bag 12 mm", "specimen_bag", 12.0, 330.0, 0, 5.0, max_uses=1, specialties=("general", "veterinary")),
        InstrumentSpec("suture_cutter_5", "Suture cutter 5 mm", "suture_cutter", 5.0, 330.0, 1, 10.0, max_uses=20, single_use=False, specialties=("general", "veterinary")),
        InstrumentSpec("drill_pilot_2", "Guided pilot drill 2.0 mm", "drill", 2.0, 90.0, 0, 12.0, max_torque_ncm=25.0, max_rpm=1200.0, specialties=("dental",)),
        InstrumentSpec("drill_twist_28", "Twist drill 2.8 mm", "drill", 2.8, 90.0, 0, 14.0, max_torque_ncm=30.0, max_rpm=900.0, specialties=("dental",)),
        InstrumentSpec("drill_twist_32", "Twist drill 3.2 mm", "drill", 3.2, 90.0, 0, 16.0, max_torque_ncm=35.0, max_rpm=800.0, specialties=("dental",)),
        InstrumentSpec("drill_twist_35", "Twist drill 3.5 mm", "drill", 3.5, 90.0, 0, 18.0, max_torque_ncm=40.0, max_rpm=700.0, specialties=("dental",)),
        InstrumentSpec("implant_carrier", "Implant carrier with torque limiter", "probe", 4.0, 90.0, 0, 15.0, max_torque_ncm=35.0, max_uses=1, specialties=("dental",)),
        InstrumentSpec("elevator_dental", "Periosteal elevator", "elevator", 2.5, 90.0, 0, 20.0, max_uses=20, single_use=False, specialties=("dental",)),
        InstrumentSpec("forceps_dental", "Dental extraction forceps", "grasper", 4.0, 90.0, 1, 25.0, max_uses=20, single_use=False, specialties=("dental",)),
        InstrumentSpec("graft_carrier", "Bone-graft carrier and condenser", "probe", 3.0, 90.0, 0, 10.0, max_uses=1, specialties=("dental",)),
        InstrumentSpec("retractor_vet", "Balfour retractor", "retractor", 12.0, 250.0, 0, 30.0, max_uses=30, single_use=False, specialties=("veterinary",)),
        InstrumentSpec("scaler_vet", "Ultrasonic dental scaler", "probe", 3.0, 200.0, 0, 6.0, max_uses=20, single_use=False, specialties=("veterinary",)),
        InstrumentSpec("elevator_vet", "Dental extraction elevator", "elevator", 2.5, 200.0, 0, 25.0, max_uses=20, single_use=False, specialties=("veterinary",)),
        InstrumentSpec("forceps_vet", "Extraction forceps", "grasper", 4.0, 200.0, 1, 28.0, max_uses=20, single_use=False, specialties=("veterinary",)),
    )
}


def get_spec(instrument_id: str) -> InstrumentSpec:
    try:
        return CATALOGUE[instrument_id]
    except KeyError as exc:
        raise ValueError(f"unknown instrument: {instrument_id}") from exc


@dataclass
class InstrumentInstance:
    """A physical instrument on the field, with its life and state."""

    spec: InstrumentSpec
    serial: str
    uses: int = 0
    seated: bool = False
    sterile: bool = True
    energy_armed_w: float = 0.0
    rpm: float = 0.0
    loaded_at_ns: int = 0

    def __post_init__(self) -> None:
        if not self.serial.strip():
            raise ValueError("instrument serial must not be empty")

    @property
    def remaining_uses(self) -> int:
        return max(0, self.spec.max_uses - self.uses)

    @property
    def serviceable(self) -> bool:
        return self.sterile and self.remaining_uses > 0

    def seat(self) -> None:
        if not self.sterile:
            raise ValueError("cannot seat a non-sterile instrument")
        if self.remaining_uses <= 0:
            raise ValueError("instrument has no remaining uses")
        self.seated = True
        self.loaded_at_ns = time.time_ns()

    def unseat(self) -> None:
        self.seated = False
        self.energy_armed_w = 0.0
        self.rpm = 0.0

    def consume_use(self) -> None:
        if not self.seated:
            raise ValueError("instrument must be seated before use is counted")
        self.uses += 1

    def arm_energy(self, watts: float) -> None:
        if watts < 0:
            raise ValueError("energy must not be negative")
        if watts > self.spec.max_energy_w:
            raise ValueError("requested energy exceeds the instrument limit")
        self.energy_armed_w = watts

    def set_rpm(self, rpm: float) -> None:
        if rpm < 0:
            raise ValueError("rpm must not be negative")
        if rpm > self.spec.max_rpm:
            raise ValueError("requested rpm exceeds the instrument limit")
        self.rpm = rpm

    def to_dict(self) -> dict[str, object]:
        return {
            "instrument_id": self.spec.instrument_id,
            "serial": self.serial,
            "kind": self.spec.kind,
            "uses": self.uses,
            "remaining_uses": self.remaining_uses,
            "seated": self.seated,
            "sterile": self.sterile,
            "energy_armed_w": self.energy_armed_w,
            "rpm": self.rpm,
        }


class InstrumentManager:
    """Tracks what is on the field, what is on the tray, and what was used."""

    def __init__(self, specialty: str) -> None:
        self.specialty = specialty
        self.field: dict[str, InstrumentInstance] = {}
        self.tray: list[InstrumentInstance] = []
        self.used: list[InstrumentInstance] = []
        self._used_serials: set[str] = set()

    def load(self, instrument_id: str, serial: str) -> InstrumentInstance:
        spec = get_spec(instrument_id)
        if not spec.supports(self.specialty):
            raise ValueError(f"{instrument_id} is not cleared for {self.specialty} surgery")
        if instrument_id in self.field:
            raise ValueError(f"{instrument_id} is already on the field")
        if serial in self._used_serials:
            raise ValueError(f"serial {serial} has already been used and cannot be loaded again")
        instance = InstrumentInstance(spec, serial)
        instance.seat()
        self.field[instrument_id] = instance
        return instance

    def unload(self, instrument_id: str) -> InstrumentInstance:
        try:
            instance = self.field.pop(instrument_id)
        except KeyError as exc:
            raise ValueError(f"{instrument_id} is not on the field") from exc
        instance.consume_use()
        instance.unseat()
        self.used.append(instance)
        self._used_serials.add(instance.serial)
        return instance

    def get(self, instrument_id: str) -> InstrumentInstance:
        try:
            return self.field[instrument_id]
        except KeyError as exc:
            raise ValueError(f"{instrument_id} is not on the field") from exc

    def active_kind(self, instrument_id: str) -> str:
        return self.get(instrument_id).spec.kind

    def reconcile(self, expected: Iterable[str]) -> tuple[bool, list[str]]:
        """Compare the field and used set with the expected accounting list."""
        expected_list = list(expected)
        present = sorted(self.field) + sorted(instance.spec.instrument_id for instance in self.used)
        missing = [item for item in expected_list if item not in present]
        extra = [item for item in present if item not in expected_list]
        duplicates = sorted({item for item in present if present.count(item) > 1})
        problems = [*(f"missing:{item}" for item in missing), *(f"unexpected:{item}" for item in extra), *(f"duplicate:{item}" for item in duplicates)]
        return (not problems, problems)

    def snapshot(self) -> Mapping[str, object]:
        return {
            "specialty": self.specialty,
            "field": {key: value.to_dict() for key, value in self.field.items()},
            "used": [value.to_dict() for value in self.used],
        }

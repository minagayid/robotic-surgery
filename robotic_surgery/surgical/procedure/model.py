"""Declarative procedure packs.

A pack describes a complete operation as phases and steps: pre-operative checks,
access, the therapeutic work, closure, instrument and sponge accounting, and the
post-operative handoff. Each step names its autonomy level and the instrument it
needs, so the supervisor can refuse anything that the pack did not authorize.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..instruments import get_spec
from ..supervisor import AUTONOMY_LEVELS, GOVERNED_CEILING

STEP_KINDS = ("check", "checkpoint", "move", "dwell", "energy", "drill", "verify", "count", "retract", "complete")
SPECIALTIES = ("general", "dental", "veterinary")


class PackError(ValueError):
    """A procedure pack that cannot be executed safely or at all."""


@dataclass(frozen=True)
class StepSpec:
    step_id: str
    title: str
    kind: str
    autonomy_level: str = "S2"
    instrument_id: str | None = None
    target: tuple[float, float, float] | None = None
    force_limit_n: float = 5.0
    energy_w: float = 0.0
    rpm: float = 0.0
    duration_s: float = 0.0
    check: str | None = None
    expected: Mapping[str, Any] | None = None
    timeout_s: float = 0.0
    notes: str = ""

    def __post_init__(self) -> None:
        if self.kind not in STEP_KINDS:
            raise PackError(f"step {self.step_id}: unsupported kind {self.kind}")
        if self.autonomy_level not in AUTONOMY_LEVELS:
            raise PackError(f"step {self.step_id}: unknown autonomy level")
        if self.force_limit_n < 0 or self.energy_w < 0 or self.rpm < 0:
            raise PackError(f"step {self.step_id}: negative envelope")
        if self.kind in {"move", "energy", "drill"} and self.instrument_id is None:
            raise PackError(f"step {self.step_id}: {self.kind} needs an instrument")
        if self.kind == "move" and self.target is None:
            raise PackError(f"step {self.step_id}: move needs a target")

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "title": self.title,
            "kind": self.kind,
            "autonomy_level": self.autonomy_level,
            "instrument_id": self.instrument_id,
            "target": list(self.target) if self.target else None,
            "force_limit_n": self.force_limit_n,
            "energy_w": self.energy_w,
            "rpm": self.rpm,
            "duration_s": self.duration_s,
            "check": self.check,
            "expected": dict(self.expected or {}),
            "timeout_s": self.timeout_s,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class PhaseSpec:
    phase_id: str
    title: str
    allowed_instruments: tuple[str, ...]
    required_interlocks: tuple[str, ...]
    steps: tuple[StepSpec, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase_id": self.phase_id,
            "title": self.title,
            "allowed_instruments": list(self.allowed_instruments),
            "required_interlocks": list(self.required_interlocks),
            "steps": [step.to_dict() for step in self.steps],
        }


@dataclass(frozen=True)
class ProcedurePack:
    procedure_id: str
    name: str
    specialty: str
    species: str
    anatomy: str
    intended_use: str
    autonomy_ceiling: str
    max_tip_force_n: float
    max_energy_w: float
    max_rpm: float
    max_speed_mps: float
    instruments: tuple[str, ...]
    fixtures: tuple[Mapping[str, Any], ...]
    tissue: tuple[Mapping[str, Any], ...]
    phases: tuple[PhaseSpec, ...]
    schema_version: int = 1
    max_blood_loss_ml: float = 0.0
    # The instrument this pack would use to stop a bleeding vessel, by name. Empty
    # means the set has nothing that can: a case that opens a vessel on such a pack
    # reports that it could not control the bleeding rather than pretending.
    hemostasis_instrument: str = ""

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise PackError("unsupported pack schema")
        if self.specialty not in SPECIALTIES:
            raise PackError(f"unsupported specialty: {self.specialty}")
        if self.autonomy_ceiling not in AUTONOMY_LEVELS:
            raise PackError("unknown autonomy ceiling")
        if AUTONOMY_LEVELS.index(self.autonomy_ceiling) > AUTONOMY_LEVELS.index(GOVERNED_CEILING):
            raise PackError("pack requests autonomy above the governed ceiling")
        if self.hemostasis_instrument and self.hemostasis_instrument not in self.instruments:
            raise PackError(
                f"hemostasis instrument {self.hemostasis_instrument} is not on this pack's field")
        for instrument_id in self.instruments:
            spec = get_spec(instrument_id)
            if not spec.supports(self.specialty):
                raise PackError(f"instrument {instrument_id} is not cleared for {self.specialty}")
        seen: set[str] = set()
        for phase in self.phases:
            if phase.phase_id in seen:
                raise PackError(f"duplicate phase {phase.phase_id}")
            seen.add(phase.phase_id)
            for step in phase.steps:
                if AUTONOMY_LEVELS.index(step.autonomy_level) > AUTONOMY_LEVELS.index(self.autonomy_ceiling):
                    raise PackError(f"step {step.step_id} exceeds the pack autonomy ceiling")
                if step.force_limit_n > self.max_tip_force_n:
                    raise PackError(f"step {step.step_id} force exceeds the procedure limit")
                if step.energy_w > self.max_energy_w:
                    raise PackError(f"step {step.step_id} energy exceeds the procedure limit")
                if step.rpm > self.max_rpm:
                    raise PackError(f"step {step.step_id} rpm exceeds the procedure limit")
                if step.instrument_id and step.instrument_id not in self.instruments:
                    raise PackError(f"step {step.step_id} uses {step.instrument_id}, which the pack does not carry")
                if step.instrument_id and step.instrument_id not in phase.allowed_instruments:
                    raise PackError(f"step {step.step_id} uses {step.instrument_id}, which the phase {phase.phase_id} does not allow")
                if step.instrument_id:
                    spec = get_spec(step.instrument_id)
                    if step.force_limit_n > spec.max_tip_force_n:
                        raise PackError(f"step {step.step_id} force exceeds {step.instrument_id}'s limit")
                    if step.energy_w > spec.max_energy_w:
                        raise PackError(f"step {step.step_id} energy exceeds {step.instrument_id}'s limit")
                    if step.rpm > spec.max_rpm:
                        raise PackError(f"step {step.step_id} rpm exceeds {step.instrument_id}'s limit")

    @property
    def step_count(self) -> int:
        return sum(len(phase.steps) for phase in self.phases)

    def phase(self, phase_id: str) -> PhaseSpec:
        for phase in self.phases:
            if phase.phase_id == phase_id:
                return phase
        raise PackError(f"unknown phase: {phase_id}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "procedure_id": self.procedure_id,
            "name": self.name,
            "specialty": self.specialty,
            "species": self.species,
            "anatomy": self.anatomy,
            "intended_use": self.intended_use,
            "autonomy_ceiling": self.autonomy_ceiling,
            "limits": {
                "max_tip_force_n": self.max_tip_force_n,
                "max_energy_w": self.max_energy_w,
                "max_rpm": self.max_rpm,
                "max_speed_mps": self.max_speed_mps,
                "max_blood_loss_ml": self.max_blood_loss_ml,
                "hemostasis_instrument": self.hemostasis_instrument,
            },
            "instruments": list(self.instruments),
            "fixtures": [dict(fixture) for fixture in self.fixtures],
            "tissue": [dict(body) for body in self.tissue],
            "phases": [phase.to_dict() for phase in self.phases],
            "step_count": self.step_count,
        }


def _step(raw: Mapping[str, Any]) -> StepSpec:
    target = raw.get("target")
    return StepSpec(
        step_id=str(raw["id"]),
        title=str(raw["title"]),
        kind=str(raw["kind"]),
        autonomy_level=str(raw.get("autonomy", "S2")),
        instrument_id=raw.get("instrument"),
        target=tuple(float(value) for value in target) if target else None,
        force_limit_n=float(raw.get("force_limit_n", 5.0)),
        energy_w=float(raw.get("energy_w", 0.0)),
        rpm=float(raw.get("rpm", 0.0)),
        duration_s=float(raw.get("duration_s", 0.0)),
        check=raw.get("check"),
        expected=raw.get("expected"),
        timeout_s=float(raw.get("timeout_s", 0.0)),
        notes=str(raw.get("notes", "")),
    )


def load_pack(data: Mapping[str, Any]) -> ProcedurePack:
    limits = data.get("limits", {})
    phases = tuple(
        PhaseSpec(
            phase_id=str(phase["id"]),
            title=str(phase["title"]),
            allowed_instruments=tuple(phase.get("allowed_instruments", data["instruments"])),
            required_interlocks=tuple(phase.get("required_interlocks", ())),
            steps=tuple(_step(step) for step in phase["steps"]),
        )
        for phase in data["phases"]
    )
    return ProcedurePack(
        procedure_id=str(data["procedure_id"]),
        name=str(data["name"]),
        specialty=str(data["specialty"]),
        species=str(data.get("species", "human")),
        anatomy=str(data.get("anatomy", "")),
        intended_use=str(data.get("intended_use", "")),
        autonomy_ceiling=str(data.get("autonomy_ceiling", "S2")),
        max_tip_force_n=float(limits.get("max_tip_force_n", 10.0)),
        max_energy_w=float(limits.get("max_energy_w", 0.0)),
        max_rpm=float(limits.get("max_rpm", 0.0)),
        max_speed_mps=float(limits.get("max_speed_mps", 0.05)),
        instruments=tuple(data["instruments"]),
        fixtures=tuple(data.get("fixtures", ())),
        tissue=tuple(data.get("tissue", ())),
        phases=phases,
        schema_version=int(data.get("schema_version", 1)),
        max_blood_loss_ml=float(limits.get("max_blood_loss_ml", 0.0)),
        hemostasis_instrument=str(data.get("hemostasis_instrument", "")),
    )


def load_pack_file(path: str | Path) -> ProcedurePack:
    return load_pack(json.loads(Path(path).read_text(encoding="utf-8")))


def phase_ids(pack: ProcedurePack) -> Iterable[str]:
    return (phase.phase_id for phase in pack.phases)

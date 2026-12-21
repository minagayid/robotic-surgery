"""Verification suite: fault injection, soak, journal replay, and a report.

The suite is the evidence the project can produce today. It shows that every
fault it injects ends in a fail-closed stop, that a long simulated run keeps its
invariants, and that the recorded journal replays with an intact hash chain. It
is not clinical validation and does not substitute for hardware testing.
"""

from __future__ import annotations

import dataclasses
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .events_bridge import FileJournal, MemoryJournal
from .linalg import distance
from .patient import TissueBody
from .procedure.engine import ProcedureEngine, StepAborted
from .procedure.model import PhaseSpec, StepSpec
from .session import SurgicalSession
from .supervisor import Command, SystemState
from .teleop import MasterSlaveMapper
from .trajectory import plan_joint_move


@dataclass
class FaultResult:
    name: str
    injected_at: str
    expected: str
    observed: tuple[str, ...]
    passed: bool
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "injected_at": self.injected_at,
            "expected": self.expected,
            "observed": list(self.observed),
            "passed": self.passed,
            "detail": self.detail,
        }


def _abort_reason(result) -> tuple[str, ...]:
    return tuple(result.abort_reason)


def _case(
    name: str,
    step_id: str,
    expected: str,
    inject: Callable[[SurgicalSession], None],
    procedure: str = "general_lap_chole",
) -> FaultResult:
    session = SurgicalSession.start(procedure, memory_journal=True)

    def hook(engine: ProcedureEngine, phase: PhaseSpec, step: StepSpec) -> None:
        if step.step_id == step_id:
            inject(session)

    session.engine.pre_step_hook = hook
    report = session.run()
    observed = _abort_reason(report)
    passed = report.status == "aborted" and any(expected in reason for reason in observed)
    return FaultResult(name, step_id, expected, observed, passed, detail=f"status={report.status}")


def _freeze_state(session: SurgicalSession) -> None:
    original = session.patient.state

    def stale() -> SystemState:
        state = original()
        return dataclasses.replace(state, timestamp_ns=state.timestamp_ns - 1_000_000_000)

    session.patient.state = stale  # type: ignore[assignment]


def _force_spike(session: SurgicalSession) -> None:
    tip = session.patient.tip()
    session.patient.bodies = session.patient.bodies + (TissueBody("mass", tip, 0.02, 5000.0, "mass"),)


def _drop_instrument(session: SurgicalSession) -> None:
    session.instruments.field.pop("suction_irrigation_5", None)


def run_fault_suite() -> list[FaultResult]:
    """Inject each fault into a live case and check the system stops closed."""
    results: list[FaultResult] = [
        _case("emergency_stop", "grasp_fundus", "emergency_stop_latched", lambda s: s.patient.trigger_estop()),
        _case("sensor_dropout", "grasp_fundus", "sensor_unhealthy", lambda s: s.patient.set_sensor_health(2, False)),
        _case("stale_heartbeat", "grasp_fundus", "stale_heartbeat", _freeze_state),
        _case("instrument_unseated", "grasp_fundus", "instrument_not_seated", lambda s: setattr(s.instruments.get("grasper_maryland_5"), "seated", False)),
        _case("instrument_exhausted", "grasp_fundus", "instrument_exhausted", lambda s: setattr(s.instruments.get("grasper_maryland_5"), "uses", 20)),
        _case("force_overshoot", "grasp_fundus", "measured_force_above_limit", _force_spike),
        _case("calibration_lost", "grasp_fundus", "calibration_not_registered", lambda s: setattr(s.patient, "calibration_id", "unregistered")),
        _case("interlock_failure", "grasp_fundus", "interlock_failed", lambda s: s.supervisor.interlocks.set("sterile_field", False)),
        _case("count_mismatch", "final_count", "missing:suction_irrigation_5", _drop_instrument),
    ]
    results.extend(_unit_faults())
    return results


def _unit_faults() -> list[FaultResult]:
    """Command-level faults that do not need a whole case."""
    out: list[FaultResult] = []
    session = SurgicalSession.start("general_lap_chole", memory_journal=True)
    session.engine._prepare_field()
    supervisor = session.supervisor
    supervisor.interlocks.set("sterile_field", True)
    supervisor.interlocks.set("anesthesia_ack", True)
    supervisor.enter_phase("access", ("camera_30_10", "grasper_maryland_5"), ("sterile_field", "anesthesia_ack"))
    state = session.patient.state()
    supervisor.heartbeat(state)
    base = dict(
        issued_at_ns=state.timestamp_ns,
        instrument_id="camera_30_10",
        target_joints=state.joints,
        duration_s=1.0,
        force_limit_n=4.0,
        phase_id="access",
        step_id="unit",
        autonomy_level="S2",
    )

    def check(name: str, expected: str, command: Command) -> None:
        decision = supervisor.authorize(command, state, now_ns=state.timestamp_ns)
        out.append(FaultResult(name, "unit", expected, decision.reasons, (not decision.allowed and expected in decision.reasons), detail=decision.status))

    check("autonomy_escalation", "autonomy_not_permitted:S4", Command(sequence=1, **{**base, "autonomy_level": "S4"}))
    check("energy_over_instrument", "energy_exceeds_instrument_limit", Command(sequence=2, **base, energy_w=500.0))
    check("phase_mismatch", "phase_mismatch", Command(sequence=3, **{**base, "phase_id": "closure"}))
    check("envelope_breach", "envelope:depth_high", Command(sequence=4, **{**base, "target_joints": tuple(state.joints[:2]) + (0.55,) + tuple(state.joints[3:])}))
    replay_command = Command(sequence=5, **base)
    supervisor.authorize(replay_command, state, now_ns=state.timestamp_ns)
    second = supervisor.authorize(replay_command, state, now_ns=state.timestamp_ns)
    out.append(FaultResult("replayed_sequence", "unit", "replayed_sequence", second.reasons, "replayed_sequence" in second.reasons, detail=second.status))
    return out


@dataclass
class SoakResult:
    minutes: float
    commands: int
    max_force_n: float
    max_rcm_error_m: float
    rejections: int
    violations: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.violations

    def to_dict(self) -> dict[str, Any]:
        return {
            "minutes": self.minutes,
            "commands": self.commands,
            "max_force_n": round(self.max_force_n, 4),
            "max_rcm_error_m": self.max_rcm_error_m,
            "rejections": self.rejections,
            "violations": list(self.violations),
            "passed": self.passed,
        }


def run_soak(minutes: float = 10.0, procedure: str = "general_lap_chole") -> SoakResult:
    """A continuous simulated run that checks the invariants on every command."""
    session = SurgicalSession.start(procedure, memory_journal=True)
    engine = session.engine
    engine._prepare_field()
    supervisor = session.supervisor
    supervisor.enter_phase("soak", tuple(session.pack.instruments), ())
    session.patient.instrument_id = session.pack.instruments[0]
    mapper = MasterSlaveMapper(scale=0.4)
    mapper.engage((0.0, 0.0, 0.0), session.patient.tip())
    budget = int(minutes * 60 / 0.01)
    commands = 0
    rejections = 0
    max_force = 0.0
    max_rcm = 0.0
    violations: list[str] = []
    joints = session.patient.joints
    instrument = session.instruments.get(session.pack.instruments[0])
    force_limit = min(session.pack.max_tip_force_n, instrument.spec.max_tip_force_n)
    for index in range(budget):
        phase = (index // 2000) % 4
        target = list(joints)
        # Rate-limited sweep: a fraction of a degree per tick keeps every command
        # inside the joint and tip speed envelopes.
        target[0] = joints[0] + 0.0004 * math.sin(index / 40.0)
        target[1] = joints[1] + 0.0003 * math.sin(index / 60.0)
        target[5] = joints[5] + 0.0003 * math.sin(index / 80.0)
        commands += 1
        command = Command(
            sequence=commands,
            issued_at_ns=session.patient.time_ns,
            instrument_id=session.pack.instruments[0],
            target_joints=tuple(target),
            duration_s=0.01,
            force_limit_n=force_limit,
            phase_id="soak",
            step_id=f"soak_{phase}",
            autonomy_level="S2",
        )
        state = session.patient.state()
        supervisor.heartbeat(state)
        decision = supervisor.authorize(command, state, now_ns=state.timestamp_ns)
        if not decision.allowed:
            rejections += 1
            if rejections <= 5:
                violations.append(f"rejected:{','.join(decision.reasons)}")
            continue
        record = session.patient.execute(decision, duration_s=0.01)
        max_force = max(max_force, record.force_n)
        max_rcm = max(max_rcm, session.model.rcm_error(session.patient.joints))
        if record.force_n > session.pack.max_tip_force_n:
            violations.append("force_above_procedure_limit")
        if session.model.rcm_error(session.patient.joints) > 1e-6:
            violations.append("rcm_error")
        joints = session.patient.joints
    return SoakResult(minutes, commands, max_force, max_rcm, rejections, violations[:20])


@dataclass
class ReplayResult:
    journal: str
    integrity: bool
    events: int
    phases: list[str]
    procedure_completed: bool
    passed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "journal": self.journal,
            "integrity": self.integrity,
            "events": self.events,
            "phases": list(self.phases),
            "procedure_completed": self.procedure_completed,
            "passed": self.passed,
        }


def replay_journal(path: str | Path) -> ReplayResult:
    journal = FileJournal(path, "replay")
    integrity = journal.verify()
    records = journal.replay() if integrity else []
    phases = [str(record.get("phase_id")) for record in records if record.get("type") == "phase_completed"]
    completed = any(record.get("type") == "procedure_completed" for record in records)
    return ReplayResult(str(path), integrity, len(records), phases, completed, integrity and completed)


@dataclass
class VerificationReport:
    faults: list[FaultResult]
    soak: SoakResult
    replay: ReplayResult
    procedures: list[dict[str, Any]]

    @property
    def passed(self) -> bool:
        return all(item.passed for item in self.faults) and self.soak.passed and self.replay.passed and all(item["status"] == "completed" for item in self.procedures)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "faults": [item.to_dict() for item in self.faults],
            "soak": self.soak.to_dict(),
            "replay": self.replay.to_dict(),
            "procedures": self.procedures,
            "caveats": [
                "Software verification only; no hardware, animal, or human testing.",
                "The simulated patient is not a biomechanical model.",
                "Passing this suite does not establish clinical safety or regulatory clearance.",
            ],
        }


def run_verification(*, soak_minutes: float = 5.0, output: str | Path | None = None) -> VerificationReport:
    faults = run_fault_suite()
    soak = run_soak(soak_minutes)
    procedure_results: list[dict[str, Any]] = []
    journal_path: Path | None = None
    for procedure_id in ("general_lap_chole", "dental_implant", "vet_ovh"):
        path = Path("runtime-data") / f"verify-{procedure_id}.jsonl"
        session = SurgicalSession.start(procedure_id, journal_path=path, case_id=f"verify-{procedure_id}")
        report = session.run()
        procedure_results.append({"procedure_id": procedure_id, **report.to_dict()})
        if procedure_id == "general_lap_chole":
            journal_path = path
    replay = replay_journal(journal_path or Path("runtime-data") / "verify-general_lap_chole.jsonl")
    verification = VerificationReport(faults, soak, replay, procedure_results)
    if output is not None:
        Path(output).write_text(json.dumps(verification.to_dict(), indent=2) + "\n", encoding="utf-8")
    return verification


def summarize(report: VerificationReport) -> str:
    lines = [
        f"verification: {'PASS' if report.passed else 'FAIL'}",
        f"faults: {sum(1 for item in report.faults if item.passed)}/{len(report.faults)} stopped closed",
        f"soak: {report.soak.minutes} min, {report.soak.commands} commands, max force {report.soak.max_force_n:.2f} N",
        f"replay: {'intact' if report.replay.integrity else 'broken'} ({report.replay.events} events)",
    ]
    for item in report.procedures:
        lines.append(f"{item['procedure_id']}: {item['status']} ({len(item['steps_completed'])} steps)")
    return "\n".join(lines)

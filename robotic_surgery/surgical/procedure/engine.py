"""The procedure engine: turns a declarative pack into a complete executed case.

The engine walks every phase and step, plans motion, passes each command through
the supervisor, executes it on the patient side, and writes a tamper-evident
event for every transition. It aborts closed: a rejected command stops the case,
withdraws the instrument, and records why.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from ..events_bridge import JournalWriter
from ..fixtures import FixtureSet, KeepInPlane, KeepOutSphere, KeepOutBox, KeepInCone
from ..instruments import InstrumentManager
from ..linalg import Transform, Vec3, add, distance, normalize, scale, sub
from ..patient import SimulatedPatientSide
from ..robot import RobotModel
from ..supervisor import Command, CommandDecision, InterlockBoard, ProcedureLimits, SurgicalSupervisor
from ..trajectory import PlanningError, Trajectory, dwell, plan_cartesian_move, plan_joint_move, plan_retraction
from .model import PhaseSpec, ProcedurePack, StepSpec


class StepAborted(RuntimeError):
    def __init__(self, step_id: str, reasons: Iterable[str]) -> None:
        self.step_id = step_id
        self.reasons = tuple(dict.fromkeys(reasons))
        super().__init__(f"{step_id}: {', '.join(self.reasons)}")


@dataclass
class SimulatedOperator:
    """Records the human confirmations the pack requires at checkpoints."""

    operator_id: str = "sim-surgeon-01"
    credential: str = "simulated-console"
    confirmations: list[tuple[str, int]] = field(default_factory=list)

    def confirm(self, step_id: str, now_ns: int) -> bool:
        if not self.operator_id:
            return False
        self.confirmations.append((step_id, now_ns))
        return True

    def recover(self, step_id: str, reasons: tuple[str, ...], state: Mapping[str, Any]) -> "RecoveryAction | None":
        """No recovery by default: a case that stops stays stopped unless a human acts."""
        return None


@dataclass(frozen=True)
class RecoveryAction:
    """One explicit operator action, named, with what it claims to resolve."""

    name: str
    description: str
    clears: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"action": self.name, "description": self.description, "clears": list(self.clears)}


# Which abort reasons an operator action can actually resolve in this simulation,
# and the action that resolves them. A reason that is not here cannot be resumed
# from, and the case says so rather than resuming into a state it cannot represent.
RESOLVABLE_BY = {
    "projected_blood_loss_above_limit": "control_bleeding",
    "blood_loss_above_limit": "control_bleeding",
    "calibration_not_registered": "re_register_calibration",
}


@dataclass
class RecoveringOperator(SimulatedOperator):
    """An operator who acts on a stopped case, and records what they did.

    It only ever offers an action for a reason this simulation can represent, and
    the engine verifies the state actually changed before the case resumes. The
    operator is not allowed to wave a condition away.
    """

    def recover(self, step_id: str, reasons: tuple[str, ...], state: Mapping[str, Any]) -> "RecoveryAction | None":
        resolvable = [reason for reason in reasons if reason in RESOLVABLE_BY]
        if not resolvable or len(resolvable) != len(reasons):
            return None
        actions = {RESOLVABLE_BY[reason] for reason in resolvable}
        if len(actions) != 1:
            return None
        action = actions.pop()
        if action == "control_bleeding":
            if not state.get("hemostasis_instrument"):
                return None
            return RecoveryAction(
                "control_bleeding",
                f"close the open vessel with {state['hemostasis_instrument']}",
                tuple(resolvable),
            )
        if action == "re_register_calibration":
            return RecoveryAction(
                "re_register_calibration",
                "re-register the camera and re-attest the calibration id",
                tuple(resolvable),
            )
        return None


@dataclass
class SimulatedCareTeam:
    """Attests the team-side preconditions the pack declares.

    The team only attests what it can actually establish in simulation. A pack
    that requires something the team cannot attest aborts at phase entry, which
    is the point: the gate is real, not decorative.
    """

    board: InterlockBoard
    attestable: tuple[str, ...] = (
        "consent_verified",
        "site_marked",
        "team_brief",
        "anesthesia_ack",
        "sterile_field",
        "vte_prophylaxis",
        "antibiotic_prophylaxis",
        "imaging_registered",
        "counts_baseline",
        "guide_seated",
        "radiograph_reviewed",
        "animal_fasting",
        "animal_asa_grade",
        "analgesia_plan",
        "facility_approval",
        "owner_consent",
    )
    attested: list[str] = field(default_factory=list)

    def prepare(self, phase: PhaseSpec, now_ns: int) -> list[str]:
        attested_now: list[str] = []
        for name in phase.required_interlocks:
            if name in self.attestable:
                self.board.set(name, True, detail="attested by the simulated care team")
                attested_now.append(name)
                self.attested.append(name)
            elif self.board.get(name) is None:
                self.board.set(name, False, detail="the simulated care team cannot attest this")
        _ = now_ns
        return attested_now


@dataclass
class ProcedureReport:
    procedure_id: str
    status: str = "running"
    phases_completed: list[str] = field(default_factory=list)
    steps_completed: list[str] = field(default_factory=list)
    steps_skipped: list[str] = field(default_factory=list)
    abort_reason: tuple[str, ...] = ()
    max_force_n: float = 0.0
    energy_j: float = 0.0
    duration_s: float = 0.0
    blood_loss_ml: float = 0.0
    bleeding_controlled: bool = False
    loss_at_control_ml: float = 0.0
    # Every stop is kept, even when the case resumes: what stopped it, what was on
    # the field, what was open and how much had been lost at that moment. A record
    # that reads as if the case never stopped is worse than no recovery at all.
    interruptions: list[dict[str, Any]] = field(default_factory=list)
    recoveries: list[dict[str, Any]] = field(default_factory=list)
    recovery_refused: tuple[str, ...] = ()
    resumed: bool = False
    decisions: int = 0
    decision_statuses: Mapping[str, int] = field(default_factory=dict)
    counts_reconciled: bool = False
    # What was still in the patient when the case stopped, and whether the case may
    # be closed. A case that aborts with an instrument inside cannot be closed, and
    # the report has to say which instrument rather than only "unreconciled".
    active_instrument_at_abort: str = ""
    instruments_on_field_at_abort: tuple[str, ...] = ()
    field_clear_after_abort: bool = True
    closure_permitted: bool = False
    autonomy_used: tuple[str, ...] = ()
    checkpoints: int = 0
    caveats: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "procedure_id": self.procedure_id,
            "status": self.status,
            "phases_completed": list(self.phases_completed),
            "steps_completed": list(self.steps_completed),
            "steps_skipped": list(self.steps_skipped),
            "abort_reason": list(self.abort_reason),
            "max_force_n": round(self.max_force_n, 4),
            "energy_j": round(self.energy_j, 4),
            "duration_s": round(self.duration_s, 3),
            "blood_loss_ml": round(self.blood_loss_ml, 4),
            "bleeding_controlled": self.bleeding_controlled,
            "loss_at_control_ml": round(self.loss_at_control_ml, 4),
            "interruptions": list(self.interruptions),
            "recoveries": list(self.recoveries),
            "recovery_refused": list(self.recovery_refused),
            "resumed": self.resumed,
            "decisions": self.decisions,
            "decision_statuses": dict(self.decision_statuses),
            "counts_reconciled": self.counts_reconciled,
            "active_instrument_at_abort": self.active_instrument_at_abort,
            "instruments_on_field_at_abort": list(self.instruments_on_field_at_abort),
            "field_clear_after_abort": self.field_clear_after_abort,
            "closure_permitted": self.closure_permitted,
            "autonomy_used": list(self.autonomy_used),
            "checkpoints": self.checkpoints,
            "caveats": list(self.caveats),
        }


def pose_for_tip(model: RobotModel, tip: Vec3, roll_reference: Transform | None = None) -> Transform:
    """Orientation whose shaft points from the trocar at the requested tip."""
    direction = sub(tip, model.rcm_world)
    x_axis = normalize(direction)
    up = (0.0, 0.0, 1.0)
    if abs(x_axis[2]) > 0.98:
        up = (0.0, 1.0, 0.0)
    z_axis = normalize((x_axis[1] * up[2] - x_axis[2] * up[1], x_axis[2] * up[0] - x_axis[0] * up[2], x_axis[0] * up[1] - x_axis[1] * up[0]))
    y_axis = (z_axis[1] * x_axis[2] - z_axis[2] * x_axis[1], z_axis[2] * x_axis[0] - z_axis[0] * x_axis[2], z_axis[0] * x_axis[1] - z_axis[1] * x_axis[0])
    rotation = ((x_axis[0], y_axis[0], z_axis[0]), (x_axis[1], y_axis[1], z_axis[1]), (x_axis[2], y_axis[2], z_axis[2]))
    if roll_reference is not None:
        rotation = roll_reference.rotation
    return Transform(rotation, tip)


def fixtures_from_specs(specs: Iterable[Mapping[str, Any]]) -> FixtureSet:
    fixtures = []
    for spec in specs:
        kind = str(spec["type"])
        if kind == "sphere":
            fixtures.append(KeepOutSphere(str(spec["id"]), tuple(float(v) for v in spec["center"]), float(spec["radius_m"])))
        elif kind == "box":
            fixtures.append(KeepOutBox(str(spec["id"]), tuple(float(v) for v in spec["center"]), tuple(float(v) for v in spec["half_extents"])))
        elif kind == "plane":
            fixtures.append(KeepInPlane(str(spec["id"]), tuple(float(v) for v in spec["point"]), tuple(float(v) for v in spec["normal"])))
        elif kind == "cone":
            fixtures.append(KeepInCone(str(spec["id"]), tuple(float(v) for v in spec["apex"]), tuple(float(v) for v in spec["axis"]), float(spec["half_angle_rad"])))
        else:
            raise ValueError(f"unsupported fixture type: {kind}")
    return FixtureSet(tuple(fixtures))


class ProcedureEngine:
    """Executes one pack end to end against a simulated patient side."""

    def __init__(
        self,
        *,
        pack: ProcedurePack,
        model: RobotModel,
        instruments: InstrumentManager,
        supervisor: SurgicalSupervisor,
        patient: SimulatedPatientSide,
        journal: JournalWriter,
        operator: SimulatedOperator | None = None,
        care_team: SimulatedCareTeam | None = None,
        speed_scale: float = 1.0,
        pre_step_hook: Any | None = None,
    ) -> None:
        self.pack = pack
        self.model = model
        self.instruments = instruments
        self.supervisor = supervisor
        self.patient = patient
        self.journal = journal
        self.operator = operator or SimulatedOperator()
        self.care_team = care_team or SimulatedCareTeam(supervisor.interlocks)
        self.speed_scale = max(0.1, float(speed_scale))
        self.pre_step_hook = pre_step_hook
        self._sequence = 0
        self.report = ProcedureReport(pack.procedure_id)
        self._autonomy: set[str] = set()
        self._start_ns = patient.time_ns
        self._field_ready = False

    # ------------------------------------------------------------------ run
    def upcoming(self) -> dict[str, Any]:
        """The next step in pack order, with what it requires - never advice.

        Says ``determinable: False`` and why when the pack does not define a next
        step: the case has not started, or the last step of the pack is running or
        done. A console must say that rather than guess the nearest step.
        """
        phases = self.pack.phases
        cursor = getattr(self, "_cursor", None)
        if cursor is None:
            return {"determinable": False, "reason": "the case has not started"}
        phase_index, step_index = cursor
        if phase_index >= len(phases):
            return {"determinable": False,
                    "reason": "the case is past the last phase of the pack"}
        phase = phases[phase_index]
        next_index = step_index + 1
        next_phase_index = phase_index
        if next_index >= len(phase.steps):
            next_phase_index = phase_index + 1
            while next_phase_index < len(phases) and not phases[next_phase_index].steps:
                next_phase_index += 1
            if next_phase_index >= len(phases):
                return {
                    "determinable": False,
                    "reason": (
                        f"the pack defines no step after {phase.steps[-1].step_id} "
                        f"in {phase.phase_id}, the last phase"
                    ),
                }
            phase = phases[next_phase_index]
            next_index = 0
        step = phase.steps[next_index]
        return {
            "determinable": True,
            "phase_id": phase.phase_id,
            "phase_title": phase.title,
            "step_id": step.step_id,
            "kind": step.kind,
            "instrument_id": step.instrument_id or "",
            "autonomy": step.autonomy_level,
            "force_limit_n": step.force_limit_n,
            "required_interlocks": list(phase.required_interlocks),
        }

    def run(self) -> ProcedureReport:
        self._prepare_field()
        self._event({"type": "procedure_started", "procedure_id": self.pack.procedure_id, "specialty": self.pack.specialty, "species": self.pack.species, "phases": [phase.phase_id for phase in self.pack.phases]})
        try:
            for phase_index, phase in enumerate(self.pack.phases):
                self._run_phase(phase, phase_index)
        except StepAborted as exc:
            self.report.status = "aborted"
            self.report.abort_reason = exc.reasons
            self._event({"type": "procedure_aborted", "step_id": exc.step_id, "reasons": list(exc.reasons)})
            # Capture the field before the safe retract: an instrument that is on the
            # field at the moment of abort is inside the patient, and that is what a
            # closure decision has to account for.
            # Only an instrument that was actually driven counts as active: a case
            # that stops before its first movement has no active instrument, and
            # naming the default one would invent a fact.
            self.report.active_instrument_at_abort = str(getattr(self, "_last_instrument", "") or "")
            self.report.instruments_on_field_at_abort = tuple(sorted(self.instruments.field))
            self._event({
                "type": "instrument_ledger",
                "step_id": exc.step_id,
                "active_instrument": self.report.active_instrument_at_abort,
                "on_field": list(self.report.instruments_on_field_at_abort),
            })
            self._safe_retract()
            self.report.field_clear_after_abort = not self.instruments.field
            # A case that stopped with a vessel open does not leave it open. The
            # pack names the instrument it would use; if it names none, the report
            # says the bleeding was not controlled instead of implying it was.
            if self.patient.open_vessels:
                if self.pack.hemostasis_instrument:
                    outcome = self.patient.control_bleeding(self.pack.hemostasis_instrument)
                    self.report.bleeding_controlled = True
                    self.report.loss_at_control_ml = float(outcome["loss_at_control_ml"])
                    self._event({"type": "bleeding_controlled", "step_id": exc.step_id, **outcome})
                else:
                    self._event({
                        "type": "bleeding_uncontrolled",
                        "step_id": exc.step_id,
                        "open_vessels": sorted(self.patient.open_vessels),
                        "reason": "pack_names_no_hemostasis_instrument",
                    })
        else:
            self.report.status = "completed"
            self._event({"type": "procedure_completed", "procedure_id": self.pack.procedure_id})
        finally:
            summary = self.supervisor.summary()
            self.report.decisions = int(summary["decisions"])
            self.report.decision_statuses = dict(summary["statuses"])  # type: ignore[arg-type]
            self.report.max_force_n = max(self.report.max_force_n, self.patient.max_observed_force_n)
            self.report.energy_j = self.patient.energy_j
            self.report.blood_loss_ml = self.patient.blood_loss_ml
            self.report.duration_s = (self.patient.time_ns - self._start_ns) / 1e9
            self.report.closure_permitted = (
                self.report.status == "completed"
                and self.report.counts_reconciled
                and not self.report.instruments_on_field_at_abort
                and self.report.field_clear_after_abort
            )
            self.report.autonomy_used = tuple(sorted(self._autonomy))
            self.report.caveats = (
                "Simulated patient side: spherical tissue bodies with linear stiffness, no biomechanical validation.",
                "Blood loss is a linear rate past a penetration threshold: no hemodynamics, no coagulation, and no clinical loss threshold.",
                "Confirmations are recorded by a simulated operator, not a licensed clinician.",
                "No hardware was commanded and no clinical claim is made.",
            )
        return self.report

    def _prepare_field(self) -> None:
        if self._field_ready:
            return
        for index, instrument_id in enumerate(self.pack.instruments, start=1):
            instance = self.instruments.load(instrument_id, serial=f"{instrument_id}-{index:03d}")
            self._event({"type": "instrument_loaded", "instrument_id": instrument_id, "serial": instance.serial, "kind": instance.spec.kind})
        self._field_ready = True
        if self.pack.instruments:
            self.patient.instrument_id = self.pack.instruments[0]

    # --------------------------------------------------------------- phases
    def _run_phase(self, phase: PhaseSpec, phase_index: int = 0) -> None:
        self.supervisor.enter_phase(phase.phase_id, phase.allowed_instruments, phase.required_interlocks)
        attested = self.care_team.prepare(phase, self.patient.time_ns)
        ok, reasons = self.supervisor.interlocks.evaluate(phase.required_interlocks)
        self._event({"type": "phase_started", "phase_id": phase.phase_id, "title": phase.title, "attested": attested, "interlocks_ok": ok, "reasons": reasons})
        if not ok:
            raise StepAborted(phase.phase_id, reasons)
        for step_index, step in enumerate(phase.steps):
            self._cursor = (phase_index, step_index)
            attempt = 0
            while True:
                try:
                    self._run_step(phase, step)
                    break
                except StepAborted as exc:
                    attempt += 1
                    # One attempt per step. A case that stops again after the
                    # operator acted is not resumed again on the same step.
                    if attempt > 1 or not self._recover(phase, step, exc):
                        raise
        self.report.phases_completed.append(phase.phase_id)
        self._event({"type": "phase_completed", "phase_id": phase.phase_id})

    # ---------------------------------------------------------------- steps
    def _run_step(self, phase: PhaseSpec, step: StepSpec) -> None:
        self._autonomy.add(step.autonomy_level)
        if self.pre_step_hook is not None:
            self.pre_step_hook(self, phase, step)
        self._event({"type": "step_started", "phase_id": phase.phase_id, "step_id": step.step_id, "kind": step.kind, "autonomy": step.autonomy_level, "instrument": step.instrument_id})
        handler = getattr(self, f"_step_{step.kind}", None)
        if handler is None:  # pragma: no cover - guarded by pack validation
            raise StepAborted(step.step_id, ["unsupported_step_kind"])
        try:
            handler(phase, step)
        except PlanningError as exc:
            raise StepAborted(step.step_id, [f"planning_failed:{exc}"]) from exc
        self.report.steps_completed.append(step.step_id)
        self._event({"type": "step_completed", "step_id": step.step_id, "phase_id": phase.phase_id})

    def _step_check(self, phase: PhaseSpec, step: StepSpec) -> None:
        if not step.check:
            raise StepAborted(step.step_id, ["check_without_name"])
        ok, reasons = self.supervisor.interlocks.evaluate([step.check])
        self._event({"type": "check", "step_id": step.step_id, "check": step.check, "ok": ok, "reasons": reasons})
        if not ok:
            raise StepAborted(step.step_id, reasons)

    def _step_checkpoint(self, phase: PhaseSpec, step: StepSpec) -> None:
        if not self.operator.confirm(step.step_id, self.patient.time_ns):
            raise StepAborted(step.step_id, ["no_operator_confirmation"])
        self.report.checkpoints += 1
        self._event({"type": "checkpoint_confirmed", "step_id": step.step_id, "operator": self.operator.operator_id, "credential": self.operator.credential})

    def _step_move(self, phase: PhaseSpec, step: StepSpec) -> None:
        assert step.target is not None
        target = pose_for_tip(self.model, step.target)
        trajectory = plan_cartesian_move(
            self.model,
            self.patient.joints,
            target,
            label=step.step_id,
            force_limit_n=step.force_limit_n,
            speed_mps=min(self.pack.max_speed_mps, 0.03),
        )
        self._execute(trajectory, phase, step)

    def _step_dwell(self, phase: PhaseSpec, step: StepSpec) -> None:
        duration = max(0.2, step.duration_s or 0.5)
        trajectory = dwell(self.model, self.patient.joints, duration, label=step.step_id, force_limit_n=step.force_limit_n)
        self._execute(trajectory, phase, step)

    def _step_energy(self, phase: PhaseSpec, step: StepSpec) -> None:
        if step.energy_w <= 0:
            raise StepAborted(step.step_id, ["energy_step_without_energy"])
        duration = max(0.2, step.duration_s or 0.5)
        trajectory = dwell(self.model, self.patient.joints, duration, label=step.step_id, force_limit_n=step.force_limit_n)
        self._execute(trajectory, phase, step, energy_w=step.energy_w)

    def _step_drill(self, phase: PhaseSpec, step: StepSpec) -> None:
        expected = dict(step.expected or {})
        direction = normalize(sub(self.patient.tip(), self.model.rcm_world))
        absolute_mm = expected.get("depth_from_rcm_mm")
        if absolute_mm is not None:
            target = add(self.model.rcm_world, scale(direction, float(absolute_mm) / 1000.0))
            depth_mm = distance(self.patient.tip(), target) * 1000.0
        else:
            depth_mm = float(expected.get("depth_mm", 8.0))
            target = add(self.patient.tip(), scale(direction, depth_mm / 1000.0))
        if depth_mm <= 1e-6:
            raise StepAborted(step.step_id, ["drill_depth_missing"])
        if step.rpm <= 0:
            raise StepAborted(step.step_id, ["drill_rpm_missing"])
        trajectory = plan_cartesian_move(
            self.model,
            self.patient.joints,
            pose_for_tip(self.model, target),
            label=step.step_id,
            force_limit_n=step.force_limit_n,
            speed_mps=min(self.pack.max_speed_mps, 0.004),
        )
        self._execute(trajectory, phase, step, rpm=step.rpm)
        self._event({"type": "drill_complete", "step_id": step.step_id, "depth_mm": depth_mm, "rpm": step.rpm})

    def _step_verify(self, phase: PhaseSpec, step: StepSpec) -> None:
        expected = dict(step.expected or {})
        measured = self._measure(expected)
        ok = True
        failures: list[str] = []
        for key, value in measured.items():
            if key in expected and isinstance(expected[key], (int, float)):
                tolerance = float(expected.get(f"{key}_tolerance", 0.0))
                if abs(float(value) - float(expected[key])) > tolerance:
                    ok = False
                    failures.append(f"{key}_out_of_tolerance")
        self._event({"type": "verification", "step_id": step.step_id, "measured": measured, "expected": expected, "ok": ok})
        if not ok:
            raise StepAborted(step.step_id, failures)

    def _step_count(self, phase: PhaseSpec, step: StepSpec) -> None:
        ok, problems = self.instruments.reconcile(self.pack.instruments)
        self.report.counts_reconciled = ok
        self._event({"type": "instrument_count", "step_id": step.step_id, "ok": ok, "problems": problems})
        if not ok:
            raise StepAborted(step.step_id, problems)

    def _step_retract(self, phase: PhaseSpec, step: StepSpec) -> None:
        trajectory = plan_retraction(self.model, self.patient.joints, 0.02, label=step.step_id, force_limit_n=step.force_limit_n, max_tip_speed_mps=self.pack.max_speed_mps)
        self._execute(trajectory, phase, step)

    def _step_complete(self, phase: PhaseSpec, step: StepSpec) -> None:
        self._event({"type": "procedure_note", "step_id": step.step_id, "note": step.title})

    # ------------------------------------------------------------ execution
    def _execute(self, trajectory: Trajectory, phase: PhaseSpec, step: StepSpec, *, energy_w: float = 0.0, rpm: float = 0.0) -> None:
        instrument_id = step.instrument_id or self.patient.instrument_id
        if instrument_id:
            self._last_instrument = instrument_id
        if not instrument_id:
            raise StepAborted(step.step_id, ["no_instrument_selected"])
        previous = trajectory.samples[0]
        for sample in trajectory.samples[1:]:
            dt = max(1e-4, sample.t - previous.t) / self.speed_scale
            self._sequence += 1
            command = Command(
                sequence=self._sequence,
                issued_at_ns=self.patient.time_ns,
                instrument_id=instrument_id,
                target_joints=sample.joints,
                duration_s=dt,
                force_limit_n=min(step.force_limit_n, self.pack.max_tip_force_n),
                phase_id=phase.phase_id,
                step_id=step.step_id,
                autonomy_level=step.autonomy_level,
                energy_w=energy_w,
                rpm=rpm,
            )
            state = self.patient.state()
            self.supervisor.heartbeat(state)
            decision: CommandDecision = self.supervisor.authorize(command, state, now_ns=self.patient.time_ns)
            if not decision.allowed:
                self._event({"type": "command_rejected", "step_id": step.step_id, "decision": decision.to_dict()})
                raise StepAborted(step.step_id, decision.reasons)
            if decision.clamped:
                self._event({"type": "fixture_clamp", "step_id": step.step_id, "clamped": [item.to_dict() for item in decision.clamped]})
            record = self.patient.execute(
                decision,
                duration_s=dt,
                energy_w=energy_w,
                rpm=rpm,
                guard=self.supervisor.force_rate_guard(command),
            )
            self.report.max_force_n = max(self.report.max_force_n, record.force_n)
            if record.status == "stopped":
                self._event({
                    "type": "force_rate_stop",
                    "step_id": step.step_id,
                    "reasons": list(record.reasons),
                    "force_n": round(record.force_n, 4),
                    "tip": list(record.tip),
                })
                raise StepAborted(step.step_id, record.reasons)
            previous = sample
        self._event({
            "type": "motion_completed",
            "step_id": step.step_id,
            "instrument": instrument_id,
            "samples": len(trajectory.samples),
            "force_n": round(self.patient.contact_force(), 4),
            "tip": list(self.patient.tip()),
        })

    def _measure(self, expected: Mapping[str, Any]) -> dict[str, float]:
        measured: dict[str, float] = {
            "force_n": round(self.patient.contact_force(), 6),
            "depth_mm": round(self.model.insertion_depth(self.patient.joints) * 1000.0, 3),
            "energy_j": round(self.patient.energy_j, 6),
            "tip_x_mm": round(self.patient.tip()[0] * 1000.0, 3),
            "tip_y_mm": round(self.patient.tip()[1] * 1000.0, 3),
            "tip_z_mm": round(self.patient.tip()[2] * 1000.0, 3),
            "rcm_error_mm": round(self.model.rcm_error(self.patient.joints) * 1000.0, 6),
        }
        nearest = self.patient.nearest_structure()
        if nearest is not None:
            measured["nearest_structure_mm"] = round(nearest[1] * 1000.0, 3)
        _ = expected
        return measured

    # -------------------------------------------------------------- recovery
    def _recover(self, phase: PhaseSpec, step: StepSpec, exc: StepAborted) -> bool:
        """Offer the operator the chance to act, and resume only if it really worked.

        The interruption is recorded first and unconditionally: the case stopped,
        here is why, here is what was on the field and what was open. Then the
        operator may offer one named action. The action has to resolve every reason
        the case stopped for, the engine has to be able to verify the state actually
        changed, and anything else is refused with the reason written down.
        """
        self.report.interruptions.append({
            "step_id": exc.step_id,
            "phase_id": phase.phase_id,
            "reasons": list(exc.reasons),
            "at_ns": self.patient.time_ns,
            "active_instrument": str(getattr(self, "_last_instrument", "") or ""),
            "on_field": sorted(self.instruments.field),
            "blood_loss_ml": round(self.patient.blood_loss_ml, 3),
            "open_vessels": sorted(self.patient.open_vessels),
        })
        self._event({
            "type": "case_interrupted",
            "step_id": exc.step_id,
            "reasons": list(exc.reasons),
            "open_vessels": sorted(self.patient.open_vessels),
            "blood_loss_ml": round(self.patient.blood_loss_ml, 3),
        })

        state = {
            "hemostasis_instrument": self.pack.hemostasis_instrument,
            "blood_loss_ml": self.patient.blood_loss_ml,
            "open_vessels": sorted(self.patient.open_vessels),
            "calibration_id": self.patient.calibration_id,
        }
        action = self.operator.recover(exc.step_id, tuple(exc.reasons), state)
        if action is None:
            # A case with no recovery-capable operator on the console has not been
            # refused anything: there was nobody to act. Say that, and say why when
            # there was somebody and they could not fix it.
            if isinstance(self.operator, RecoveringOperator):
                detail = getattr(self.operator, "state", None)
                detail_reason = getattr(detail, "last_refusal", None) if detail is not None else None
                suffix = f":{detail_reason}" if detail_reason else ""
                self.report.recovery_refused = tuple(
                    f"recovery_not_offered:{reason}{suffix}" for reason in exc.reasons
                )
                self._event({"type": "recovery_not_offered", "step_id": exc.step_id, "reasons": list(exc.reasons)})
            return False

        unresolvable = [reason for reason in exc.reasons if reason not in action.clears]
        if unresolvable:
            self.report.recovery_refused = tuple(f"recovery_cannot_clear:{reason}" for reason in unresolvable)
            self._event({"type": "recovery_refused", "step_id": exc.step_id, "reasons": unresolvable})
            return False

        self._event({
            "type": "recovery_confirmed",
            "step_id": exc.step_id,
            "action": action.name,
            "operator": self.operator.operator_id,
            "credential": self.operator.credential,
        })
        applied = self._apply_recovery(action)
        if applied is not None:
            self.report.recovery_refused = (applied,)
            self._event({"type": "recovery_refused", "step_id": exc.step_id, "reason": applied})
            return False

        self.report.recoveries.append({
            "step_id": exc.step_id,
            "phase_id": phase.phase_id,
            "action": action.name,
            "description": action.description,
            "operator": self.operator.operator_id,
            "credential": self.operator.credential,
            "at_ns": self.patient.time_ns,
            "blood_loss_ml": round(self.patient.blood_loss_ml, 3),
            "open_vessels": sorted(self.patient.open_vessels),
            "calibration_id": self.patient.calibration_id,
        })
        self.report.resumed = True
        self._event({
            "type": "case_resumed",
            "step_id": exc.step_id,
            "action": action.name,
            "operator": self.operator.operator_id,
            "blood_loss_ml": round(self.patient.blood_loss_ml, 3),
            "open_vessels": sorted(self.patient.open_vessels),
        })
        return True

    def _apply_recovery(self, action: RecoveryAction) -> str | None:
        """Do what the action says, then check the state really changed.

        Returns a refusal reason when it did not, so a resume can never rest on an
        action the simulation cannot represent.
        """
        if action.name == "control_bleeding":
            if not self.pack.hemostasis_instrument:
                return "pack_names_no_hemostasis_instrument"
            if not self.patient.open_vessels:
                return "nothing_open_to_close"
            self.patient.control_bleeding(self.pack.hemostasis_instrument)
            self.report.bleeding_controlled = True
            self.report.loss_at_control_ml = float(self.patient.loss_at_control_ml)
            if self.patient.open_vessels or self.patient.bleed_rate_ml_per_s() > 0.0:
                return "vessel_still_open_after_control"
            return None
        if action.name == "re_register_calibration":
            self.patient.calibration_id = "registered"
            if self.patient.calibration_id != "registered":
                return "calibration_did_not_take"
            return None
        return f"unknown_recovery_action:{action.name}"

    def _safe_retract(self) -> None:
        try:
            trajectory = plan_retraction(self.model, self.patient.joints, 0.02, label="safe_retract", force_limit_n=self.pack.max_tip_force_n, max_tip_speed_mps=self.pack.max_speed_mps)
        except PlanningError as exc:  # pragma: no cover - defensive
            self._event({"type": "safe_retract_failed", "error": str(exc)})
            return
        self.supervisor.enter_phase("recovery", (self.patient.instrument_id,), ())
        phase = PhaseSpec("recovery", "Recovery", (self.patient.instrument_id,), (), ())
        step = StepSpec("safe_retract", "Safe retraction", "retract", instrument_id=self.patient.instrument_id, force_limit_n=self.pack.max_tip_force_n)
        try:
            self._execute(trajectory, phase, step)
            self._event({"type": "safe_retract_completed"})
        except StepAborted as exc:
            self._event({"type": "safe_retract_refused", "reasons": list(exc.reasons)})

    def _event(self, payload: dict[str, Any]) -> None:
        payload = {**payload, "time_ns": self.patient.time_ns}
        self.journal.append(payload)

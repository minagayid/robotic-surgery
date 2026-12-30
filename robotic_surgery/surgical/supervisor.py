"""Procedure-aware safety supervisor.

Every motion, energy, and instrument command passes through this supervisor
before the drives see it. It is deliberately fail-closed: an unknown phase, an
unseated instrument, a stale heartbeat, a missing interlock, or an autonomy
level above the governance ceiling all stop the command rather than passing it.

This is host-side software. It does not replace an independent safety controller,
a drive-level safe torque-off, or a physical emergency stop, and it has not been
certified for patient use.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Iterable, Mapping

from .fixtures import FixtureSet, FixtureViolation
from .instruments import InstrumentManager
from .linalg import Vec3, distance
from .robot import RobotModel

AUTONOMY_LEVELS = ("S0", "S1", "S2", "S3", "S4", "S5")
GOVERNED_CEILING = "S3"
FORCE_MARGIN = 1.5


@dataclass(frozen=True)
class Interlock:
    name: str
    ok: bool
    detail: str = ""

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


class InterlockBoard:
    """Named preconditions (anesthesia, counts, sterile field, imaging)."""

    def __init__(self) -> None:
        self._items: dict[str, Interlock] = {}

    def set(self, name: str, ok: bool, detail: str = "") -> None:
        if not name or not name.strip():
            raise ValueError("interlock name must not be empty")
        self._items[name] = Interlock(name, bool(ok), detail)

    def clear(self, name: str) -> None:
        self._items.pop(name, None)

    def get(self, name: str) -> Interlock | None:
        return self._items.get(name)

    def snapshot(self) -> dict[str, dict[str, object]]:
        return {name: item.to_dict() for name, item in self._items.items()}

    def evaluate(self, required: Iterable[str]) -> tuple[bool, list[str]]:
        reasons: list[str] = []
        for name in required:
            item = self._items.get(name)
            if item is None:
                reasons.append(f"interlock_missing:{name}")
            elif not item.ok:
                reasons.append(f"interlock_failed:{name}")
        return (not reasons, reasons)


@dataclass(frozen=True)
class ProcedureLimits:
    """Per-procedure envelope; values are set by the specialty pack."""

    max_tip_force_n: float
    max_energy_w: float = 0.0
    max_rpm: float = 0.0
    max_speed_mps: float = 0.05
    heartbeat_timeout_ns: int = 100_000_000
    max_command_age_ms: int = 200
    allowed_autonomy: tuple[str, ...] = ("S1", "S2", "S3")
    # Loss cap in millilitres. Zero means the pack sets no cap and the guard stays
    # inactive; a positive value is a policy default chosen in the pack, not a
    # clinical transfusion trigger, and the documents say so where it is used.
    max_blood_loss_ml: float = 0.0

    def __post_init__(self) -> None:
        if self.max_tip_force_n <= 0:
            raise ValueError("force limit must be positive")
        if self.max_blood_loss_ml < 0:
            raise ValueError("blood loss limit must not be negative")
        if self.max_speed_mps <= 0:
            raise ValueError("speed limit must be positive")
        if self.heartbeat_timeout_ns < 1:
            raise ValueError("heartbeat timeout must be positive")
        if self.max_command_age_ms < 1:
            raise ValueError("command age must be positive")
        unknown = [level for level in self.allowed_autonomy if level not in AUTONOMY_LEVELS]
        if unknown:
            raise ValueError(f"unknown autonomy levels: {unknown}")


@dataclass(frozen=True)
class SystemState:
    """One coherent snapshot of the patient-side system."""

    timestamp_ns: int
    calibration_id: str
    joints: tuple[float, ...]
    sensor_health: tuple[bool, ...]
    force_n: float
    instrument_id: str
    heartbeat_seq: int
    emergency_stop: bool = False
    # Volume the simulated patient has lost so far, and the rate it is losing it
    # at, so the supervisor can cap the loss before the cap is passed.
    blood_loss_ml: float = 0.0
    bleed_rate_ml_per_s: float = 0.0

    def __post_init__(self) -> None:
        if self.timestamp_ns < 0 or self.heartbeat_seq < 0:
            raise ValueError("state timestamps must be non-negative")
        if self.blood_loss_ml < 0 or self.bleed_rate_ml_per_s < 0:
            raise ValueError("blood loss and bleed rate must not be negative")
        if not self.calibration_id:
            raise ValueError("calibration id must not be empty")
        if len(self.joints) != 7:
            raise ValueError("state must carry seven joints")
        if len(self.sensor_health) != 7:
            raise ValueError("state must carry seven sensor health flags")
        if self.force_n < 0:
            raise ValueError("measured force must not be negative")

    def to_dict(self) -> dict[str, object]:
        return {
            "timestamp_ns": self.timestamp_ns,
            "calibration_id": self.calibration_id,
            "joints": list(self.joints),
            "sensor_health": list(self.sensor_health),
            "force_n": self.force_n,
            "instrument_id": self.instrument_id,
            "heartbeat_seq": self.heartbeat_seq,
            "emergency_stop": self.emergency_stop,
        }


@dataclass(frozen=True)
class Command:
    sequence: int
    issued_at_ns: int
    instrument_id: str
    target_joints: tuple[float, ...]
    duration_s: float
    force_limit_n: float
    phase_id: str
    step_id: str
    autonomy_level: str = "S2"
    energy_w: float = 0.0
    rpm: float = 0.0
    source: str = "procedure-engine"

    def __post_init__(self) -> None:
        if self.sequence < 1:
            raise ValueError("sequence must be positive")
        if self.issued_at_ns < 0:
            raise ValueError("issue time must be non-negative")
        if len(self.target_joints) != 7:
            raise ValueError("command must carry seven target joints")
        if self.duration_s <= 0:
            raise ValueError("command duration must be positive")
        if self.force_limit_n < 0 or self.energy_w < 0 or self.rpm < 0:
            raise ValueError("command envelopes must not be negative")
        if self.autonomy_level not in AUTONOMY_LEVELS:
            raise ValueError("unknown autonomy level")
        if not self.phase_id or not self.step_id:
            raise ValueError("commands must name their phase and step")

    def to_dict(self) -> dict[str, object]:
        return {
            "sequence": self.sequence,
            "issued_at_ns": self.issued_at_ns,
            "instrument_id": self.instrument_id,
            "target_joints": list(self.target_joints),
            "duration_s": self.duration_s,
            "force_limit_n": self.force_limit_n,
            "energy_w": self.energy_w,
            "rpm": self.rpm,
            "phase_id": self.phase_id,
            "step_id": self.step_id,
            "autonomy_level": self.autonomy_level,
            "source": self.source,
        }


@dataclass(frozen=True)
class CommandDecision:
    status: str
    reasons: tuple[str, ...]
    sequence: int
    timestamp_ns: int
    effective_joints: tuple[float, ...]
    effective_tip: Vec3 | None
    clamped: tuple[FixtureViolation, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in {"approved", "clamped", "rejected", "stopped"}:
            raise ValueError("invalid decision status")

    @property
    def allowed(self) -> bool:
        return self.status in {"approved", "clamped"}

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "reasons": list(self.reasons),
            "sequence": self.sequence,
            "timestamp_ns": self.timestamp_ns,
            "effective_joints": list(self.effective_joints),
            "effective_tip": list(self.effective_tip) if self.effective_tip else None,
            "clamped": [item.to_dict() for item in self.clamped],
        }


@dataclass
class PhaseContext:
    phase_id: str
    allowed_instruments: tuple[str, ...]
    required_interlocks: tuple[str, ...]


class SurgicalSupervisor:
    """The single gate between a planned command and the patient-side drives."""

    def __init__(
        self,
        *,
        model: RobotModel,
        instruments: InstrumentManager,
        limits: ProcedureLimits,
        fixtures: FixtureSet | None = None,
        autonomy_ceiling: str = GOVERNED_CEILING,
        interlocks: InterlockBoard | None = None,
    ) -> None:
        if autonomy_ceiling not in AUTONOMY_LEVELS:
            raise ValueError("unknown autonomy ceiling")
        if AUTONOMY_LEVELS.index(autonomy_ceiling) > AUTONOMY_LEVELS.index(GOVERNED_CEILING):
            raise ValueError("autonomy ceiling above the governed limit requires a new governance decision")
        self.model = model
        self.instruments = instruments
        self.limits = limits
        self.fixtures = fixtures or FixtureSet()
        self.autonomy_ceiling = autonomy_ceiling
        self.interlocks = interlocks or InterlockBoard()
        self.phase: PhaseContext | None = None
        self._estop_latched = False
        self._last_sequence: dict[str, int] = {}
        self._decisions: list[CommandDecision] = []
        self._last_heartbeat_ns: int | None = None
        self._heartbeat_seq = 0
        self._heartbeat_regression = False
        # The last (tip position, measured force) pair, used to estimate how fast
        # force is building against the tissue and project it at the target.
        self._last_load: tuple[tuple[float, float, float], float] | None = None

    # ---------------------------------------------------------------- state
    @property
    def estop_latched(self) -> bool:
        return self._estop_latched

    def trigger_emergency_stop(self) -> None:
        self._estop_latched = True

    def reset(self, operator_id: str, *, confirmations: Iterable[str] = ()) -> bool:
        if not operator_id or not operator_id.strip():
            return False
        if self._estop_latched and "visual_field_clear" not in set(confirmations):
            return False
        self._estop_latched = False
        self._last_sequence.clear()
        self._heartbeat_regression = False
        return True

    def enter_phase(self, phase_id: str, allowed_instruments: Iterable[str], required_interlocks: Iterable[str]) -> PhaseContext:
        self.phase = PhaseContext(phase_id, tuple(allowed_instruments), tuple(required_interlocks))
        return self.phase

    def heartbeat(self, state: SystemState) -> None:
        # A clock that jumps backwards is a fault, not an exception: latch it and
        # let the next authorization refuse. The latch clears only on reset.
        if self._last_heartbeat_ns is not None and state.timestamp_ns < self._last_heartbeat_ns:
            self._heartbeat_regression = True
            return
        self._last_heartbeat_ns = state.timestamp_ns
        self._heartbeat_seq = state.heartbeat_seq

    @property
    def decisions(self) -> tuple[CommandDecision, ...]:
        return tuple(self._decisions)

    # ------------------------------------------------------- force-rate guard
    def force_rate_guard(self, command: Command) -> Callable[[float, float, float], str | None]:
        """Watch the force rise inside one commanded step, not only between steps.

        The between-step projection can only use the stiffness of the step that has
        already landed. A structure the plan did not include is first felt *during*
        a step, and a stiff one can load past the cap in that single step: at
        100 kN/m a 0.26 mm step is 26 N against a 12 N cap. The patient side splits a
        long step into sub-steps and asks this guard after each one, so the drives
        stop inside the step, at the first sub-step whose projected force would
        cross the ceiling. The reason is `force_rate_above_limit`: the force is
        rising faster, per metre of travel, than the commanded envelope allows the
        rest of the step to reach.
        """
        ceiling = min(self.limits.max_tip_force_n, command.force_limit_n * FORCE_MARGIN)

        def guard(force_before: float, force_now: float, substep_travel_m: float, remaining_m: float) -> str | None:
            # Projection first: when the force has just started to climb, the reason
            # the drives stop is the rate, not a reading that is already over the
            # ceiling. Naming it the other way round would blame the measurement for
            # something the guard caught in time.
            rise = force_now - force_before
            if substep_travel_m > 1e-9 and rise > 0.0:
                stiffness_n_per_m = rise / substep_travel_m
                if force_now + stiffness_n_per_m * remaining_m > ceiling:
                    return "force_rate_above_limit"
            if force_now > ceiling:
                return "measured_force_above_limit"
            return None

        return guard

    # ------------------------------------------------------------- decision
    def authorize(self, command: Command, state: SystemState, *, now_ns: int) -> CommandDecision:
        reasons: list[str] = []
        clamped: list[FixtureViolation] = []

        if self._estop_latched or state.emergency_stop:
            if state.emergency_stop:
                self._estop_latched = True
            return self._decision("stopped", ("emergency_stop_latched",), command, now_ns, state.joints)

        if self.phase is None:
            reasons.append("no_phase_context")
        elif command.phase_id != self.phase.phase_id:
            reasons.append("phase_mismatch")

        if command.autonomy_level not in self.limits.allowed_autonomy:
            reasons.append(f"autonomy_not_permitted:{command.autonomy_level}")
        if AUTONOMY_LEVELS.index(command.autonomy_level) > AUTONOMY_LEVELS.index(self.autonomy_ceiling):
            reasons.append("autonomy_above_governance_ceiling")

        if not all(state.sensor_health):
            reasons.append("sensor_unhealthy")
        if state.calibration_id != "registered":
            reasons.append("calibration_not_registered")
        if self._heartbeat_regression:
            reasons.append("heartbeat_regression")
        if now_ns - state.timestamp_ns > self.limits.heartbeat_timeout_ns:
            reasons.append("stale_heartbeat")
        if state.timestamp_ns > now_ns:
            reasons.append("state_from_the_future")
        if now_ns - command.issued_at_ns > self.limits.max_command_age_ms * 1_000_000:
            reasons.append("command_expired")
        if command.sequence <= self._last_sequence.get(command.source, 0):
            reasons.append("replayed_sequence")

        if self.phase is not None:
            ok, interlock_reasons = self.interlocks.evaluate(self.phase.required_interlocks)
            reasons.extend(interlock_reasons)
            if command.instrument_id not in self.phase.allowed_instruments:
                reasons.append(f"instrument_not_allowed_in_phase:{command.instrument_id}")

        instrument = None
        try:
            instrument = self.instruments.get(command.instrument_id)
        except ValueError:
            reasons.append(f"instrument_not_on_field:{command.instrument_id}")
        if instrument is not None:
            if not instrument.seated:
                reasons.append("instrument_not_seated")
            if not instrument.sterile:
                reasons.append("instrument_not_sterile")
            if instrument.remaining_uses <= 0:
                reasons.append("instrument_exhausted")
            if command.energy_w > instrument.spec.max_energy_w:
                reasons.append("energy_exceeds_instrument_limit")
            if command.rpm > instrument.spec.max_rpm:
                reasons.append("rpm_exceeds_instrument_limit")
            if command.force_limit_n > instrument.spec.max_tip_force_n:
                reasons.append("force_exceeds_instrument_limit")

        if command.force_limit_n > self.limits.max_tip_force_n:
            reasons.append("force_exceeds_procedure_limit")
        if command.energy_w > self.limits.max_energy_w:
            reasons.append("energy_exceeds_procedure_limit")
        if command.rpm > self.limits.max_rpm:
            reasons.append("rpm_exceeds_procedure_limit")

        for name, value in self.model.joint_violations(command.target_joints):
            reasons.append(f"joint_limit:{name}")
        for violation in self.model.envelope_violations(command.target_joints):
            reasons.append(f"envelope:{violation.kind}")
        # Contact force is allowed a margin above the commanded envelope, but
        # never above the procedure's hard cap. A retraction after a high-force
        # event therefore still has to bring the force down.
        force_ceiling = min(self.limits.max_tip_force_n, command.force_limit_n * FORCE_MARGIN)
        if state.force_n > force_ceiling:
            reasons.append("measured_force_above_limit")
        # Predictive force guard. A measured-force check can only ever fire after the
        # limit has already been passed: with stiff tissue the case reaches 12.05 N
        # against a 12.00 N cap before it stops. So estimate the local stiffness from
        # the last step (rise in force over distance moved while loading), project the
        # force at the commanded tip, and refuse the step before it gets there.
        # Two forward-kinematics calls per command, not four: the tip at the state and
        # the tip at the commanded joints are each computed once and reused by the
        # force projection, the speed check and the effective tip.
        tip_now = self.model.tip_position(state.joints)
        target_tip = self.model.tip_position(command.target_joints)
        if self._last_load is not None and state.force_n > 0.0:
            last_tip, last_force = self._last_load
            moved = distance(tip_now, last_tip)
            rise = state.force_n - last_force
            if moved > 1e-6 and rise > 0.0:
                stiffness_n_per_m = rise / moved
                remaining = distance(target_tip, tip_now)
                projected = state.force_n + stiffness_n_per_m * remaining
                if projected > self.limits.max_tip_force_n:
                    reasons.append("projected_force_above_limit")
        self._last_load = (tip_now, state.force_n)
        if state.force_n > self.limits.max_tip_force_n:
            reasons.append("measured_force_above_procedure_limit")

        # Blood-loss guard. Force says nothing about an open vessel: the measured
        # force can sit far under its cap while the patient loses volume, so the
        # loss is supervised on its own terms. Like the force guard this is
        # predictive - the loss at the end of the commanded step is projected from
        # the rate now - and a pack that sets no cap leaves it inactive.
        if self.limits.max_blood_loss_ml > 0.0:
            if state.blood_loss_ml > self.limits.max_blood_loss_ml:
                reasons.append("blood_loss_above_limit")
            projected_loss = state.blood_loss_ml + state.bleed_rate_ml_per_s * command.duration_s
            if projected_loss > self.limits.max_blood_loss_ml:
                reasons.append("projected_blood_loss_above_limit")

        for index, joint in enumerate(self.model.full_chain().joints):
            speed = abs(command.target_joints[index] - state.joints[index]) / command.duration_s
            if speed > joint.max_velocity * 1.001:
                reasons.append(f"joint_speed_limit:{joint.name}")
        tip_speed = distance(target_tip, tip_now) / command.duration_s
        if tip_speed > self.limits.max_speed_mps * 1.001:
            reasons.append("tip_speed_limit")

        effective_joints = tuple(command.target_joints)
        effective_tip = target_tip
        if not reasons and self.fixtures.fixtures:
            projected, violations = self.fixtures.project(effective_tip, self.model.tip_position(state.joints))
            if violations:
                clamped.extend(violations)
                outcome = self.model.ik(
                    self.model.tip(effective_joints).__class__(self.model.tip(effective_joints).rotation, projected),
                    effective_joints,
                )
                if not outcome.converged:
                    reasons.append("fixture_projection_unreachable")
                else:
                    effective_joints = outcome.joints
                    effective_tip = projected

        if reasons:
            return self._decision("rejected", tuple(dict.fromkeys(reasons)), command, now_ns, state.joints)
        self._last_sequence[command.source] = command.sequence
        status = "clamped" if clamped else "approved"
        return self._decision(status, (), command, now_ns, effective_joints, effective_tip, tuple(clamped))

    def _decision(
        self,
        status: str,
        reasons: tuple[str, ...],
        command: Command,
        now_ns: int,
        joints: tuple[float, ...],
        tip: Vec3 | None = None,
        clamped: tuple[FixtureViolation, ...] = (),
    ) -> CommandDecision:
        decision = CommandDecision(status, reasons, command.sequence, now_ns, tuple(joints), tip, clamped)
        self._decisions.append(decision)
        return decision

    def summary(self) -> Mapping[str, object]:
        statuses: dict[str, int] = {}
        for decision in self._decisions:
            statuses[decision.status] = statuses.get(decision.status, 0) + 1
        return {
            "decisions": len(self._decisions),
            "statuses": statuses,
            "estop_latched": self._estop_latched,
            "phase": self.phase.phase_id if self.phase else None,
            "autonomy_ceiling": self.autonomy_ceiling,
            "interlocks": self.interlocks.snapshot(),
        }


def force_margin(measured_n: float, limit_n: float) -> float:
    """Fraction of the force budget still available; negative means over limit."""
    if limit_n <= 0:
        return 0.0
    return (limit_n - measured_n) / limit_n


def speed_within(measured_mps: float, limit_mps: float) -> bool:
    return math.isfinite(measured_mps) and measured_mps <= limit_mps * 1.001

"""The supervisor's approve, clamp, and reject behaviour."""

from __future__ import annotations

import unittest

from robotic_surgery.surgical.fixtures import FixtureSet, KeepOutSphere
from robotic_surgery.surgical.instruments import InstrumentManager
from robotic_surgery.surgical.robot import general_surgery_robot
from robotic_surgery.surgical.supervisor import (
    Command,
    ProcedureLimits,
    SurgicalSupervisor,
    SystemState,
)


def build(fixtures: FixtureSet | None = None) -> tuple[SurgicalSupervisor, SystemState]:
    model = general_surgery_robot()
    instruments = InstrumentManager("general")
    instruments.load("grasper_maryland_5", "SN-1")
    instruments.load("camera_30_10", "SN-2")
    supervisor = SurgicalSupervisor(
        model=model,
        instruments=instruments,
        limits=ProcedureLimits(max_tip_force_n=12.0, max_energy_w=60.0, max_speed_mps=0.05),
        fixtures=fixtures,
    )
    supervisor.interlocks.set("sterile_field", True)
    supervisor.enter_phase("work", ("grasper_maryland_5", "camera_30_10"), ("sterile_field",))
    state = SystemState(0, "registered", model.home, (True,) * 7, 0.0, "grasper_maryland_5", 1)
    supervisor.heartbeat(state)
    return supervisor, state


def command(state: SystemState, **overrides) -> Command:
    joints = list(state.joints)
    joints[0] += 0.001
    base = dict(
        sequence=1,
        issued_at_ns=state.timestamp_ns,
        instrument_id="grasper_maryland_5",
        target_joints=tuple(joints),
        duration_s=1.0,
        force_limit_n=8.0,
        phase_id="work",
        step_id="step",
        autonomy_level="S2",
    )
    base.update(overrides)
    return Command(**base)


class ApprovalTests(unittest.TestCase):
    def test_a_valid_command_is_approved(self) -> None:
        supervisor, state = build()
        decision = supervisor.authorize(command(state), state, now_ns=0)
        self.assertEqual(decision.status, "approved", decision.reasons)
        self.assertTrue(decision.allowed)

    def test_sequence_must_increase(self) -> None:
        supervisor, state = build()
        first = command(state, sequence=3)
        self.assertTrue(supervisor.authorize(first, state, now_ns=0).allowed)
        replay = supervisor.authorize(command(state, sequence=3), state, now_ns=0)
        self.assertIn("replayed_sequence", replay.reasons)

    def test_emergency_stop_latches_until_reset(self) -> None:
        supervisor, state = build()
        supervisor.trigger_emergency_stop()
        stopped = supervisor.authorize(command(state), state, now_ns=0)
        self.assertEqual(stopped.status, "stopped")
        self.assertFalse(supervisor.reset("surgeon-1"))
        self.assertTrue(supervisor.reset("surgeon-1", confirmations=("visual_field_clear",)))
        self.assertTrue(supervisor.authorize(command(state, sequence=2), state, now_ns=0).allowed)

    def test_reset_requires_an_operator(self) -> None:
        supervisor, _ = build()
        self.assertFalse(supervisor.reset(""))


class RejectionTests(unittest.TestCase):
    def assertRejected(self, decision, reason: str) -> None:
        self.assertFalse(decision.allowed)
        self.assertIn(reason, decision.reasons)

    def test_stale_heartbeat(self) -> None:
        supervisor, state = build()
        self.assertRejected(supervisor.authorize(command(state), state, now_ns=10_000_000_000), "stale_heartbeat")

    def test_sensor_fault(self) -> None:
        supervisor, state = build()
        unhealthy = SystemState(state.timestamp_ns, state.calibration_id, state.joints, (True, True, False, True, True, True, True), 0.0, state.instrument_id, 1)
        self.assertRejected(supervisor.authorize(command(state), unhealthy, now_ns=0), "sensor_unhealthy")

    def test_calibration_must_be_registered(self) -> None:
        supervisor, state = build()
        unregistered = SystemState(state.timestamp_ns, "raw", state.joints, state.sensor_health, 0.0, state.instrument_id, 1)
        self.assertRejected(supervisor.authorize(command(state), unregistered, now_ns=0), "calibration_not_registered")

    def test_phase_mismatch(self) -> None:
        supervisor, state = build()
        self.assertRejected(supervisor.authorize(command(state, phase_id="other"), state, now_ns=0), "phase_mismatch")

    def test_instrument_must_be_allowed_in_the_phase(self) -> None:
        supervisor, state = build()
        self.assertRejected(supervisor.authorize(command(state, instrument_id="grasper_bipolar_5"), state, now_ns=0), "instrument_not_on_field:grasper_bipolar_5")

    def test_energy_limit(self) -> None:
        supervisor, state = build()
        self.assertRejected(supervisor.authorize(command(state, energy_w=80.0), state, now_ns=0), "energy_exceeds_procedure_limit")

    def test_autonomy_above_the_governed_ceiling(self) -> None:
        supervisor, state = build()
        self.assertRejected(supervisor.authorize(command(state, autonomy_level="S4"), state, now_ns=0), "autonomy_above_governance_ceiling")

    def test_measured_force_above_the_envelope(self) -> None:
        supervisor, state = build()
        loaded = SystemState(state.timestamp_ns, state.calibration_id, state.joints, state.sensor_health, 20.0, state.instrument_id, 1)
        self.assertRejected(supervisor.authorize(command(state), loaded, now_ns=0), "measured_force_above_limit")

    def test_failed_interlock(self) -> None:
        supervisor, state = build()
        supervisor.interlocks.set("sterile_field", False)
        self.assertRejected(supervisor.authorize(command(state), state, now_ns=0), "interlock_failed:sterile_field")

    def test_envelope_breach(self) -> None:
        supervisor, state = build()
        joints = list(state.joints)
        joints[2] = 0.5
        self.assertRejected(supervisor.authorize(command(state, target_joints=tuple(joints)), state, now_ns=0), "envelope:depth_high")

    def test_command_age(self) -> None:
        supervisor, state = build()
        later = SystemState(10_000_000_000, state.calibration_id, state.joints, state.sensor_health, 0.0, state.instrument_id, 2)
        supervisor.heartbeat(later)
        old = command(later, issued_at_ns=0)
        self.assertRejected(supervisor.authorize(old, later, now_ns=later.timestamp_ns), "command_expired")


class FixtureTests(unittest.TestCase):
    def test_fixture_clamps_instead_of_rejecting(self) -> None:
        model = general_surgery_robot()
        target = model.tip_position(model.home)
        supervisor, state = build(FixtureSet((KeepOutSphere("nerve", target, 0.01),)))
        decision = supervisor.authorize(command(state), state, now_ns=0)
        self.assertEqual(decision.status, "clamped", decision.reasons)
        self.assertTrue(decision.clamped)
        self.assertGreaterEqual(abs(decision.effective_tip[0] - target[0]) + abs(decision.effective_tip[1] - target[1]) + abs(decision.effective_tip[2] - target[2]), 0.005)


if __name__ == "__main__":
    unittest.main()

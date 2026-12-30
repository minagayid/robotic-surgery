"""Simulated patient side: contact force, energy, and state."""

from __future__ import annotations

import unittest

from robotic_surgery.surgical.patient import SimulatedPatientSide, TissueBody
from robotic_surgery.surgical.robot import general_surgery_robot
from robotic_surgery.surgical.supervisor import CommandDecision


class PatientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.model = general_surgery_robot()
        self.tip = self.model.tip_position(self.model.home)
        self.patient = SimulatedPatientSide(
            model=self.model,
            bodies=(TissueBody("organ", self.tip, 0.01, 500.0),),
            joints=self.model.home,
            instrument_id="grasper_maryland_5",
        )

    def test_contact_force_is_proportional_to_penetration(self) -> None:
        self.assertAlmostEqual(self.patient.contact_force(), 5.0, places=6)

    def test_state_reports_the_tip_force_and_instrument(self) -> None:
        state = self.patient.state()
        self.assertAlmostEqual(state.force_n, 5.0, places=6)
        self.assertEqual(state.instrument_id, "grasper_maryland_5")
        self.assertEqual(len(state.joints), 7)

    def test_execute_advances_time_and_energy(self) -> None:
        decision = CommandDecision("approved", (), 1, 0, self.patient.joints, self.tip)
        record = self.patient.execute(decision, duration_s=0.5, energy_w=20.0)
        self.assertAlmostEqual(record.energy_j, 10.0, places=6)
        self.assertEqual(self.patient.time_ns, 500_000_000)

    def test_rejected_command_does_not_move(self) -> None:
        decision = CommandDecision("rejected", ("nope",), 1, 0, self.patient.joints, None)
        record = self.patient.execute(decision, duration_s=0.5)
        self.assertEqual(record.status, "rejected")
        self.assertEqual(self.patient.time_ns, 0)

    def test_sensor_health_can_be_changed(self) -> None:
        self.patient.set_sensor_health(3, False)
        self.assertFalse(self.patient.state().sensor_health[3])
        with self.assertRaises(IndexError):
            self.patient.set_sensor_health(9, False)

    def test_nearest_structure_distance(self) -> None:
        name, distance = self.patient.nearest_structure()
        self.assertEqual(name, "organ")
        self.assertAlmostEqual(distance, -0.01, places=6)

    # ------------------------------------------------------------- blood loss
    def bleeding_patient(self, rate: float = 800.0, threshold: float = 0.001) -> SimulatedPatientSide:
        return SimulatedPatientSide(
            model=self.model,
            bodies=(
                TissueBody(
                    "vessel",
                    self.tip,
                    0.004,
                    150.0,
                    "vessel",
                    bleed_rate_ml_per_s_per_m=rate,
                    bleed_threshold_m=threshold,
                ),
            ),
            joints=self.model.home,
            instrument_id="grasper_maryland_5",
        )

    def test_a_body_without_a_rate_does_not_bleed(self) -> None:
        decision = CommandDecision("approved", (), 1, 0, self.patient.joints, self.tip)
        self.patient.execute(decision, duration_s=1.0)
        self.assertEqual(self.patient.blood_loss_ml, 0.0)
        self.assertEqual(self.patient.state().bleed_rate_ml_per_s, 0.0)

    def test_blood_loss_is_the_rate_times_the_time_it_was_open(self) -> None:
        """4 mm of penetration past a 1 mm threshold at 800 ml/s/m is 2.4 ml/s."""
        patient = self.bleeding_patient()
        decision = CommandDecision("approved", (), 1, 0, patient.joints, self.tip)
        patient.execute(decision, duration_s=0.5)
        self.assertAlmostEqual(patient.blood_loss_ml, 1.2, places=6)
        patient.execute(decision, duration_s=0.5)
        self.assertAlmostEqual(patient.blood_loss_ml, 2.4, places=6)
        self.assertAlmostEqual(patient.state().bleed_rate_ml_per_s, 2.4, places=6)

    def test_a_vessel_keeps_bleeding_after_the_tip_leaves_it(self) -> None:
        """Nothing in this model closes a vessel again: it is open for the case."""
        patient = self.bleeding_patient()
        first = CommandDecision("approved", (), 1, 0, patient.joints, self.tip)
        patient.execute(first, duration_s=0.1)
        away = self.model.home[:3] + (0.0, 0.0, 0.0, 0.0)
        second = CommandDecision("approved", (), 2, 0, away, None)
        patient.execute(second, duration_s=1.0)
        self.assertIn("vessel", patient.open_vessels)
        self.assertGreater(patient.blood_loss_ml, 2.0)

    def test_a_vessel_inside_its_threshold_stays_closed(self) -> None:
        patient = self.bleeding_patient(threshold=0.01)
        decision = CommandDecision("approved", (), 1, 0, patient.joints, self.tip)
        patient.execute(decision, duration_s=1.0)
        self.assertEqual(patient.blood_loss_ml, 0.0)
        self.assertEqual(patient.open_vessels, {})


if __name__ == "__main__":
    unittest.main()


class SubStepGuardTests(unittest.TestCase):
    """A guard sees the force inside a step, and the drives stop where it says."""

    def setUp(self) -> None:
        self.model = general_surgery_robot()
        self.patient = SimulatedPatientSide(
            model=self.model,
            bodies=(),
            joints=self.model.home,
            instrument_id="grasper_maryland_5",
        )

    def test_a_guard_stops_the_step_short_of_the_target(self) -> None:
        target = list(self.model.home)
        target[2] += 0.002
        decision = CommandDecision("approved", (), 1, 0, tuple(target), None)
        seen: list[tuple[float, float]] = []

        def guard(force_before: float, force_now: float, substep_travel_m: float, remaining_m: float) -> str | None:
            seen.append((force_now, remaining_m))
            return "force_rate_above_limit" if remaining_m < 0.001 else None

        record = self.patient.execute(decision, duration_s=0.01, guard=guard)
        self.assertEqual(record.status, "stopped")
        self.assertEqual(record.reasons, ("force_rate_above_limit",))
        self.assertGreater(len(seen), 1)
        # Stopped inside the motion: the tip is short of the commanded target.
        self.assertNotAlmostEqual(self.patient.joints[2], target[2], places=9)

    def test_a_short_step_is_not_split_and_moves_fully(self) -> None:
        target = list(self.model.home)
        target[2] += 0.00001
        decision = CommandDecision("approved", (), 1, 0, tuple(target), None)
        calls: list[int] = []

        def guard(force_before: float, force_now: float, substep_travel_m: float, remaining_m: float) -> str | None:
            calls.append(1)
            return "force_rate_above_limit"

        record = self.patient.execute(decision, duration_s=0.01, guard=guard)
        self.assertEqual(calls, [])
        self.assertEqual(record.status, "approved")
        self.assertAlmostEqual(self.patient.joints[2], target[2], places=12)

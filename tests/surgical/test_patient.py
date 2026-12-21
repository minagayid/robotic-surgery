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


if __name__ == "__main__":
    unittest.main()

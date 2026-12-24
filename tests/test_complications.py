"""Abnormal-patient scenarios: the supervisor must fail closed, not quietly continue."""

import unittest

from robotic_surgery.surgical.complications import SCENARIOS, run_scenario


class ComplicationTests(unittest.TestCase):
    def scenario(self, name):
        return next(item for item in SCENARIOS if item.name == name)

    def test_nominal_case_completes_and_reconciles(self):
        row = run_scenario("general_lap_chole", self.scenario("nominal"))
        self.assertEqual(row["status"], "completed")
        self.assertTrue(row["counts_reconciled"])
        self.assertFalse(row["force_over_cap"])

    def test_lost_calibration_stops_the_case_before_it_moves(self):
        row = run_scenario("general_lap_chole", self.scenario("calibration_lost"))
        self.assertEqual(row["status"], "aborted")
        self.assertIn("calibration_not_registered", row["abort_reason"])

    def test_failing_force_sensor_stops_the_case(self):
        row = run_scenario("general_lap_chole", self.scenario("force_sensor_fault"))
        self.assertEqual(row["status"], "aborted")
        self.assertIn("sensor_unhealthy", row["abort_reason"])

    def test_stiff_tissue_is_stopped_by_the_force_limit(self):
        row = run_scenario("general_lap_chole", self.scenario("adhesion_6x"))
        self.assertEqual(row["status"], "aborted")
        self.assertTrue(any("force" in reason for reason in row["abort_reason"]))


if __name__ == "__main__":
    unittest.main()

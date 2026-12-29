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

    def test_an_open_vessel_stops_the_case_while_every_force_reading_is_comfortable(self):
        """The point of the loss guard: a case can be unsafe with the force far under
        its cap, so the force limit cannot be what catches it."""
        row = run_scenario("general_lap_chole", self.scenario("vessel_bleed"))
        self.assertEqual(row["status"], "aborted")
        self.assertIn("projected_blood_loss_above_limit", row["abort_reason"])
        self.assertFalse(row["force_over_cap"])
        self.assertLess(row["max_force_n"], 0.25 * row["force_cap_n"])
        self.assertLessEqual(row["blood_loss_ml"], row["blood_loss_cap_ml"])
        self.assertGreater(row["blood_loss_ml"], 0.9 * row["blood_loss_cap_ml"])
        self.assertFalse(row["closure_permitted"])

    def test_a_failing_sensor_stops_the_bleeding_case_before_any_blood_is_lost(self):
        row = run_scenario("general_lap_chole", self.scenario("vessel_bleed_sensor_fault"))
        self.assertEqual(row["status"], "aborted")
        self.assertIn("sensor_unhealthy", row["abort_reason"])
        self.assertEqual(row["blood_loss_ml"], 0.0)

    def test_no_case_that_did_not_bleed_reports_a_loss(self):
        for name in ("nominal", "adhesion_6x", "unplanned_structure", "force_sensor_fault",
                     "calibration_lost", "adhesion_plus_fault"):
            with self.subTest(scenario=name):
                row = run_scenario("general_lap_chole", self.scenario(name))
                self.assertEqual(row["blood_loss_ml"], 0.0)

    def test_a_bleeding_case_does_not_leave_the_vessel_open(self):
        """The case stops, and the pack's hemostasis instrument closes what it opened."""
        row = run_scenario("general_lap_chole", self.scenario("vessel_bleed"))
        self.assertTrue(row["bleeding_controlled"])
        self.assertEqual(row["hemostasis_instrument"], "hook_mono_5")
        self.assertAlmostEqual(row["loss_at_control_ml"], row["blood_loss_ml"], places=3)
        # controlling the bleeding does not un-abort the case or permit closure
        self.assertEqual(row["status"], "aborted")
        self.assertFalse(row["closure_permitted"])

    def test_a_pack_with_nothing_to_control_bleeding_says_so(self):
        """Open hernia carries no energy instrument, so it cannot claim control."""
        row = run_scenario("general_open_hernia", self.scenario("vessel_bleed"))
        self.assertEqual(row["status"], "aborted")
        self.assertGreater(row["blood_loss_ml"], 0.0)
        self.assertFalse(row["bleeding_controlled"])
        self.assertEqual(row["hemostasis_instrument"], "")

    def test_a_case_that_never_bleeds_never_reports_control(self):
        row = run_scenario("general_lap_chole", self.scenario("nominal"))
        self.assertFalse(row["bleeding_controlled"])
        self.assertEqual(row["loss_at_control_ml"], 0.0)

    # --------------------------------------------------------------- recovery
    def test_a_resolved_case_resumes_and_keeps_the_stop_on_the_record(self):
        row = run_scenario("general_lap_chole", self.scenario("vessel_bleed_recovered"))
        self.assertEqual(row["status"], "completed")
        self.assertTrue(row["resumed"])
        self.assertTrue(row["closure_permitted"])
        # the stop is still there, with what was open at that moment
        self.assertEqual(len(row["interruptions"]), 1)
        stop = row["interruptions"][0]
        self.assertIn("projected_blood_loss_above_limit", stop["reasons"])
        self.assertTrue(stop["open_vessels"])
        self.assertGreater(stop["blood_loss_ml"], 0.0)
        self.assertTrue(stop["on_field"])
        # and the action that resolved it is on the record with who did it
        self.assertEqual(len(row["recoveries"]), 1)
        action = row["recoveries"][0]
        self.assertEqual(action["action"], "control_bleeding")
        self.assertEqual(action["operator"], "sim-surgeon-01")
        self.assertTrue(action["credential"])
        self.assertEqual(action["open_vessels"], [])
        self.assertAlmostEqual(action["blood_loss_ml"], row["loss_at_control_ml"], places=3)

    def test_a_case_that_cannot_be_resolved_says_why(self):
        row = run_scenario("general_lap_chole", self.scenario("sensor_fault_recovering"))
        self.assertEqual(row["status"], "aborted")
        self.assertFalse(row["resumed"])
        self.assertTrue(row["recovery_refused"])
        self.assertTrue(any("sensor_unhealthy" in reason for reason in row["recovery_refused"]))
        self.assertEqual(len(row["recoveries"]), 0)

    def test_a_case_with_no_operator_recovers_nothing_and_refuses_nothing(self):
        """No recovery-capable operator on the console is not a refusal - it is nobody acting."""
        row = run_scenario("general_lap_chole", self.scenario("vessel_bleed"))
        self.assertFalse(row["resumed"])
        self.assertEqual(row["recoveries"], [])
        self.assertEqual(row["recovery_refused"], [])
        self.assertEqual(len(row["interruptions"]), 1)

    def test_a_pack_with_nothing_to_close_the_vessel_refuses_to_resume(self):
        row = run_scenario("general_open_hernia", self.scenario("vessel_bleed_recovered"))
        self.assertEqual(row["status"], "aborted")
        self.assertFalse(row["resumed"])
        self.assertTrue(row["recovery_refused"])
        self.assertFalse(row["bleeding_controlled"])

    def test_the_loss_cap_comes_from_the_pack(self):
        row = run_scenario("general_lap_chole", self.scenario("vessel_bleed"))
        self.assertGreater(row["blood_loss_cap_ml"], 0.0)

    def test_an_aborted_case_cannot_be_closed_and_says_what_is_inside(self):
        """The count step never runs when a case aborts, so the report has to carry
        the instrument ledger itself: what was on the field and what was driving."""
        for name in ("adhesion_6x", "unplanned_structure", "force_sensor_fault",
                     "calibration_lost", "adhesion_plus_fault", "vessel_bleed",
                     "vessel_bleed_sensor_fault"):
            with self.subTest(scenario=name):
                row = run_scenario("general_lap_chole", self.scenario(name))
                self.assertEqual(row["status"], "aborted")
                self.assertFalse(row["closure_permitted"])
                self.assertTrue(row["instruments_on_field_at_abort"])
                self.assertTrue(row["active_instrument_at_abort"])

    def test_a_completed_case_permits_closure(self):
        row = run_scenario("general_lap_chole", self.scenario("nominal"))
        self.assertEqual(row["status"], "completed")
        self.assertTrue(row["closure_permitted"])
        self.assertEqual(row["instruments_on_field_at_abort"], [])


if __name__ == "__main__":
    unittest.main()

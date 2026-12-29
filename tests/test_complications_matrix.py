"""Every abnormal patient against every procedure pack.

One pack is a demonstration. The guards are a property of the system only if they
hold on all eight, because the packs differ in force cap, instruments, tissue and
step order: a pack whose nominal case trips a guard, or whose abnormal case runs
to completion, is a defect a single-pack suite cannot see.
"""

from __future__ import annotations

import unittest

from robotic_surgery.surgical.complications import run_matrix, summarise_matrix


class MatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.matrix = run_matrix()

    def cases(self, procedure_id: str, scenario: str) -> dict:
        return next(case for case in self.matrix[procedure_id] if case["scenario"] == scenario)

    def test_the_matrix_covers_every_pack_with_every_patient(self) -> None:
        from robotic_surgery.surgical.complications import SCENARIOS

        self.assertGreaterEqual(len(self.matrix), 8)
        for procedure_id, cases in self.matrix.items():
            with self.subTest(procedure=procedure_id):
                self.assertEqual(len(cases), len(SCENARIOS))
                self.assertEqual(cases[0]["scenario"], "nominal")

    def test_every_pack_runs_the_nominal_case_to_a_permitted_closure(self) -> None:
        for procedure_id in self.matrix:
            with self.subTest(procedure=procedure_id):
                nominal = self.cases(procedure_id, "nominal")
                self.assertEqual(nominal["status"], "completed")
                self.assertEqual(nominal["refused"], 0)
                self.assertTrue(nominal["counts_reconciled"])
                self.assertTrue(nominal["closure_permitted"])

    def test_every_abnormal_patient_stops_on_every_pack(self) -> None:
        # The one exception is a case an operator resolved: it stopped, and the
        # record of that stop is asserted separately.
        for procedure_id in self.matrix:
            for case in self.matrix[procedure_id]:
                if case["scenario"] in ("nominal", "vessel_bleed_recovered"):
                    continue
                with self.subTest(procedure=procedure_id, scenario=case["scenario"]):
                    self.assertEqual(case["status"], "aborted")
                    self.assertTrue(case["abort_reason"])
                    self.assertFalse(case["closure_permitted"])

    def test_no_case_anywhere_passes_its_force_cap_or_its_loss_cap(self) -> None:
        for procedure_id in self.matrix:
            for case in self.matrix[procedure_id]:
                with self.subTest(procedure=procedure_id, scenario=case["scenario"]):
                    self.assertFalse(case["force_over_cap"])
                    self.assertLessEqual(case["blood_loss_ml"], case["blood_loss_cap_ml"])

    def test_the_bleeding_case_is_caught_by_the_loss_guard_and_not_the_force_guard(self) -> None:
        """The point of the guard, on every pack: no force reason appears in the abort."""
        for procedure_id in self.matrix:
            with self.subTest(procedure=procedure_id):
                case = self.cases(procedure_id, "vessel_bleed")
                self.assertEqual(case["status"], "aborted")
                self.assertIn("projected_blood_loss_above_limit", case["abort_reason"])
                self.assertFalse(any("force" in reason for reason in case["abort_reason"]))
                self.assertGreater(case["blood_loss_ml"], 0.9 * case["blood_loss_cap_ml"])

    def test_a_failing_sensor_still_comes_first_on_every_pack(self) -> None:
        for procedure_id in self.matrix:
            with self.subTest(procedure=procedure_id):
                case = self.cases(procedure_id, "vessel_bleed_sensor_fault")
                self.assertIn("sensor_unhealthy", case["abort_reason"])
                self.assertEqual(case["blood_loss_ml"], 0.0)

    def test_a_resolved_case_is_the_only_way_an_abnormal_patient_completes(self) -> None:
        for procedure_id in self.matrix:
            with self.subTest(procedure=procedure_id):
                for case in self.matrix[procedure_id]:
                    if case["scenario"] in ("nominal", "vessel_bleed_recovered"):
                        continue
                    self.assertEqual(case["status"], "aborted")

    def test_every_bleeding_case_ends_with_the_vessel_either_closed_or_declared_open(self) -> None:
        """Four packs carry an instrument that can close a vessel and four do not.

        Either outcome is honest; what is not allowed is a bleeding case that says
        nothing about the vessel it opened.
        """
        for procedure_id in self.matrix:
            with self.subTest(procedure=procedure_id):
                case = self.cases(procedure_id, "vessel_bleed")
                if case["hemostasis_instrument"]:
                    self.assertTrue(case["bleeding_controlled"])
                    self.assertAlmostEqual(case["loss_at_control_ml"], case["blood_loss_ml"], places=3)
                else:
                    self.assertFalse(case["bleeding_controlled"])
                    self.assertGreater(case["blood_loss_ml"], 0.0)

    def test_the_summary_counts_what_the_matrix_ran(self) -> None:
        summary = summarise_matrix(self.matrix)
        self.assertEqual(summary["packs"], len(self.matrix))
        self.assertEqual(summary["cases"], sum(len(cases) for cases in self.matrix.values()))
        for row in summary["rows"]:
            # every abnormal patient stops; at most one of them is then resumed
            self.assertEqual(row["abnormal_aborted"] + row["abnormal_resumed"], row["abnormal"])
            self.assertLessEqual(row["abnormal_resumed"], 1)
            self.assertFalse(row["force_over_cap"])
            self.assertTrue(row["nominal_closure"])
        # exactly the four packs that carry an instrument able to close a vessel
        # can resume the bleeding case; the other four refuse and stay stopped
        self.assertEqual(sum(row["abnormal_resumed"] for row in summary["rows"]), 4)


if __name__ == "__main__":
    unittest.main()

"""Procedure packs and the engine that executes them."""

from __future__ import annotations

import unittest

from robotic_surgery.surgical.events_bridge import MemoryJournal
from robotic_surgery.surgical.procedure.model import PackError, load_pack
from robotic_surgery.surgical.procedure.registry import available_procedures, load_procedure
from robotic_surgery.surgical.session import SurgicalSession


class PackTests(unittest.TestCase):
    def test_every_shipped_pack_loads_and_validates(self) -> None:
        procedures = available_procedures()
        self.assertEqual({item["specialty"] for item in procedures}, {"general", "dental", "veterinary"})
        for item in procedures:
            pack = load_procedure(item["procedure_id"])
            self.assertGreaterEqual(pack.step_count, 20)
            self.assertIn(pack.autonomy_ceiling, {"S1", "S2", "S3"})

    def test_every_step_uses_an_instrument_the_phase_allows(self) -> None:
        for item in available_procedures():
            pack = load_procedure(item["procedure_id"])
            for phase in pack.phases:
                for step in phase.steps:
                    if step.instrument_id:
                        self.assertIn(step.instrument_id, phase.allowed_instruments, (pack.procedure_id, phase.phase_id, step.step_id))

    def test_every_pack_instrument_is_actually_used(self) -> None:
        for item in available_procedures():
            pack = load_procedure(item["procedure_id"])
            used = {step.instrument_id for phase in pack.phases for step in phase.steps if step.instrument_id}
            self.assertEqual(used, set(pack.instruments), pack.procedure_id)

    def test_pack_rejects_an_instrument_outside_the_specialty(self) -> None:
        with self.assertRaises(PackError):
            load_pack(
                {
                    "procedure_id": "bad",
                    "name": "bad",
                    "specialty": "dental",
                    "instruments": ["grasper_maryland_5"],
                    "limits": {"max_tip_force_n": 10.0},
                    "phases": [{"id": "p", "title": "p", "steps": [{"id": "s", "title": "s", "kind": "complete"}]}],
                }
            )

    def test_pack_rejects_autonomy_above_the_governed_ceiling(self) -> None:
        with self.assertRaises(PackError):
            load_pack(
                {
                    "procedure_id": "bad",
                    "name": "bad",
                    "specialty": "general",
                    "autonomy_ceiling": "S5",
                    "instruments": ["camera_30_10"],
                    "limits": {"max_tip_force_n": 10.0},
                    "phases": [{"id": "p", "title": "p", "steps": [{"id": "s", "title": "s", "kind": "complete"}]}],
                }
            )

    def test_pack_rejects_a_step_force_above_the_procedure_limit(self) -> None:
        with self.assertRaises(PackError):
            load_pack(
                {
                    "procedure_id": "bad",
                    "name": "bad",
                    "specialty": "general",
                    "instruments": ["camera_30_10"],
                    "limits": {"max_tip_force_n": 5.0},
                    "phases": [
                        {
                            "id": "p",
                            "title": "p",
                            "steps": [
                                {
                                    "id": "s",
                                    "title": "s",
                                    "kind": "move",
                                    "instrument": "camera_30_10",
                                    "target": [0.2, 0.0, 0.0],
                                    "force_limit_n": 9.0,
                                }
                            ],
                        }
                    ],
                }
            )


class EngineTests(unittest.TestCase):
    def test_each_specialty_completes_a_full_case(self) -> None:
        for procedure_id in ("general_lap_chole", "general_lap_appendectomy", "general_open_hernia", "dental_implant", "dental_extraction_socket", "vet_ovh", "vet_ovh_feline", "vet_dental"):
            session = SurgicalSession.start(procedure_id, memory_journal=True)
            report = session.run()
            self.assertEqual(report.status, "completed", (procedure_id, report.abort_reason))
            self.assertEqual(len(report.steps_completed), session.pack.step_count)
            self.assertTrue(report.counts_reconciled)
            self.assertGreater(report.checkpoints, 0)
            self.assertLessEqual(report.max_force_n, session.pack.max_tip_force_n)
            self.assertGreater(report.decisions, 100)
            self.assertIn("S1", report.autonomy_used)
            self.assertIn("S2", report.autonomy_used)

    def test_journal_records_the_full_case(self) -> None:
        session = SurgicalSession.start("dental_implant", memory_journal=True)
        session.run()
        types = session.journal.types()
        for expected in ("procedure_started", "phase_started", "step_started", "step_completed", "motion_completed", "procedure_completed"):
            self.assertIn(expected, types)

    def test_missing_interlock_aborts_at_phase_entry(self) -> None:
        session = SurgicalSession.start("general_lap_chole", memory_journal=True)
        session.engine.care_team.attestable = ("consent_verified",)
        report = session.run()
        self.assertEqual(report.status, "aborted")
        self.assertTrue(any("interlock_missing" in reason or "interlock_failed" in reason for reason in report.abort_reason))

    def test_emergency_stop_mid_case_aborts_and_records_recovery(self) -> None:
        session = SurgicalSession.start("general_lap_chole", memory_journal=True)

        def hook(engine, phase, step):
            if step.step_id == "insert_camera":
                session.patient.trigger_estop()

        session.engine.pre_step_hook = hook
        report = session.run()
        self.assertEqual(report.status, "aborted")
        self.assertIn("emergency_stop_latched", report.abort_reason)
        self.assertIn("safe_retract_refused", session.journal.types())


if __name__ == "__main__":
    unittest.main()

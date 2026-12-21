"""Fault injection, soak, and journal replay."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from robotic_surgery.surgical.session import SurgicalSession
from robotic_surgery.surgical.verification import replay_journal, run_fault_suite, run_soak


class FaultSuiteTests(unittest.TestCase):
    def test_every_injected_fault_stops_the_case(self) -> None:
        results = run_fault_suite()
        self.assertGreaterEqual(len(results), 12)
        failures = [item.to_dict() for item in results if not item.passed]
        self.assertEqual(failures, [])

    def test_fault_names_cover_the_hazard_set(self) -> None:
        names = {item.name for item in run_fault_suite()}
        for expected in ("emergency_stop", "sensor_dropout", "stale_heartbeat", "force_overshoot", "count_mismatch", "autonomy_escalation", "replayed_sequence"):
            self.assertIn(expected, names)


class SoakTests(unittest.TestCase):
    def test_short_soak_keeps_invariants(self) -> None:
        result = run_soak(0.5)
        self.assertTrue(result.passed, result.violations)
        self.assertGreater(result.commands, 100)
        self.assertLess(result.max_force_n, 12.0)
        self.assertLess(result.max_rcm_error_m, 1e-6)


class ReplayTests(unittest.TestCase):
    def test_journal_replays_with_an_intact_chain(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "case.jsonl"
            session = SurgicalSession.start("dental_implant", journal_path=path, case_id="replay-test")
            report = session.run()
            self.assertEqual(report.status, "completed")
            replay = replay_journal(path)
            self.assertTrue(replay.integrity)
            self.assertTrue(replay.procedure_completed)
            self.assertEqual(replay.phases, ["preop", "registration", "osteotomy", "placement", "closure"])
            self.assertGreater(replay.events, 20)

    def test_tampering_breaks_the_chain(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "case.jsonl"
            session = SurgicalSession.start("dental_implant", journal_path=path, case_id="tamper")
            session.run()
            import json

            lines = path.read_text(encoding="utf-8").splitlines()
            record = json.loads(lines[3])
            record["payload"]["type"] = "tampered"
            lines[3] = json.dumps(record, sort_keys=True)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            replay = replay_journal(path)
            self.assertFalse(replay.integrity)


if __name__ == "__main__":
    unittest.main()

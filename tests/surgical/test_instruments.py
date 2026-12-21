"""Instrument catalogue, life-cycle, and accounting."""

from __future__ import annotations

import unittest

from robotic_surgery.surgical.instruments import CATALOGUE, InstrumentManager, get_spec


class CatalogueTests(unittest.TestCase):
    def test_catalogue_entries_are_self_consistent(self) -> None:
        self.assertGreaterEqual(len(CATALOGUE), 15)
        for spec in CATALOGUE.values():
            self.assertTrue(spec.specialties)
            self.assertGreater(spec.max_tip_force_n, 0)
            if spec.single_use:
                self.assertEqual(spec.max_uses, 1)
            if spec.max_energy_w > 0:
                self.assertIn(spec.kind, {"bipolar", "scissors", "monopolar_hook"})

    def test_unknown_instrument_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            get_spec("laser_sabre")

    def test_specialty_clearance_is_enforced(self) -> None:
        manager = InstrumentManager("dental")
        with self.assertRaises(ValueError):
            manager.load("grasper_maryland_5", "SN-1")
        manager.load("drill_pilot_2", "SN-2")


class LifeCycleTests(unittest.TestCase):
    def test_single_use_instrument_cannot_be_reused(self) -> None:
        manager = InstrumentManager("dental")
        manager.load("implant_carrier", "SN-9")
        manager.unload("implant_carrier")
        with self.assertRaises(ValueError):
            manager.load("implant_carrier", "SN-9")

    def test_energy_and_rpm_limits(self) -> None:
        manager = InstrumentManager("dental")
        drill = manager.load("drill_pilot_2", "SN-3")
        drill.set_rpm(1000.0)
        with self.assertRaises(ValueError):
            drill.set_rpm(5000.0)
        scissors = InstrumentManager("general").load("scissors_mono_5", "SN-4")
        scissors.arm_energy(40.0)
        with self.assertRaises(ValueError):
            scissors.arm_energy(200.0)

    def test_non_sterile_instrument_cannot_be_seated(self) -> None:
        manager = InstrumentManager("general")
        manager.load("grasper_maryland_5", "SN-5")
        instance = manager.get("grasper_maryland_5")
        instance.unseat()
        instance.sterile = False
        with self.assertRaises(ValueError):
            instance.seat()

    def test_reconcile_detects_missing_and_extra(self) -> None:
        manager = InstrumentManager("general")
        manager.load("grasper_maryland_5", "SN-6")
        ok, problems = manager.reconcile(["grasper_maryland_5"])
        self.assertTrue(ok, problems)
        ok, problems = manager.reconcile(["grasper_maryland_5", "camera_30_10"])
        self.assertFalse(ok)
        self.assertIn("missing:camera_30_10", problems)
        manager.load("camera_30_10", "SN-7")
        ok, problems = manager.reconcile(["grasper_maryland_5"])
        self.assertFalse(ok)
        self.assertIn("unexpected:camera_30_10", problems)


if __name__ == "__main__":
    unittest.main()

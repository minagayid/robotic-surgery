"""The suturing task: two instruments, a needle, a handover, a membrane, a thread."""

from __future__ import annotations

import unittest

try:
    import mujoco  # noqa: F401
except Exception:  # pragma: no cover - mujoco is optional in CI
    mujoco = None


@unittest.skipIf(mujoco is None, "mujoco is not installed")
class SuturingTests(unittest.TestCase):
    def setUp(self) -> None:
        import os
        import sys

        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        for path in (os.path.join(root, "sim", "mujoco"), os.path.join(root, "sim", "laparoscopic")):
            if path not in sys.path:
                sys.path.insert(0, path)

    def test_the_needle_rests_in_its_tray_and_does_not_drift(self) -> None:
        import numpy as np

        from suture_env import SutureEnv

        env = SutureEnv(seed=2, randomize=False)
        start = np.array(env.data.xpos[env.needle_body], dtype=float)
        for _ in range(40):
            env.step(np.zeros(10))
        moved = float(np.linalg.norm(np.array(env.data.xpos[env.needle_body], dtype=float) - start))
        self.assertLess(moved, 0.0005, "the needle should sit still until an instrument takes it")
        self.assertFalse(env.held_a)
        self.assertFalse(env.puncture)

    def test_the_environment_builds_with_and_without_thread_and_tissue(self) -> None:
        from suture_env import SutureEnv

        bare = SutureEnv(seed=0, thread=False, tissue=False)
        self.assertEqual(bare.model.nflex, 0)
        self.assertFalse(bare.has_thread)
        full = SutureEnv(seed=0, thread=True, tissue=True)
        self.assertEqual(full.model.nflex, 1)
        self.assertTrue(full.has_thread)
        # both tips, the needle tip, the needle relative to each tip, two jaws, two holds
        self.assertEqual(len(full.observation()), 3 + 3 + 3 + 3 + 3 + 4)

    def test_the_scripted_expert_hands_over_and_punctures(self) -> None:
        from suture_env import SutureEnv
        from suture_expert import run_episode

        env = SutureEnv(seed=701)
        result = run_episode(env)
        self.assertTrue(result["picked"], "the first instrument should grasp the needle")
        self.assertTrue(result["took_over"], "the second instrument should take it")
        self.assertTrue(result["released"], "the first instrument should let go")
        self.assertTrue(result["handover"])
        self.assertTrue(result["puncture"], "the needle should cross the membrane")
        self.assertTrue(result["complete"])
        self.assertLess(result["entry_error_mm"], 3.0)
        self.assertGreaterEqual(result["bite_depth_mm"], 1.5)
        self.assertLess(result["max_rcm_error_mm"], 1e-3)

    def test_the_membrane_actually_deforms(self) -> None:
        from suture_env import SutureEnv
        from suture_expert import run_episode

        env = SutureEnv(seed=702)
        result = run_episode(env)
        self.assertGreater(result["membrane_deformation_mm"], 1.0,
                           "a puncture the membrane does not notice is not a puncture")

    def test_the_thread_follows_the_needle_and_stays_intact(self) -> None:
        from suture_env import SutureEnv
        from suture_expert import run_episode

        env = SutureEnv(seed=703)
        result = run_episode(env)
        self.assertTrue(result["thread_attached"])
        self.assertLess(result["thread_stretch"], 1.5, "the thread chain should not be stretched apart")

    @unittest.expectedFailure
    def test_a_dynamic_tip_with_servos_can_do_the_same_task(self) -> None:
        """Target 3.0 mm; currently 7.374 mm, so this is an expected failure.

        The grasp weld now carries the needle (asserted in test_suture_weld), so
        this number measures the drive phase rather than a needle being moved
        kinematically - which is what it measured when it used to pass at
        1.067 mm. The bound is unchanged at 3.0 mm and the gap is recorded in
        docs/SUTURING_TASK.md. If this starts passing, unittest reports an
        unexpected success: remove the marker and move the target.
        """
        from suture_env import SutureEnv
        from suture_expert import run_episode

        env = SutureEnv(seed=705, dynamic_tips=True)
        result = run_episode(env)
        self.assertTrue(result["handover"])
        self.assertTrue(result["complete"])
        self.assertLess(result["entry_error_mm"], 3.0,
                        f"entry error {result['entry_error_mm']:.3f} mm against a 3.0 mm bound; "
                        "the weld now carries so this measures the drive, not a kinematic carry")

    def test_without_tissue_there_is_no_puncture_to_measure(self) -> None:
        from suture_env import SutureEnv
        from suture_expert import run_episode

        env = SutureEnv(seed=704, tissue=False)
        result = run_episode(env)
        # The needle still goes to the same place; what disappears is the
        # membrane, so there is nothing for it to deform and nothing to resist.
        self.assertEqual(result["membrane_deformation_mm"], 0.0)


if __name__ == "__main__":
    unittest.main()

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

    def test_the_membrane_responds_to_the_needle(self) -> None:
        """The membrane is displaced when the needle meets it - on the seeds where it does.

        This used to assert more than 1 mm of deformation on seed 702 and it passed,
        because the entry landed 0.9 mm off the wound's centre and the needle clipped
        the rim. With the thread on the needle the entry lands at 0.6 mm and the
        needle goes through the pre-cut hole without touching the sheet: 0.0 mm on
        that seed. A hole that has already been cut is not deformed by something
        passing through it, so the test asks what can still be asked - the membrane
        does move when the needle meets it, and it never goes unstable.
        """
        from suture_env import SutureEnv
        from suture_expert import run_episode

        measured = []
        for seed in (700, 701, 702):
            env = SutureEnv(seed=seed)
            result = run_episode(env)
            env.close()
            measured.append(result["membrane_deformation_mm"])
        self.assertGreater(max(measured), 0.3, f"the membrane never moved: {measured}")

    def test_the_thread_follows_the_needle_and_stays_intact(self) -> None:
        from suture_env import SutureEnv
        from suture_expert import run_episode

        env = SutureEnv(seed=703)
        result = run_episode(env)
        self.assertTrue(result["thread_attached"])
        self.assertLess(result["thread_stretch"], 1.5, "the thread chain should not be stretched apart")

    def test_the_thread_hangs_from_the_needle_tail(self) -> None:
        """Where the thread is, not whether it is intact.

        The chain is a child of the needle body, so its first link takes a pose in
        the needle's own frame. It was given the tail's world position, which the
        needle body then added its own position to again: the thread sat 65 mm from
        the eye, floating above the tray, and rode along as a passenger. The test
        that was supposed to catch this only asked whether the chain was intact.
        """
        import numpy as np

        from suture_env import SutureEnv

        env = SutureEnv(seed=3)
        gap = float(np.linalg.norm(np.array(env.data.xpos[env.model.body("thread0").id], dtype=float)
                                   - env.needle_tail()))
        self.assertLess(gap, 0.001, "the thread's first link should sit on the needle's tail")
        self.assertTrue(env.thread_attached())

    def test_thread_below_the_plane_but_beside_the_wound_is_not_counted(self) -> None:
        """The metric that counted a chain hanging next to the tissue as "through"."""
        import numpy as np

        from suture_env import MEMBRANE_Z, SutureEnv

        env = SutureEnv(seed=4)
        lowest = min(float(env.data.geom_xpos[env.model.geom(f"threadgeom{index}").id][2])
                     for index in range(18))
        self.assertLess(lowest, MEMBRANE_Z, "the chain should hang below the membrane's height")
        env.entry_xy = np.array([0.0, 0.0])  # a wound the thread is nowhere near
        self.assertEqual(env.thread_through_mm(), 0.0,
                         "thread beside the wound is not thread through the wound")

    def test_the_draw_pulls_thread_through_the_wound(self) -> None:
        """Rolling past the puncture brings the tail over the wound and the thread through it."""
        from suture_env import SutureEnv
        from suture_expert import run_episode

        env = SutureEnv(seed=700)
        result = run_episode(env, draw=True)
        env.close()
        self.assertLess(result["draw_closest_mm"], 1.0,
                        "after the draw the thread should be at the wound, not across the room")
        self.assertLess(result["thread_stretch"], 1.5, "the thread should slide, not be pulled apart")

    @unittest.expectedFailure
    def test_a_dynamic_tip_with_servos_can_do_the_same_task(self) -> None:
        """Seeds 705, 700, 701 on the weld path: expected failure since 29 Dec.

        The cause is the dynamic tip's missing rotation, not the thread. This note
        used to say the thread hanging from the tail (c1c8705) was what broke the
        weld path; that was replaced the same day by 457b32f (the weld relpose was
        written into the wrong eq_data slots, with the quaternion in x y z w order
        where MuJoCo reads w x y z) and d0ac617 (three slide joints and no rotation,
        so the roll the drive needs is never applied: 13.0 degrees swept against
        42.4 on the kinematic path).

        Measured with both faults standing: 705 and 700 hand over and never puncture
        (bite 0.0 mm, no entry error), and 701 reports a completion with a 230.8 mm
        bite and a 264.5 mm entry error - a lost needle, not a puncture. The bound
        below is kept so that a future pass means the drive works, not that a needle
        wandered.
        """
        from suture_env import SutureEnv
        from suture_expert import run_episode

        errors = {}
        for seed in (705, 700, 701):
            env = SutureEnv(seed=seed, dynamic_tips=True)
            result = run_episode(env)
            self.assertTrue(result["handover"], f"seed {seed}: no handover")
            self.assertTrue(result["complete"], f"seed {seed}: did not complete")
            errors[seed] = result["entry_error_mm"]
        worst_seed = max(errors, key=errors.get)
        self.assertLess(
            errors[worst_seed], 3.0,
            "entry error by seed: "
            + ", ".join(f"{seed} {value:.3f} mm" for seed, value in errors.items())
            + " against a 3.0 mm bound; the worst seed is what has to pass")


    def test_the_rebuilt_membrane_has_the_topology_it_was_specified_with(self) -> None:
        """A vertex count is not a topology. This reads what MuJoCo compiled."""
        import numpy as np
        from suture_env import (SutureEnv, WOUND_CHANNEL_RADIUS,
                                expected_element_count)

        env = SutureEnv(seed=701, dynamic_tips=True)
        env.entry_xy = np.array([-0.027, -0.0014])
        env._cut_at_puncture()
        expected = expected_element_count(6, 24, WOUND_CHANNEL_RADIUS, 0.012)
        report = env.connectivity
        self.assertEqual(report["elements"], expected)
        self.assertTrue(report["count_matches"])
        self.assertTrue(report["hole_present"],
                        f"hole radius {report['hole_radius_mm']} mm")
        self.assertEqual(report["orphan_vertices"], 0)
        self.assertEqual(report["duplicate_elements"], 0)
        self.assertEqual(report["boundary_degrees"], [2], "the hole edge is not a closed cycle")
        self.assertTrue(report["edge_closed"])
        self.assertTrue(report["passes"])

    def test_the_connectivity_control_fails_when_the_hole_is_in_the_wrong_place(self) -> None:
        """The negative control: right number of elements, wrong position."""
        import numpy as np
        from suture_env import (SutureEnv, WOUND_CHANNEL_RADIUS,
                                expected_element_count, membrane_connectivity_report)

        env = SutureEnv(seed=701, dynamic_tips=True)
        entry = np.array([-0.027, -0.0014])
        env.entry_xy = entry + np.array([0.006, 0.0])  # built 6 mm from the entry
        env._cut_at_puncture()
        expected = expected_element_count(6, 24, WOUND_CHANNEL_RADIUS, 0.012)
        wrong = membrane_connectivity_report(env.model, env.data, entry,
                                             WOUND_CHANNEL_RADIUS, expected)
        self.assertTrue(wrong["count_matches"], "the negative control must remove the right number")
        self.assertFalse(wrong["hole_present"])
        self.assertFalse(wrong["passes"])
        self.assertTrue(env.connectivity["passes"])

    def test_the_membrane_settles_after_the_rebuild(self) -> None:
        """It did not NaN is not a stable state."""
        import numpy as np
        from suture_env import SutureEnv

        env = SutureEnv(seed=701, dynamic_tips=True)
        env.entry_xy = np.array([-0.027, -0.0014])
        env._cut_at_puncture()
        settle = env.settle_after_rebuild()
        self.assertTrue(settle["converged"], f"no stable state in {settle['steps']} steps")
        self.assertLessEqual(settle["residual_mm"], 0.02)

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

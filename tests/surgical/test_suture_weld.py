"""The needle must actually be held: the grasp weld has to be active.

The first version of the dynamic-tip path wrote the weld's relative pose into
the wrong slots of `eq_data` and never turned the constraint on, so the needle
was carried by the kinematic fallback in `_carry_needle` while the episode
still reported a completed task. A needle that follows the tip proves nothing
on its own; this asserts the constraint itself.
"""

import os
import sys
import unittest

import numpy as np

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (_ROOT, os.path.join(_ROOT, "sim", "mujoco")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# mujoco is the optional `sim` extra and is deliberately not a core dependency.
# It has to be guarded here rather than left to the module that needs it:
# `sim/mujoco/suture_env.py` imports mujoco at its own top level, so an unguarded
# import fails at collection time and takes the whole file down as an error
# instead of a skip. The anatomy file works the other way round only because
# scikit-image and nibabel are imported inside the functions that use them; move
# either of those to a module top level and the same thing happens there.
try:
    import mujoco  # noqa: F401
except Exception:  # pragma: no cover - mujoco is optional
    mujoco = None

if mujoco is not None:
    from sim.mujoco import suture_expert
    from sim.mujoco.suture_env import SutureEnv


@unittest.skipIf(mujoco is None,
                 "mujoco is not installed; the weld tests run the physics "
                 "(pip install -e .[sim])")
class WeldTests(unittest.TestCase):
    def _carry_trace(self, env):
        """Run the pick and lift, recording the weld state at every step."""
        active, gaps = [], []
        update = env._update_grasps

        def traced_update():
            update()
            if env.held_a:
                active.append(int(env.data.eq_active[env.graspA]))
                # the site the instrument actually holds, not the needle centre:
                # A takes the tail, 8 mm off the centre, so centre-to-tip says
                # nothing about whether the weld is holding
                tip = np.array(env.data.xpos[env.model.body("tipA").id], dtype=float)
                gaps.append(float(np.linalg.norm(np.array(env.grasp_site(0)) - tip)))

        env._update_grasps = traced_update
        try:
            needle = np.array(env.data.xpos[env.needle_body], dtype=float)
            suture_expert._move(env, 0, suture_expert._tail_site(needle, 0.0), steps=3)
            env.jaw_a = 0.0
            env.settle(3)
            suture_expert._move(env, 0, np.array(env.tip_a) + np.array([0.0, 0.0, 0.020]),
                                steps=6)
        finally:
            env._update_grasps = update
        return active, gaps

    def test_grasp_weld_is_active_while_the_needle_is_carried(self) -> None:
        env = SutureEnv(seed=700, dynamic_tips=True)
        env.reset()
        active, gaps = self._carry_trace(env)
        self.assertTrue(env.held_a, "the first instrument never took the needle")
        self.assertTrue(active, "no steps were recorded with the needle held")
        self.assertTrue(all(a == 1 for a in active),
                        f"grasp weld inactive during the carry: eq_active={active[:5]}...")
        # The weld freezes whatever offset the site had when the jaw closed, so a
        # tight bound here would measure the approach, not the constraint. The
        # approach convergence is the open item in docs/SUTURING_TASK.md.
        self.assertLess(max(gaps), 0.020,
                        f"grasp site left the tip by {max(gaps) * 1000:.1f} mm")

    @unittest.expectedFailure
    def test_handover_completes_with_the_weld_carrying(self) -> None:
        """Expected failure since 29 Dec: the dynamic tip cannot roll the needle.

        This note used to blame the thread, which began hanging from the needle's
        tail in c1c8705. That attribution was replaced the same day: the weld path
        does not fail because 1.44 g of thread steers the needle, it fails because
        the tip has no rotational degree of freedom. Two later measurements
        supersede it, and they are the ones to read:

        - 457b32f: MuJoCo's weld was never broken. The relative pose was being
          written into eq_data[0:3] instead of [3:6], and the quaternion as x y z w
          where MuJoCo reads w x y z. Corrected, the weld holds - a 1.2 g body
          1.0 m from the tool settles at 0.0500 m - and the path still does not
          puncture.
        - d0ac617: the dynamic tip is three slide joints with three position
          servos, and `_place_tips` writes only ctrl[0:3] and ctrl[3:6], so the
          roll the drive depends on is never applied to it. Measured on seed 700:
          13.0 degrees swept on this path against 42.4 on the kinematic one.

        What is measured on this path with both faults standing: seeds 700 and 705
        hand the needle over and never puncture it (bite 0.0 mm, no entry error),
        and seed 701 reports a completion that is not one (bite 230.8 mm, entry
        error 264.5 mm). The kinematic path is unaffected: 10 of 10 complete,
        0.614 mm mean entry error. The entry bound below is deliberate - it is what
        a real fix has to clear, so a future pass cannot be a needle that wandered
        to a large bite.
        """

        for seed in (700, 701):
            env = SutureEnv(seed=seed, dynamic_tips=True)
            result = suture_expert.run_episode(env)
            self.assertTrue(result["handover"],
                            f"seed {seed}: the second instrument never took the needle")
            self.assertTrue(result["complete"], f"seed {seed}: the episode did not complete")
            self.assertIsNotNone(result["entry_error_mm"], f"seed {seed}: no entry measured")
            self.assertLess(result["entry_error_mm"], 3.0,
                            f"seed {seed}: entry error {result['entry_error_mm']:.3f} mm")


if __name__ == "__main__":
    unittest.main()

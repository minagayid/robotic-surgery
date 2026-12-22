"""The MuJoCo port: same interface, same task, its own honest limits."""

from __future__ import annotations

import unittest

try:
    import mujoco  # noqa: F401
except Exception:  # pragma: no cover - mujoco is optional in CI
    mujoco = None


@unittest.skipIf(mujoco is None, "mujoco is not installed")
class MuJoCoPortTests(unittest.TestCase):
    def setUp(self) -> None:
        import os
        import sys

        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        for path in (os.path.join(root, "sim", "mujoco"), os.path.join(root, "sim", "laparoscopic")):
            if path not in sys.path:
                sys.path.insert(0, path)

    def test_observation_and_action_shapes_match_the_pybullet_environment(self) -> None:
        from mj_env import MJTransferEnv

        env = MJTransferEnv(seed=1, randomize=False)
        obs = env.reset()
        self.assertEqual(obs.shape, (11,))
        next_obs, _, _, info = env.step([0.0, 0.0, -0.5, 0.0])
        self.assertEqual(next_obs.shape, (11,))
        self.assertIn("success", info)

    def test_the_tracked_point_is_the_tool_tip_not_the_shaft_root(self) -> None:
        """The port's tip must sit where PyBullet's does, 129 mm past the shaft root.

        It did not until 2026-12-22: the port tracked the insertion joint, so
        every observation was 0.129 m away in z and a policy trained in PyBullet
        scored 0 of 40 here. See docs/MUJOCO_PORT.md.
        """
        from env import SHAFT_TO_TIP, TROCAR_HEIGHT
        from mj_env import MJTransferEnv

        env = MJTransferEnv(seed=1, randomize=False)
        obs = env.reset()
        expected_z = TROCAR_HEIGHT - (0.10 + SHAFT_TO_TIP)
        self.assertAlmostEqual(obs[2], expected_z, places=9)
        env.close()

    def test_the_observation_matches_pybullet_at_reset(self) -> None:
        """Same seed, same state: the two engines must report the same numbers.

        Not bit-identical: PyBullet lets the block settle on the pad for twenty
        physics steps, so it sinks a fraction of a millimetre into it, while the
        port places the block exactly. A millimetre of tolerance still catches
        the 129 mm offset this test exists for.
        """
        from env import TransferEnv
        from mj_env import MJTransferEnv

        for seed in (1, 2, 3):
            pb = TransferEnv(seed=seed, render=False, randomize=True)
            mj = MJTransferEnv(seed=seed, render=False, randomize=True)
            obs_pb = pb.reset()
            obs_mj = mj.reset()
            for i, (a, b) in enumerate(zip(obs_pb, obs_mj)):
                self.assertAlmostEqual(float(a), float(b), delta=1e-3,
                                       msg=f"seed {seed} observation component {i}")
            pb.close()
            mj.close()

    def test_the_expert_solves_it_and_the_rcm_holds(self) -> None:
        import expert

        from mj_env import MJTransferEnv

        env = MJTransferEnv(seed=7, randomize=True)
        result = expert.run_episode(env)
        env.close()
        self.assertTrue(result["success"], result)
        self.assertLess(result["max_rcm_error_mm"], 1e-6)

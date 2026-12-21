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

    def test_the_expert_solves_it_and_the_rcm_holds(self) -> None:
        import expert

        from mj_env import MJTransferEnv

        env = MJTransferEnv(seed=7, randomize=True)
        result = expert.run_episode(env)
        env.close()
        self.assertTrue(result["success"], result)
        self.assertLess(result["max_rcm_error_mm"], 1e-6)

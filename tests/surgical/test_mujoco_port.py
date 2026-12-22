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

    def _grasped(self, seed: int = 3):
        """Close the jaws around the block and return the environment."""
        import mujoco as mj

        from mj_env import MJTransferEnv

        env = MJTransferEnv(seed=seed, randomize=False)
        env.reset()
        env.tip = env.block_position().copy()
        env._place_tip()
        for _ in range(5):
            mj.mj_step(env.model, env.data)
        for i in range(8):
            env.jaw = max(0.0, 1.0 - (i + 1) / 8)
            env._update_grasp()
            for _ in range(4):
                env._place_tip()
                mj.mj_step(env.model, env.data)
        return env

    def test_the_grasp_is_a_constraint_that_can_be_lost(self) -> None:
        """The block follows a slow lift, drops when the jaws open, and is left behind by a fast one.

        Until 2026-12-23 the port teleported the block to a fixed offset from the
        tip on every substep: the grasp could not fail, and a policy trained here
        learned dynamics no other engine has. A compliant weld (scene.xml) holds
        it within a few millimetres at the speed the expert lifts, and lets go
        under a load the jaws could not carry. Both halves are pinned here, so a
        teleport creeping back in fails the second one.
        """
        import mujoco as mj

        env = self._grasped()
        z0 = float(env.block_position()[2])
        for _ in range(10):
            env.tip = env.tip + [0.0, 0.0, 0.002]
            env._place_tip()
            for _ in range(4):
                env._place_tip()
                mj.mj_step(env.model, env.data)
            env._update_grasp()
        lifted = 1000.0 * (float(env.block_position()[2]) - z0)
        self.assertTrue(env.held)
        self.assertGreater(lifted, 12.0)  # 20 mm commanded, a few mm of lag
        self.assertLess(lifted, 20.5)

        z1 = float(env.block_position()[2])
        env.jaw = 1.0
        env._update_grasp()
        for _ in range(60):
            env._place_tip()
            mj.mj_step(env.model, env.data)
        dropped = 1000.0 * (z1 - float(env.block_position()[2]))
        env.close()
        self.assertFalse(env.held)
        self.assertGreater(dropped, 10.0)

        env = self._grasped()
        z0 = float(env.block_position()[2])
        for _ in range(10):
            env.tip = env.tip + [0.0, 0.0, 0.010]
            env._place_tip()
            for _ in range(2):
                env._place_tip()
                mj.mj_step(env.model, env.data)
            env._update_grasp()
        carried = 1000.0 * (float(env.block_position()[2]) - z0)
        env.close()
        self.assertLess(carried, 5.0)  # a teleport would carry it all 100 mm

"""Tests for the laparoscopic transfer environment.

These skip when PyBullet is not installed, so the repository's CI (which
installs only the standard dependencies) keeps passing without it.
"""

from __future__ import annotations

import math
import os
import sys
import unittest

import numpy as np

SIM_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "sim", "laparoscopic")
sys.path.insert(0, SIM_DIR)

try:
    import pybullet  # noqa: F401
    HAVE_PYBULLET = True
except Exception:  # pragma: no cover - exercised only without pybullet
    HAVE_PYBULLET = False

import env as lap_env  # noqa: E402


class KinematicsTests(unittest.TestCase):
    def test_inverse_kinematics_round_trip(self):
        rng = np.random.default_rng(0)
        for _ in range(50):
            target = np.array([
                rng.uniform(-0.045, 0.045),
                rng.uniform(-0.045, 0.045),
                rng.uniform(0.005, 0.09),
            ])
            yaw, pitch, insertion = lap_env.tip_to_joints(target)
            reached = lap_env.joints_to_tip(yaw, pitch, insertion + lap_env.SHAFT_TO_TIP)
            clamped = lap_env._cone_clamp(target)
            self.assertLess(np.linalg.norm(reached - clamped), 1e-9)

    def test_tip_always_on_the_trocar_ray(self):
        """Every reachable tip keeps the shaft pointing at the trocar."""
        rng = np.random.default_rng(1)
        trocar = np.array([0.0, 0.0, lap_env.TROCAR_HEIGHT])
        for _ in range(50):
            target = np.array([rng.uniform(-0.06, 0.06), rng.uniform(-0.06, 0.06),
                               rng.uniform(0.0, 0.1)])
            yaw, pitch, insertion = lap_env.tip_to_joints(target)
            tip = lap_env.joints_to_tip(yaw, pitch, insertion + lap_env.SHAFT_TO_TIP)
            self.assertLess(abs(yaw), lap_env.YAW_LIMIT + 1e-9)
            self.assertLess(abs(pitch), lap_env.PITCH_LIMIT + 1e-9)
            distance = np.linalg.norm(tip - trocar)
            self.assertLessEqual(distance, lap_env.TIP_MAX + 1e-9)
            self.assertGreaterEqual(distance, lap_env.TIP_MIN - 1e-9)


@unittest.skipUnless(HAVE_PYBULLET, "pybullet is not installed")
class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.env = lap_env.TransferEnv(seed=3, render=False, randomize=False)

    def tearDown(self):
        self.env.close()

    def test_observation_shape_and_reset(self):
        obs = self.env.reset()
        self.assertEqual(obs.shape, (11,))
        self.assertTrue(np.all(np.isfinite(obs)))
        self.assertAlmostEqual(self.env.block_position()[2], lap_env.BLOCK_REST_Z, places=3)

    def test_rendering_works_without_a_gpu(self):
        frame = self.env.render_frame()
        self.assertEqual(frame.shape, (self.env.height, self.env.width, 3))
        self.assertGreater(frame.mean(), 10.0)

    def test_jaws_grasp_and_carry_the_block(self):
        env = self.env
        block = env.block_position()
        for _ in range(140):
            delta = np.array([block[0], block[1], block[2] + 0.0002]) - env.tip_position()
            action = np.clip(np.array([delta[0] / lap_env.ACTION_XY,
                                       delta[1] / lap_env.ACTION_XY,
                                       delta[2] / lap_env.ACTION_Z, 0.0]), -1, 1)
            env.step(action)
        for _ in range(14):
            env.step(np.array([0.0, 0.0, 0.0, -1.0]))
        self.assertTrue(env.held, "closing the jaws on the block should grasp it")
        start_z = env.block_position()[2]
        for _ in range(10):
            env.step(np.array([0.0, 0.0, 0.4, 0.0]))
        self.assertGreater(env.block_position()[2] - start_z, 0.005,
                           "the block should rise with the instrument")


if __name__ == "__main__":
    unittest.main()

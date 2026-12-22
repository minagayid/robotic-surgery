"""Tests for the laparoscopic policy's input layout and its saved artifacts.

The environment itself needs PyBullet, which the repository's CI does not
install; the layout and artifact tests do not.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

import numpy as np

SIM_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "sim", "laparoscopic")
sys.path.insert(0, SIM_DIR)

import policy  # noqa: E402

try:
    import pybullet  # noqa: F401
    HAVE_PYBULLET = True
except Exception:  # pragma: no cover - exercised only without pybullet
    HAVE_PYBULLET = False


class FeatureLayoutTests(unittest.TestCase):
    def test_state_layout_is_the_eleven_environment_numbers(self):
        obs = np.arange(11, dtype=float)
        prev = np.ones(4)
        self.assertEqual(policy.features(obs, prev, use_prev=False).shape, (11,))
        np.testing.assert_allclose(policy.features(obs, prev, use_prev=False), obs)

    def test_legacy_layout_appends_the_previous_action(self):
        obs = np.arange(11, dtype=float)
        prev = np.array([0.5, -0.5, 1.0, -1.0])
        out = policy.features(obs, prev, use_prev=True)
        self.assertEqual(out.shape, (policy.OBS_DIM,))
        np.testing.assert_allclose(out[11:], prev)

    def test_missing_previous_action_defaults_to_zero(self):
        out = policy.features(np.zeros(11), None, use_prev=True)
        np.testing.assert_allclose(out[11:], np.zeros(4))

    def test_network_input_width_follows_the_layout(self):
        rng = np.random.default_rng(0)
        narrow = policy.init_params(rng, hidden=8, obs_dim=policy.OBS_STATE_DIM)
        wide = policy.init_params(rng, hidden=8, obs_dim=policy.OBS_DIM)
        self.assertEqual(narrow["w1"].shape, (policy.OBS_STATE_DIM, 8))
        self.assertEqual(wide["w1"].shape, (policy.OBS_DIM, 8))


class ArtifactTests(unittest.TestCase):
    def _round_trip(self, use_prev: bool) -> None:
        dim = policy.OBS_DIM if use_prev else policy.OBS_STATE_DIM
        rng = np.random.default_rng(1)
        params = policy.init_params(rng, hidden=8, obs_dim=dim)
        norm = policy.RunningNorm(dim=dim)
        norm.fit(rng.normal(size=(32, dim)))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "policy.npz")
            policy.save(path, params, norm, extra={"use_prev": int(use_prev)})
            loaded, loaded_norm, meta = policy.load(path)
        self.assertEqual(bool(meta["use_prev"]), use_prev)
        np.testing.assert_allclose(loaded["w1"], params["w1"])
        np.testing.assert_allclose(loaded_norm.mean, norm.mean)

    def test_state_only_artifact_round_trips(self):
        self._round_trip(use_prev=False)

    def test_legacy_artifact_round_trips(self):
        self._round_trip(use_prev=True)

    def test_weights_without_metadata_are_read_as_the_legacy_layout(self):
        """Artifacts saved before the layout was recorded must still load."""
        dim = policy.OBS_DIM
        rng = np.random.default_rng(2)
        params = policy.init_params(rng, hidden=8, obs_dim=dim)
        norm = policy.RunningNorm(dim=dim)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "old.npz")
            policy.save(path, params, norm)
            _, _, meta = policy.load(path)
        self.assertTrue(meta["use_prev"])

    def test_shipped_artifacts_load_with_their_own_layout(self):
        artifacts = os.path.join(SIM_DIR, "artifacts")
        legacy = os.path.join(artifacts, "policy_bc.npz")
        if not os.path.exists(legacy):
            self.skipTest("committed artifact not present")
        params, norm, meta = policy.load(legacy)
        self.assertEqual(params["w1"].shape[0], policy.OBS_DIM)
        self.assertTrue(meta["use_prev"])
        self.assertEqual(norm.mean.shape, (policy.OBS_DIM,))


@unittest.skipUnless(HAVE_PYBULLET, "pybullet is not installed")
class DemonstrationNoiseTests(unittest.TestCase):
    def test_action_noise_changes_the_states_that_are_visited(self):
        """Noisy demonstrations must explore, or they carry no recovery data."""
        import train_bc

        clean_obs, clean_acts, _ = train_bc.collect_expert(1, seed0=7, sigma=0.0,
                                                          use_prev=False)
        noisy_obs, noisy_acts, stats = train_bc.collect_expert(
            1, seed0=7, sigma=0.2, rng=np.random.default_rng(3), use_prev=False)
        self.assertGreater(stats["action_noise"], 0.0)
        self.assertEqual(noisy_obs.shape[1], policy.OBS_STATE_DIM)
        self.assertFalse(np.array_equal(clean_acts, noisy_acts))
        self.assertGreater(np.abs(clean_obs - noisy_obs[:len(clean_obs)]).max(), 0.0)


if __name__ == "__main__":
    unittest.main()

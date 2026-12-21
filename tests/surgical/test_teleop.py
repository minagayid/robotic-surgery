"""Master-slave mapping, tremor filtering, and force feedback."""

from __future__ import annotations

import math
import random
import unittest

from robotic_surgery.surgical.robot import general_surgery_robot
from robotic_surgery.surgical.teleop import MasterSlaveMapper, OneEuroFilter, TremorFilter


class MappingTests(unittest.TestCase):
    def test_motion_scaling(self) -> None:
        mapper = MasterSlaveMapper(scale=0.25)
        mapper.engage((0.0, 0.0, 0.0), (0.2, 0.0, 0.0))
        target = mapper.target((0.02, 0.0, 0.0))
        self.assertAlmostEqual(target[0], 0.205, places=6)

    def test_clutch_repositions_without_moving_the_tip(self) -> None:
        mapper = MasterSlaveMapper(scale=0.5)
        mapper.engage((0.0, 0.0, 0.0), (0.2, 0.0, 0.0))
        mapper.disengage()
        mapper.engage((0.1, 0.1, 0.0), (0.2, 0.0, 0.0))
        target = mapper.target((0.1, 0.1, 0.0))
        self.assertAlmostEqual(target[0], 0.2, places=6)

    def test_tip_speed_is_limited(self) -> None:
        mapper = MasterSlaveMapper(scale=1.0, max_tip_speed_mps=0.01)
        mapper.engage((0.0, 0.0, 0.0), (0.2, 0.0, 0.0))
        target = mapper.target((0.5, 0.0, 0.0), dt=0.01)
        self.assertLessEqual(abs(target[0] - 0.2), 0.0001 + 1e-9)

    def test_disengaged_mapping_refuses_to_move(self) -> None:
        mapper = MasterSlaveMapper()
        with self.assertRaises(RuntimeError):
            mapper.target((0.0, 0.0, 0.0))

    def test_force_feedback_is_capped(self) -> None:
        mapper = MasterSlaveMapper()
        self.assertAlmostEqual(mapper.force_feedback(4.0, gain=0.5), 2.0)
        self.assertLessEqual(mapper.force_feedback(100.0, gain=0.5), 3.0)

    def test_envelope_clamp_keeps_depth(self) -> None:
        model = general_surgery_robot()
        mapper = MasterSlaveMapper()
        point = (model.envelope.max_depth_m + 0.1, 0.0, 0.0)
        clamped = mapper.clamp_to_envelope(model, point)
        self.assertLessEqual(clamped[0], model.envelope.max_depth_m + 1e-9)


class FilterTests(unittest.TestCase):
    def test_one_euro_filter_attenuates_noise(self) -> None:
        random.seed(7)
        signal = [0.001 * random.gauss(0.0, 1.0) for _ in range(200)]
        filt = OneEuroFilter(min_cutoff=1.0, beta=0.0, frequency=100.0)
        filtered = [filt.filter(value, 0.01) for value in signal]
        raw_var = sum(v * v for v in signal[1:]) / len(signal[1:])
        filtered_var = sum(v * v for v in filtered[1:]) / len(filtered[1:])
        self.assertLess(filtered_var, raw_var * 0.5)

    def test_tremor_filter_is_three_axis(self) -> None:
        filt = TremorFilter()
        out = filt.filter((0.0, 0.0, 0.0))
        self.assertEqual(len(out), 3)


if __name__ == "__main__":
    unittest.main()

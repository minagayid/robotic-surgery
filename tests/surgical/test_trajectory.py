"""Trajectory planning limits and accuracy."""

from __future__ import annotations

import unittest

from robotic_surgery.surgical.linalg import Transform, add, distance
from robotic_surgery.surgical.robot import general_surgery_robot
from robotic_surgery.surgical.trajectory import (
    PlanningError,
    dwell,
    path_length,
    plan_cartesian_move,
    plan_joint_move,
    plan_retraction,
)


class JointMoveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.model = general_surgery_robot()

    def test_joint_move_respects_velocity_limits(self) -> None:
        goal = (0.4, 0.3, 0.24, 0.5, 0.3, -0.2, 0.9)
        trajectory = plan_joint_move(self.model, self.model.home, goal, label="move", force_limit_n=5.0)
        for joint, peak in zip(self.model.full_chain().joints, trajectory.peak_joint_speeds()):
            self.assertLessEqual(peak, joint.max_velocity * 1.05)

    def test_joint_move_starts_and_ends_at_the_requested_poses(self) -> None:
        goal = (0.2, 0.1, 0.22, 0.3, 0.1, 0.0, 0.7)
        trajectory = plan_joint_move(self.model, self.model.home, goal, label="move", force_limit_n=5.0)
        for a, b in zip(trajectory.samples[0].joints, self.model.home):
            self.assertAlmostEqual(a, b, places=9)
        for a, b in zip(trajectory.samples[-1].joints, goal):
            self.assertAlmostEqual(a, b, places=9)

    def test_dwell_holds_position(self) -> None:
        trajectory = dwell(self.model, self.model.home, 0.5, label="hold", force_limit_n=3.0)
        for sample in trajectory.samples:
            self.assertEqual(sample.joints, self.model.home)


class CartesianMoveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.model = general_surgery_robot()

    def test_cartesian_move_reaches_the_target(self) -> None:
        tip = self.model.tip(self.model.home)
        target = Transform(tip.rotation, add(tip.translation, (0.0, 0.015, 0.01)))
        trajectory = plan_cartesian_move(self.model, self.model.home, target, label="line", force_limit_n=5.0)
        self.assertLess(distance(trajectory.samples[-1].tip, target.translation), 2e-4)
        self.assertGreater(path_length(trajectory), 0.01)

    def test_cartesian_move_respects_joint_limits(self) -> None:
        tip = self.model.tip(self.model.home)
        target = Transform(tip.rotation, add(tip.translation, (0.0, 0.03, 0.0)))
        trajectory = plan_cartesian_move(self.model, self.model.home, target, label="line", force_limit_n=5.0)
        for joint, peak in zip(self.model.full_chain().joints, trajectory.peak_joint_speeds()):
            self.assertLessEqual(peak, joint.max_velocity * 1.05)

    def test_unreachable_target_raises(self) -> None:
        target = Transform(self.model.tip(self.model.home).rotation, (0.0, 0.0, 0.0))
        with self.assertRaises(PlanningError):
            plan_cartesian_move(self.model, self.model.home, target, label="bad", force_limit_n=5.0)

    def test_retraction_is_slow_enough_for_the_tip_speed_limit(self) -> None:
        trajectory = plan_retraction(self.model, self.model.home, 0.03, label="retract", force_limit_n=3.0, max_tip_speed_mps=0.02)
        speeds = [
            distance(a.tip, b.tip) / max(1e-9, b.t - a.t)
            for a, b in zip(trajectory.samples, trajectory.samples[1:])
        ]
        self.assertLessEqual(max(speeds), 0.02 * 1.05)


if __name__ == "__main__":
    unittest.main()

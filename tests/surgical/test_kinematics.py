"""Kinematics, robot envelope, and inverse-kinematics behaviour."""

from __future__ import annotations

import math
import unittest

from robotic_surgery.surgical.kinematics import PRISMATIC, REVOLUTE, JointSpec, SerialChain
from robotic_surgery.surgical.linalg import Transform, add, distance, mat_identity, rotation_angle
from robotic_surgery.surgical.robot import (
    dental_surgery_robot,
    general_surgery_robot,
    robot_for_specialty,
    veterinary_surgery_robot,
    workspace_points,
)


class SerialChainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.chain = SerialChain(
            [
                JointSpec("yaw", REVOLUTE, (0.0, 0.0, 1.0), low=-2.0, high=2.0),
                JointSpec("pitch", REVOLUTE, (0.0, 1.0, 0.0), origin=(0.2, 0.0, 0.0), low=-2.0, high=2.0),
                JointSpec("slide", PRISMATIC, (1.0, 0.0, 0.0), low=0.0, high=0.3),
            ]
        )

    def test_forward_kinematics_matches_hand_computation(self) -> None:
        frame = self.chain.forward([math.pi / 2, 0.0, 0.1])
        self.assertAlmostEqual(frame.translation[0], 0.0, places=9)
        self.assertAlmostEqual(frame.translation[1], 0.3, places=9)

    def test_jacobian_matches_finite_difference(self) -> None:
        joints = [0.3, -0.2, 0.1]
        jacobian = self.chain.jacobian(joints)
        epsilon = 1e-6
        base = self.chain.forward(joints).translation
        for index in range(3):
            moved = list(joints)
            moved[index] += epsilon
            shifted = self.chain.forward(moved).translation
            for axis in range(3):
                numeric = (shifted[axis] - base[axis]) / epsilon
                self.assertAlmostEqual(jacobian[axis][index], numeric, places=4)

    def test_inverse_kinematics_recovers_a_reachable_pose(self) -> None:
        target = self.chain.forward([0.4, 0.3, 0.2])
        result = self.chain.inverse(target, [0.0, 0.0, 0.1])
        self.assertTrue(result.converged)
        recovered = self.chain.forward(result.joints)
        self.assertLess(distance(recovered.translation, target.translation), 1e-4)

    def test_joint_limits_are_respected(self) -> None:
        joint = JointSpec("limited", REVOLUTE, (0.0, 0.0, 1.0), low=-0.1, high=0.1)
        chain = SerialChain([joint])
        target = chain.forward([1.0])
        result = chain.inverse(target, [0.0], max_iterations=40)
        self.assertLessEqual(result.joints[0], 0.1 + 1e-9)
        self.assertTrue(result.limit_clamped)


class RobotModelTests(unittest.TestCase):
    def test_remote_centre_is_structural(self) -> None:
        for factory in (general_surgery_robot, dental_surgery_robot, veterinary_surgery_robot):
            model = factory()
            for joints in (model.home, (0.3, 0.2, model.envelope.min_depth_m + 0.03, 0.5, 0.2, -0.1, 0.5)):
                self.assertLess(model.rcm_error(joints), 1e-9)

    def test_envelope_flags_excessive_depth_and_tilt(self) -> None:
        model = general_surgery_robot()
        joints = list(model.home)
        joints[2] = model.envelope.max_depth_m + 0.05
        kinds = {violation.kind for violation in model.envelope_violations(tuple(joints))}
        self.assertIn("depth_high", kinds)
        tilted = list(model.home)
        tilted[0] = 1.2
        kinds = {violation.kind for violation in model.envelope_violations(tuple(tilted))}
        self.assertIn("tilt", kinds)

    def test_inverse_kinematics_reaches_a_lateral_target(self) -> None:
        model = general_surgery_robot()
        target = Transform(mat_identity(), add(model.tip_position(model.home), (0.005, 0.02, 0.015)))
        outcome = model.ik(target, model.home)
        self.assertTrue(outcome.converged, outcome.result)
        self.assertLess(distance(model.tip_position(outcome.joints), target.translation), 1e-4)
        self.assertLess(rotation_angle(model.arm_tip(outcome.joints).rotation, target.rotation), 5e-3)

    def test_specialty_robots_have_distinct_envelopes(self) -> None:
        dental = robot_for_specialty("dental")
        veterinary = robot_for_specialty("veterinary")
        self.assertLess(dental.envelope.max_depth_m, veterinary.envelope.max_depth_m)
        self.assertEqual(dental.specialty, "dental")

    def test_unknown_specialty_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            robot_for_specialty("cardiac")

    def test_workspace_sampling_stays_inside_the_envelope(self) -> None:
        model = general_surgery_robot()
        points = workspace_points(model, samples=9)
        self.assertTrue(points)
        for point in points:
            depth = distance(point, model.rcm_world)
            self.assertGreaterEqual(depth, model.envelope.min_depth_m - 1e-6)
            self.assertLessEqual(depth, model.envelope.max_depth_m + 1e-6)


if __name__ == "__main__":
    unittest.main()

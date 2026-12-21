"""Virtual fixture geometry and projection."""

from __future__ import annotations

import math
import unittest

from robotic_surgery.surgical.fixtures import (
    FixtureSet,
    KeepInCone,
    KeepInPlane,
    KeepOutBox,
    KeepOutSphere,
)


class FixtureTests(unittest.TestCase):
    def test_sphere_projects_to_its_surface(self) -> None:
        sphere = KeepOutSphere("nerve", (0.2, 0.0, 0.0), 0.01)
        violation = sphere.evaluate((0.205, 0.0, 0.0))
        self.assertIsNotNone(violation)
        self.assertAlmostEqual(violation.penetration_m, 0.005, places=9)
        projected = sphere.project((0.205, 0.0, 0.0), (0.19, 0.0, 0.0))
        self.assertAlmostEqual(abs(projected[0] - 0.2), 0.01, places=9)

    def test_box_projects_out_of_the_nearest_face(self) -> None:
        box = KeepOutBox("liver", (0.2, 0.0, 0.0), (0.02, 0.01, 0.01))
        projected = box.project((0.2, 0.009, 0.0), (0.2, 0.02, 0.0))
        self.assertAlmostEqual(projected[1], 0.01, places=9)

    def test_plane_blocks_the_negative_side(self) -> None:
        plane = KeepInPlane("wall", (0.1, 0.0, 0.0), (1.0, 0.0, 0.0))
        self.assertIsNotNone(plane.evaluate((0.05, 0.0, 0.0)))
        self.assertIsNone(plane.evaluate((0.15, 0.0, 0.0)))
        self.assertAlmostEqual(plane.project((0.05, 0.0, 0.0), (0.2, 0.0, 0.0))[0], 0.1, places=9)

    def test_cone_keeps_the_approach_corridor(self) -> None:
        cone = KeepInCone("corridor", (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), math.radians(20.0))
        self.assertIsNone(cone.evaluate((0.2, 0.01, 0.0)))
        violation = cone.evaluate((0.2, 0.2, 0.0))
        self.assertIsNotNone(violation)
        projected = cone.project((0.2, 0.2, 0.0), (0.2, 0.0, 0.0))
        angle = math.atan2(abs(projected[1]), projected[0])
        self.assertLessEqual(angle, math.radians(20.0) + 1e-6)

    def test_fixture_set_collects_every_violation(self) -> None:
        fixtures = FixtureSet((KeepOutSphere("a", (0.2, 0.0, 0.0), 0.02), KeepOutSphere("b", (0.205, 0.0, 0.0), 0.02)))
        violations = fixtures.evaluate((0.202, 0.0, 0.0))
        self.assertEqual(len(violations), 2)


if __name__ == "__main__":
    unittest.main()

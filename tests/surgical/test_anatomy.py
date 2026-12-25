"""Organ surfaces from masks: the pipeline, the fixture, and the cost."""

from __future__ import annotations

import importlib.util
import math
import unittest

import numpy as np

# The anatomy path imports two optional packages lazily: scikit-image for the
# marching cubes that turns a mask into a surface, and nibabel for reading the
# .nii.gz files. Neither is a core dependency. A machine without scikit-image
# cannot run any test in this file, so the module skips with the reason instead
# of erroring thirteen times and looking like a broken suite.
_OPTIONAL = {
    "skimage": "scikit-image (the marching cubes that turn a mask into a surface)",
    "nibabel": "nibabel (reading the .nii.gz mask files)",
}


# This skip only works because both imports sit inside the functions that use
# them. Move either to the top of robotic_surgery/surgical/anatomy.py and this
# file starts failing at collection, before setUpModule ever runs, and the skip
# becomes decorative. If you move one, guard it the way test_suture_weld.py
# guards mujoco.


def _missing(packages: tuple[str, ...]) -> list[str]:
    missing = []
    for name in packages:
        try:
            found = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            missing.append(f"{name}: {_OPTIONAL[name]}")
    return missing


def setUpModule() -> None:  # noqa: N802 - unittest's name
    missing = _missing(("skimage",))
    if missing:
        raise unittest.SkipTest(
            "the anatomy path needs " + "; ".join(missing)
            + " - install them with: pip install -e .[anatomy]")

from robotic_surgery.surgical.anatomy import (
    KeepOutOrgan,
    Mesh,
    OrganMask,
    decimate,
    measure_fixture_cost,
    resample_to_grid,
    surface_from_mask,
    synthetic_organ_mask,
)


class MaskTests(unittest.TestCase):
    def test_synthetic_volume_matches_the_ellipsoid_it_is(self) -> None:
        mask = synthetic_organ_mask((40, 40, 40), (1.5, 1.5, 1.5))
        radii_mm = np.array((40, 40, 40)) * 0.35 * 1.5
        analytic_ml = 4.0 / 3.0 * math.pi * float(np.prod(radii_mm)) / 1000.0
        self.assertAlmostEqual(mask.volume_ml / analytic_ml, 1.0, delta=0.15)

    def test_an_empty_mask_is_refused_rather_than_returning_an_empty_surface(self) -> None:
        empty = OrganMask("empty", np.zeros((8, 8, 8), dtype=bool), (1.5, 1.5, 1.5))
        with self.assertRaises(ValueError):
            surface_from_mask(empty)


class SurfaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mask = synthetic_organ_mask()
        self.mesh = surface_from_mask(self.mask)

    def test_the_surface_closes_around_the_mask(self) -> None:
        self.assertGreater(self.mesh.triangle_count, 1000)
        self.assertGreater(self.mesh.area_mm2(), 1000.0)
        # The ellipsoid spans 42 mm; the surface must too, to within a voxel.
        low, high = self.mesh.bounds_mm()
        self.assertAlmostEqual(high[0] - low[0], 42.0, delta=3.0)

    def test_decimation_respects_its_budget_and_keeps_the_shape(self) -> None:
        for target in (200, 600, 1500):
            smaller = decimate(self.mesh, target)
            self.assertLessEqual(smaller.triangle_count, target)
            # A decimated surface that has lost a fifth of its area has lost the
            # shape, and a keep-out volume built on it would protect the wrong thing.
            self.assertGreater(smaller.area_mm2() / self.mesh.area_mm2(), 0.8)

    def test_a_mesh_already_inside_the_budget_is_returned_unchanged(self) -> None:
        same = decimate(self.mesh, self.mesh.triangle_count * 2)
        self.assertEqual(same.triangle_count, self.mesh.triangle_count)


class FixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        mask = synthetic_organ_mask()
        self.mesh = decimate(surface_from_mask(mask), 600)
        self.fixture = KeepOutOrgan("organ", self.mesh, margin_m=0.001)
        self.centre = tuple(float(value) for value in self.mesh.vertices.mean(axis=0))

    def test_a_point_inside_the_surface_is_a_violation(self) -> None:
        violation = self.fixture.evaluate(self.centre)
        self.assertIsNotNone(violation)
        self.assertEqual(violation.kind, "keep_out_organ")
        self.assertGreater(violation.penetration_m, 0.0)

    def test_a_point_well_outside_is_clear(self) -> None:
        outside = (self.centre[0] + 0.2, self.centre[1], self.centre[2])
        self.assertIsNone(self.fixture.evaluate(outside))

    def test_projection_lands_outside_the_margin(self) -> None:
        projected = self.fixture.project(self.centre, self.centre)
        self.assertGreaterEqual(self.fixture.distance_to_surface_m(projected), self.fixture.margin_m * 0.5)
        self.assertIsNone(self.fixture.evaluate(projected))

    def test_the_cost_per_command_is_measured_and_finite(self) -> None:
        points = np.random.default_rng(3).uniform(-0.05, 0.05, (100, 3))
        cost = measure_fixture_cost(self.fixture, points, repeats=1)
        self.assertGreater(cost["per_command_us"], 0.0)
        self.assertLess(cost["per_command_us"], 10000.0)
        self.assertEqual(cost["triangles"], self.mesh.triangle_count)


if __name__ == "__main__":
    unittest.main()


class FixtureSetTests(unittest.TestCase):
    def test_a_set_of_masks_becomes_a_set_of_fixtures(self) -> None:
        from robotic_surgery.surgical.anatomy import fixture_set_from_masks

        masks = [synthetic_organ_mask((40, 40, 40), name="organ_a"), synthetic_organ_mask((30, 30, 30), name="organ_b")]
        fixtures, report = fixture_set_from_masks(masks, budget=800)
        self.assertEqual(len(fixtures.fixtures), 2)
        for name in ("organ_a", "organ_b"):
            self.assertLessEqual(report[name]["fixture"]["triangles"], 800)
            self.assertGreater(report[name]["fixture"]["area_mm2"], 100.0)

    def test_a_patch_can_be_cut_from_a_surface(self) -> None:
        from robotic_surgery.surgical.anatomy import surface_patch

        mesh = surface_from_mask(synthetic_organ_mask())
        centre = tuple(float(value) for value in mesh.vertices.mean(axis=0))
        patch = surface_patch(mesh, centre, 0.012)
        self.assertGreater(patch.triangle_count, 50)
        self.assertLess(patch.triangle_count, mesh.triangle_count)
        self.assertGreater(patch.area_mm2(), 50.0)

    def test_a_centre_off_the_surface_snaps_to_it(self) -> None:
        from robotic_surgery.surgical.anatomy import surface_patch

        mesh = surface_from_mask(synthetic_organ_mask())
        # A metre away is not on the organ, so the patch snaps to the nearest
        # surface point rather than silently returning nothing.
        patch = surface_patch(mesh, (1.0, 1.0, 1.0), 0.012)
        self.assertGreater(patch.triangle_count, 50)

    def test_a_radius_smaller_than_a_triangle_is_refused(self) -> None:
        from robotic_surgery.surgical.anatomy import surface_patch

        mesh = surface_from_mask(synthetic_organ_mask())
        centre = tuple(float(value) for value in mesh.vertices[0])
        with self.assertRaises(ValueError):
            surface_patch(mesh, centre, 1e-6)


class RealMaskTests(unittest.TestCase):
    """Runs only where the real masks are present; skipped otherwise.

    The masks are not committed - they are 1.4 MB a segmentation run regenerates -
    so this test makes the published numbers reproducible by anyone who has them,
    and skips honestly for anyone who does not.
    """

    ROOT = "/workspace/organs"

    def setUp(self) -> None:
        import os

        if not os.path.exists(f"{self.ROOT}/liver.nii.gz"):
            self.skipTest("real masks are not present at /workspace/organs")
        # nibabel is what reads a .nii.gz, and it is deliberately not a core
        # dependency: only these tests need it. Without it they skip with this
        # reason rather than erroring, because an error here says the suite is
        # broken when what it means is that the optional reader is absent.
        missing = _missing(("nibabel",))
        if missing:
            self.skipTest("the real-mask tests need " + "; ".join(missing)
                          + " - install them with: pip install -e .[anatomy]")

    def test_the_liver_patch_resamples_onto_a_grid(self) -> None:
        from robotic_surgery.surgical.anatomy import load_mask, surface_patch

        mesh = surface_from_mask(load_mask(f"{self.ROOT}/liver.nii.gz"))
        patch = surface_patch(mesh, np.array([0.0, 0.0, 0.0]), 0.020)
        grid = resample_to_grid(patch, rows=21, cols=21)
        self.assertEqual(grid.misses, 0)
        self.assertEqual(len(grid.mesh.vertices), 441)
        # Sub-millimetre over a 20 mm patch of a real liver surface; the doc
        # carries the measured figure this bound sits above.
        self.assertLess(grid.rms_mm, 0.5)
        self.assertLess(grid.max_mm, 1.5)

    def test_the_liver_surface_and_its_cost_match_the_published_numbers(self) -> None:
        from robotic_surgery.surgical.anatomy import KeepOutOrgan, load_mask, measure_fixture_cost

        mask = load_mask(f"{self.ROOT}/liver.nii.gz", "liver")
        self.assertAlmostEqual(mask.volume_ml, 1322.6, delta=1.0)
        surface = surface_from_mask(mask)
        self.assertGreater(surface.triangle_count, 100000)
        fixture = KeepOutOrgan("liver", decimate(surface, 800), margin_m=0.001)
        self.assertLessEqual(fixture.mesh.triangle_count, 800)
        cost = measure_fixture_cost(fixture, np.random.default_rng(0).uniform(-0.1, 0.1, (100, 3)), repeats=1)
        self.assertLess(cost["per_command_us"], 1000.0)


class FlexGridTests(unittest.TestCase):
    """The patch has to become something a deformable solver can hold."""

    @staticmethod
    def _dome(radius_m: float = 0.020, segments: int = 24) -> Mesh:
        # A cap of a sphere: curved in both directions, so a flat resampling
        # would show up immediately as a residual.
        vertices = [np.array([0.0, 0.0, radius_m])]
        faces = []
        for ring in range(1, segments + 1):
            polar = 0.5 * math.pi * ring / segments
            for step in range(segments):
                azimuth = 2.0 * math.pi * step / segments
                vertices.append(radius_m * np.array([
                    math.sin(polar) * math.cos(azimuth),
                    math.sin(polar) * math.sin(azimuth),
                    math.cos(polar),
                ]))
        for step in range(segments):
            faces.append([0, 1 + step, 1 + (step + 1) % segments])
        for ring in range(1, segments):
            base = 1 + (ring - 1) * segments
            nxt = 1 + ring * segments
            for step in range(segments):
                a = base + step
                b = base + (step + 1) % segments
                c = nxt + step
                d = nxt + (step + 1) % segments
                faces.append([a, b, c])
                faces.append([b, d, c])
        return Mesh(np.array(vertices), np.array(faces, dtype=np.int64))

    def test_the_grid_is_a_regular_lattice(self) -> None:
        grid = resample_to_grid(self._dome(), rows=9, cols=9)
        self.assertEqual(len(grid.mesh.vertices), 81)
        self.assertEqual(grid.mesh.triangle_count, 2 * 8 * 8)
        self.assertEqual(grid.misses, 0)
        local = grid.mesh.vertices - grid.origin_m
        spacing_u = np.diff(np.unique(np.round(local @ grid.axis_u, 9)))
        self.assertGreater(len(spacing_u), 5)
        self.assertLess(float(np.max(np.abs(spacing_u - spacing_u[0]))), 1e-6)

    def test_resampling_follows_the_curvature_it_was_given(self) -> None:
        grid = resample_to_grid(self._dome(), rows=21, cols=21)
        # A flat grid would miss the dome by millimetres over a 20 mm patch.
        self.assertLess(grid.rms_mm, 0.2)
        self.assertLess(grid.max_mm, 1.0)

    def test_a_grid_needs_two_rows(self) -> None:
        with self.assertRaises(ValueError):
            resample_to_grid(self._dome(), rows=1, cols=5)

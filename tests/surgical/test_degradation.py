"""Degraded synthetic images, the robustness runner, and the printable target."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

from robotic_surgery.surgical.degradation import (
    DEFAULT_VIEWS,
    box_blur,
    gaussian_noise,
    robustness_cases,
    run_robustness,
    summarize,
    uneven_lighting,
)
from robotic_surgery.surgical.perception import FiducialTarget, Image, track_tip
from robotic_surgery.surgical.phantom import CameraView, render_phantom


def rendered(tip=(60.0, 40.0), view=None) -> Image:
    return render_phantom(FiducialTarget(), view or DEFAULT_VIEWS[0], tip)


class DegradationTests(unittest.TestCase):
    def test_noise_is_deterministic_and_changes_pixels(self) -> None:
        image = rendered()
        first = gaussian_noise(image, 10.0, seed=3)
        second = gaussian_noise(image, 10.0, seed=3)
        self.assertEqual(bytes(first.pixels), bytes(second.pixels))
        self.assertNotEqual(bytes(first.pixels), bytes(image.pixels))

    def test_blur_smooths_an_edge(self) -> None:
        image = Image(9, 9)
        for y in range(9):
            for x in range(9):
                image.set(x, y, (255, 255, 255) if x < 4 else (0, 0, 0))
        blurred = box_blur(image, 1)
        self.assertGreater(blurred.get(4, 4)[0], 0)
        self.assertLess(blurred.get(4, 4)[0], 255)

    def test_lighting_gradient_changes_brightness(self) -> None:
        image = rendered()
        lit = uneven_lighting(image, 0.4)
        self.assertLess(sum(lit.get(5, y)[0] for y in range(10)), sum(lit.get(image.width - 6, y)[0] for y in range(10)))

    def test_tracker_survives_noise_and_blur(self) -> None:
        target = FiducialTarget()
        for degrade in (lambda image: gaussian_noise(image, 12.0, seed=5), lambda image: box_blur(image, 1)):
            tracked = track_tip(degrade(rendered()), target)
            self.assertTrue(tracked.valid, tracked.reason)
            self.assertLess(math.dist((tracked.x_mm, tracked.y_mm), (60.0, 40.0)), 1.0)


class RobustnessTests(unittest.TestCase):
    def test_occluded_marker_fails_closed(self) -> None:
        target = FiducialTarget()
        case = next(item for item in robustness_cases(target) if item.name == "occlusion_corner")
        results = run_robustness(target, tips=((60.0, 40.0),), views=(DEFAULT_VIEWS[0],), cases=(case,))
        self.assertEqual(results[0].valid, 0)
        self.assertGreater(results[0].fail_closed, 0)

    def test_clean_case_is_accurate(self) -> None:
        target = FiducialTarget()
        case = next(item for item in robustness_cases(target) if item.name == "clean")
        results = run_robustness(target, tips=((60.0, 40.0), (30.0, 30.0)), views=(DEFAULT_VIEWS[0],), cases=(case,))
        summary = summarize(results)["cases"][0]
        self.assertEqual(summary["valid"], 2)
        self.assertLess(summary["max_error_mm"], 1.0)


class DistortionCorrectionTests(unittest.TestCase):
    def test_one_parameter_correction_recovers_the_tip(self) -> None:
        from robotic_surgery.surgical.degradation import barrel_distortion
        from robotic_surgery.surgical.distortion import calibrate
        from robotic_surgery.surgical.perception import track_tip

        target = FiducialTarget()
        view = DEFAULT_VIEWS[0]
        tip = (82.0, 30.0)
        distorted = barrel_distortion(render_phantom(target, view, tip), 0.20)
        raw = track_tip(distorted, target)
        self.assertTrue(raw.valid)
        self.assertGreater(math.dist((raw.x_mm, raw.y_mm), tip), 0.5)
        calibration = calibrate(distorted, target)
        corrected = track_tip(distorted, target, calibration=calibration)
        self.assertTrue(corrected.valid)
        self.assertLess(math.dist((corrected.x_mm, corrected.y_mm), tip), 0.6)
        self.assertLess(calibration.rms_residual_px, 2.0)

    def test_clean_image_needs_little_correction(self) -> None:
        from robotic_surgery.surgical.distortion import calibrate

        calibration = calibrate(rendered(), FiducialTarget())
        self.assertLess(abs(calibration.k), 0.05)


class PrintableTargetTests(unittest.TestCase):
    def test_pdf_is_generated_with_the_expected_page_size(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "make_phantom_target", Path(__file__).resolve().parents[2] / "scripts" / "make_phantom_target.py"
        )
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            path = module.build_target(Path(directory) / "target.pdf", FiducialTarget())
            data = path.read_bytes()
            self.assertTrue(data.startswith(b"%PDF"))
            self.assertIn(b"/MediaBox [0 0 595.276 841.890]", data)
            self.assertIn(b"100 mm", data)


if __name__ == "__main__":
    unittest.main()

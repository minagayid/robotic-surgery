"""Camera pose input: PNG, blobs, registration, tracking, and the refusal test."""

from __future__ import annotations

import math
import unittest

from robotic_surgery.surgical.fixtures import FixtureSet, KeepOutSphere
from robotic_surgery.surgical.instruments import InstrumentManager
from robotic_surgery.surgical.perception import (
    FiducialTarget,
    Image,
    PhantomCalibration,
    apply_homography,
    find_blobs,
    homography,
    track_tip,
)
from robotic_surgery.surgical.phantom import CameraView, render_phantom
from robotic_surgery.surgical.robot import general_surgery_robot
from robotic_surgery.surgical.supervisor import ProcedureLimits, SurgicalSupervisor
from robotic_surgery.surgical.tracking import PoseGuardedController

VIEW = CameraView(image_points=((60.0, 45.0), (255.0, 35.0), (265.0, 195.0), (45.0, 185.0)))


def build_controller() -> tuple[PoseGuardedController, FiducialTarget, PhantomCalibration]:
    target = FiducialTarget()
    calibration = PhantomCalibration(scale_mm_per_m=1000.0, depth_offset_m=0.12)
    model = general_surgery_robot()
    instruments = InstrumentManager("general")
    instruments.load("grasper_maryland_5", "SN-1")
    keep_out = calibration.to_robot(*target.keep_out_center_mm)
    supervisor = SurgicalSupervisor(
        model=model,
        instruments=instruments,
        limits=ProcedureLimits(max_tip_force_n=12.0, max_speed_mps=0.05),
        fixtures=FixtureSet((KeepOutSphere("printed_keep_out", keep_out, 0.012),)),
    )
    supervisor.interlocks.set("sterile_field", True)
    supervisor.enter_phase("pose", ("grasper_maryland_5",), ("sterile_field",))
    return PoseGuardedController(model, supervisor, target, calibration), target, calibration


class ImageTests(unittest.TestCase):
    def test_png_round_trip(self) -> None:
        image = Image(8, 6)
        image.set(3, 4, (200, 10, 20))
        decoded = Image.from_png(image.to_png())
        self.assertEqual((decoded.width, decoded.height), (8, 6))
        self.assertEqual(decoded.get(3, 4), (200, 10, 20))

    def test_image_open_reads_png_and_jpeg(self) -> None:
        import tempfile
        from pathlib import Path as FilePath

        image = render_phantom(FiducialTarget(), VIEW, (60.0, 40.0))
        with tempfile.TemporaryDirectory() as directory:
            png_path = FilePath(directory) / "frame.png"
            png_path.write_bytes(image.to_png())
            loaded = Image.open(str(png_path))
            self.assertEqual((loaded.width, loaded.height), (image.width, image.height))
            try:
                from PIL import Image as PILImage
            except ImportError:  # pragma: no cover - Pillow is present in CI's dev extras only if installed
                return
            jpg_path = FilePath(directory) / "frame.jpg"
            PILImage.frombytes("RGB", (image.width, image.height), bytes(image.pixels)).save(jpg_path, quality=85)
            jpeg = Image.open(str(jpg_path))
            tracked = track_tip(jpeg, FiducialTarget())
            self.assertTrue(tracked.valid, tracked.reason)
            self.assertLess(math.dist((tracked.x_mm, tracked.y_mm), (60.0, 40.0)), 1.0)

    def test_blob_detection_finds_printed_markers(self) -> None:
        target = FiducialTarget()
        image = render_phantom(target, VIEW, (60.0, 40.0))
        dark = find_blobs(image, "dark", min_area=8)
        red = find_blobs(image, "red", min_area=8)
        self.assertGreaterEqual(len(dark), 5)
        self.assertEqual(len(red), 1)

    def test_homography_recovers_a_known_projection(self) -> None:
        source = [(0.0, 0.0), (100.0, 0.0), (100.0, 80.0), (0.0, 80.0)]
        destination = [(10.0, 12.0), (210.0, 20.0), (200.0, 180.0), (18.0, 170.0)]
        h = homography(source, destination)
        for point, expected in zip(source, destination):
            recovered = apply_homography(h, point)
            self.assertLess(math.dist(recovered, expected), 1e-6)


class TrackingTests(unittest.TestCase):
    def test_tip_is_recovered_across_perspective_views(self) -> None:
        target = FiducialTarget()
        views = [
            VIEW,
            CameraView(image_points=((45.0, 35.0), (270.0, 45.0), (255.0, 200.0), (60.0, 190.0))),
            CameraView(image_points=((70.0, 55.0), (250.0, 40.0), (265.0, 185.0), (55.0, 195.0))),
        ]
        for view in views:
            for tip in ((30.0, 30.0), (60.0, 40.0), (95.0, 55.0), (20.0, 70.0)):
                image = render_phantom(target, view, tip)
                tracked = track_tip(image, target)
                self.assertTrue(tracked.valid, (view.image_points, tip, tracked.reason))
                self.assertLess(math.dist((tracked.x_mm, tracked.y_mm), tip), 1.0)

    def test_missing_target_fails_closed(self) -> None:
        target = FiducialTarget()
        blank = Image(320, 240)
        tracked = track_tip(blank, target)
        self.assertFalse(tracked.valid)
        self.assertTrue(tracked.reason.startswith(("quality:", "registration")), tracked.reason)

    def test_target_running_off_frame_fails_closed(self) -> None:
        target = FiducialTarget()
        image = render_phantom(target, CameraView(image_points=((46.0, 34.0), (286.0, 22.0), (300.0, 214.0), (30.0, 200.0))), (60.0, 40.0))
        tracked = track_tip(image, target)
        self.assertFalse(tracked.valid)

    def test_two_tip_markers_are_ambiguous(self) -> None:
        target = FiducialTarget()
        image = render_phantom(target, VIEW, (60.0, 40.0))
        for dx in range(-4, 5):
            for dy in range(-4, 5):
                image.set(200 + dx, 150 + dy, (220, 30, 30))
        tracked = track_tip(image, target)
        self.assertFalse(tracked.valid)
        self.assertEqual(tracked.reason, "ambiguous_tip_marker")


class QualityGateTests(unittest.TestCase):
    """A frame that cannot be trusted must be refused, not answered."""

    def test_oblique_or_cropped_views_are_refused(self) -> None:
        target = FiducialTarget()
        bad_views = [
            CameraView(image_points=((95.0, 40.0), (225.0, 55.0), (300.0, 215.0), (20.0, 170.0))),
            CameraView(image_points=((4.0, 45.0), (250.0, 35.0), (260.0, 195.0), (45.0, 185.0))),
            CameraView(image_points=((120.0, 90.0), (200.0, 85.0), (205.0, 155.0), (115.0, 150.0))),
        ]
        for view in bad_views:
            tracked = track_tip(render_phantom(target, view, (60.0, 40.0)), target)
            self.assertFalse(tracked.valid, view.image_points)
            self.assertTrue(tracked.reason.startswith(("quality:", "registration")), tracked.reason)

    def test_clean_view_passes_the_gates(self) -> None:
        target = FiducialTarget()
        tracked = track_tip(render_phantom(target, VIEW, (60.0, 40.0)), target)
        self.assertTrue(tracked.valid, tracked.reason)

    def test_distorted_frame_is_refused_until_corrected(self) -> None:
        from robotic_surgery.surgical.degradation import barrel_distortion
        from robotic_surgery.surgical.distortion import calibrate

        target = FiducialTarget()
        distorted = barrel_distortion(render_phantom(target, VIEW, (82.0, 30.0)), 0.20)
        raw = track_tip(distorted, target)
        self.assertFalse(raw.valid)
        self.assertIn("lens_distortion_detected", raw.reason)
        corrected = track_tip(distorted, target, calibration=calibrate(distorted, target))
        self.assertTrue(corrected.valid, corrected.reason)
        self.assertLess(math.dist((corrected.x_mm, corrected.y_mm), (82.0, 30.0)), 0.6)


class RefusalMessageTests(unittest.TestCase):
    """A refusal is only useful if the person holding the phone can act on it."""

    def test_every_reason_has_a_plain_sentence(self) -> None:
        from robotic_surgery.surgical.perception import REFUSAL_HINTS

        for key, text in REFUSAL_HINTS.items():
            self.assertTrue(text.endswith("."), key)
            self.assertNotIn("_", text, key)
            self.assertNotIn("px", text, key)

    def test_sentences_name_the_next_action(self) -> None:
        from robotic_surgery.surgical.perception import explain

        self.assertIn("closer", explain("quality:sheet_too_small_in_frame"))
        self.assertIn("straight down", explain("quality:view_too_oblique"))
        self.assertIn("red dot", explain("tip_marker_not_found"))
        self.assertIn("whole page", explain("registration:fewer than four corner markers in view"))
        self.assertEqual("", explain(""))

    def test_nested_reasons_still_reach_the_hint(self) -> None:
        from robotic_surgery.surgical.perception import explain

        self.assertEqual(explain("view_too_oblique"), explain("tracking_invalid:quality:view_too_oblique"))

    def test_a_refused_photo_carries_its_sentence(self) -> None:
        target = FiducialTarget()
        small = CameraView(image_points=((120.0, 90.0), (200.0, 85.0), (205.0, 155.0), (115.0, 150.0)))
        tracked = track_tip(render_phantom(target, small, (60.0, 40.0)), target)
        self.assertFalse(tracked.valid)
        self.assertTrue(tracked.message, tracked.reason)
        self.assertEqual(tracked.message, tracked.to_dict()["message"])
        self.assertIn("message", tracked.to_dict()["registration"] or {"message": "message"})

    def test_a_usable_frame_has_no_complaint(self) -> None:
        target = FiducialTarget()
        tracked = track_tip(render_phantom(target, VIEW, (60.0, 40.0)), target)
        self.assertTrue(tracked.valid, tracked.reason)
        self.assertEqual("", tracked.message)


class ClosedLoopRefusalTests(unittest.TestCase):
    """The exit test: a refusal that comes from pixels, not from a constant."""

    def test_move_into_the_printed_keep_out_is_clamped(self) -> None:
        controller, target, calibration = build_controller()
        image = render_phantom(target, VIEW, target.keep_out_center_mm)
        keep_out_robot = calibration.to_robot(*target.keep_out_center_mm)
        decision, tracked = controller.command(
            image,
            keep_out_robot,
            phase_id="pose",
            step_id="enter_keep_out",
            instrument_id="grasper_maryland_5",
            timestamp_ns=0,
            duration_s=1.0,
            force_limit_n=6.0,
        )
        self.assertTrue(tracked.usable, tracked.reason)
        self.assertEqual(decision.status, "clamped", decision.reasons)
        self.assertTrue(decision.clamped)
        assert decision.effective_tip is not None
        moved = math.dist(decision.effective_tip, keep_out_robot)
        self.assertGreater(moved, 0.010)

    def test_move_to_a_safe_point_is_approved(self) -> None:
        controller, target, calibration = build_controller()
        image = render_phantom(target, VIEW, (40.0, 40.0))
        safe_robot = calibration.to_robot(40.0, 40.0)
        decision, tracked = controller.command(
            image,
            safe_robot,
            phase_id="pose",
            step_id="approach",
            instrument_id="grasper_maryland_5",
            timestamp_ns=0,
            duration_s=2.0,
            force_limit_n=6.0,
        )
        self.assertTrue(tracked.usable, tracked.reason)
        self.assertIn(decision.status, {"approved", "clamped"}, decision.reasons)
        self.assertFalse(decision.clamped)

    def test_unusable_pose_refuses_before_the_supervisor(self) -> None:
        controller, target, calibration = build_controller()
        blank = Image(320, 240)
        decision, tracked = controller.command(
            blank,
            calibration.to_robot(60.0, 40.0),
            phase_id="pose",
            step_id="blind",
            instrument_id="grasper_maryland_5",
            timestamp_ns=0,
        )
        self.assertFalse(tracked.usable)
        self.assertEqual(decision.status, "rejected")
        self.assertTrue(any(reason.startswith("tracked_pose_unusable") for reason in decision.reasons))
        self.assertEqual(controller.supervisor.decisions, ())


if __name__ == "__main__":
    unittest.main()

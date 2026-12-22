"""Checkerboard calibration: the solver against a known camera, and the screen route."""

from __future__ import annotations

import math
import unittest

import numpy as np

from robotic_surgery.surgical.camera_calibration import (
    CameraModel,
    Checkerboard,
    board_pose_in_camera,
    calibrate,
    calibrate_from_images,
    detect_black_centres,
    render_checkerboard,
    screen_board_from_measurement,
    screen_pattern,
    screen_photo_calibration,
    simulated_calibration,
)

TRUTH = CameraModel(900.0, 900.0, 480.0, 360.0, 960, 720, k1=-0.18, k2=0.06)
BOARD = Checkerboard(8, 6, 15.0)
ANGLES = [(-24.0, 6.0), (0.0, -8.0), (18.0, 10.0), (-12.0, -14.0), (26.0, 4.0)]


def exact_views(camera: CameraModel = TRUTH, board: Checkerboard = BOARD, angles=ANGLES):
    points = np.array(board.black_centres_mm(), dtype=float)
    views = []
    for azimuth, elevation in angles:
        pose = board_pose_in_camera(board, azimuth, elevation, 260.0)
        image_points = np.array([camera.project(pose.apply(tuple(point) + (0.0,))) for point in points])
        views.append((points, image_points))
    return views


class BoardTests(unittest.TestCase):
    def test_black_squares_are_a_lattice_with_a_known_count(self) -> None:
        centres = BOARD.black_centres_mm()
        self.assertEqual(len(centres), 24)
        self.assertEqual(len(set(centres)), 24)
        self.assertAlmostEqual(BOARD.width_mm, 120.0)
        self.assertAlmostEqual(centres[0][0], 7.5)

    def test_measured_width_sets_the_square_size(self) -> None:
        board = screen_board_from_measurement(8, 6, 121.6)
        self.assertAlmostEqual(board.square_mm, 15.2)
        self.assertAlmostEqual(board.width_mm, 121.6)


class SolverTests(unittest.TestCase):
    def test_exact_corners_recover_the_rendering_camera(self) -> None:
        result = calibrate(exact_views(), (TRUTH.width, TRUTH.height))
        self.assertLess(abs(result.camera.fx - TRUTH.fx) / TRUTH.fx, 1e-3)
        self.assertLess(abs(result.camera.fy - TRUTH.fy) / TRUTH.fy, 1e-3)
        self.assertLess(math.hypot(result.camera.cx - TRUTH.cx, result.camera.cy - TRUTH.cy), 0.5)
        self.assertLess(abs(result.camera.k1 - TRUTH.k1), 5e-3)
        self.assertLess(result.rms_px, 1e-3)

    def test_three_views_are_the_minimum_and_two_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            calibrate(exact_views(angles=ANGLES[:2]), (TRUTH.width, TRUTH.height))
        result = calibrate(exact_views(angles=ANGLES[:3]), (TRUTH.width, TRUTH.height))
        self.assertLess(abs(result.camera.fx - TRUTH.fx) / TRUTH.fx, 5e-3)


class RenderingTests(unittest.TestCase):
    def test_rendered_board_is_detected_and_the_centroids_are_accurate(self) -> None:
        pose = board_pose_in_camera(BOARD, -18.0, 7.0, 260.0)
        frame = render_checkerboard(TRUTH, BOARD, pose, blur_px=1, noise=2.0)
        detections = detect_black_centres(frame)
        self.assertGreaterEqual(len(detections), 18)
        exact = np.array([TRUTH.project(pose.apply(tuple(point) + (0.0,))) for point in BOARD.black_centres_mm()])
        offsets = [float(np.min(np.linalg.norm(exact - np.array([d.u, d.v]), axis=1))) for d in detections]
        self.assertLess(max(offsets), 1.5)

    def test_every_detection_gets_its_own_lattice_cell(self) -> None:
        pose = board_pose_in_camera(BOARD, 12.0, -9.0, 250.0)
        frame = render_checkerboard(TRUTH, BOARD, pose, blur_px=1, noise=2.0)
        detections = detect_black_centres(frame)
        self.assertEqual(len({d.lattice for d in detections}), len(detections))

    def test_a_blank_frame_yields_no_detections(self) -> None:
        from robotic_surgery.surgical.perception import Image

        self.assertEqual(detect_black_centres(Image(320, 240)), [])


class ScreenRouteTests(unittest.TestCase):
    def test_pattern_geometry_follows_the_display_pitch(self) -> None:
        image = screen_pattern(BOARD, 460.0, margin_squares=1.0)
        pixel_mm = 25.4 / 460.0
        square_px = int(round(15.0 / pixel_mm))
        self.assertEqual(image.width, 8 * square_px + 2 * square_px)
        self.assertEqual(image.height, 6 * square_px + 2 * square_px)
        # The top-left cell of the board is black, and the margin is white.
        self.assertEqual(image.get(square_px + 1, square_px + 1), (0, 0, 0))
        self.assertEqual(image.get(2, image.height - 3), (255, 255, 255))

    def test_frames_of_a_displayed_board_calibrate_without_known_poses(self) -> None:
        camera = CameraModel(1050.0, 1050.0, 620.0, 470.0, 1240, 940, k1=-0.12, k2=0.03)
        frames = []
        for index, (azimuth, elevation) in enumerate([(-18.0, 5.0), (6.0, -7.0), (20.0, 9.0), (-9.0, -11.0)]):
            pose = board_pose_in_camera(BOARD, azimuth, elevation, 300.0)
            frames.append(render_checkerboard(camera, BOARD, pose, blur_px=1, noise=2.0, seed=index))
        result = calibrate_from_images(frames, screen_board_from_measurement(8, 6, 120.0))
        self.assertLess(abs(result.camera.fx - camera.fx) / camera.fx, 5e-3)
        self.assertLess(result.rms_px, 0.5)

    def test_two_frames_are_refused_rather_than_guessed(self) -> None:
        frames = []
        for index, (azimuth, elevation) in enumerate([(-18.0, 5.0), (6.0, -7.0)]):
            pose = board_pose_in_camera(BOARD, azimuth, elevation, 300.0)
            frames.append(render_checkerboard(TRUTH, BOARD, pose, blur_px=1, noise=2.0, seed=index))
        with self.assertRaises(ValueError):
            calibrate_from_images(frames, BOARD)


class DisplayGridTests(unittest.TestCase):
    def test_a_display_pixel_grid_does_not_break_detection(self) -> None:
        # The pattern sits on emitters with dark gaps, sampled by a sensor at a
        # different rate. That is the arrangement that makes moire, and the
        # detector has to survive it.
        report = screen_photo_calibration(views=3, camera=CameraModel(760.0, 760.0, 320.0, 240.0, 640, 480), supersample=2)
        self.assertGreaterEqual(report["views_used"], 3)
        self.assertLess(abs(report["focal_error_percent"]), 1.0)
        self.assertLess(report["rms_px"], 0.5)
        self.assertGreaterEqual(min(report["detections_per_frame"]), 14)


class SimulationReportTests(unittest.TestCase):
    def test_simulation_reports_truth_detection_and_placement(self) -> None:
        report = simulated_calibration(views=5)
        self.assertLess(report["exact_corners"]["rms_px"], 1e-3)
        self.assertLess(abs(report["exact_corners"]["focal_error_percent"]), 0.01)
        detected = report["detected_centroids"]
        self.assertLess(abs(detected["focal_error_percent"]), 1.0)
        self.assertLess(detected["rms_px"], 0.5)
        placement = report["tool_placement"]
        self.assertLess(placement["max_mm"], 1.0)
        self.assertGreaterEqual(report["detection"]["views_used"], 3)


if __name__ == "__main__":
    unittest.main()

"""One-parameter radial distortion correction, fitted from the printed target.

A homography cannot represent lens distortion, so a phone photo of the target
lands a millimetre or two off. The printed page already carries the features a
calibration needs: the four corner markers, the direction bar and the keep-out
box corners, nine points whose positions are known in millimetres. This module
fits a single radial coefficient ``k`` plus a homography to those points by
least squares, then undistorts the tracked tip with the same model.

One term is a first-order correction, not a lens model: it removes the bulk of
barrel distortion and leaves a residual that the report states honestly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from .linalg import solve_linear
from .perception import FiducialTarget, Image, find_blobs, register


@dataclass(frozen=True)
class RadialCalibration:
    k: float
    homography: tuple[float, ...]
    rms_residual_px: float
    points: int
    centre: tuple[float, float]
    scale: float

    def _inverse_homography(self) -> tuple[float, ...]:
        h = self.homography
        a, b, c, d, e, f, g, i, j = h
        det = a * (e * j - f * i) - b * (d * j - f * g) + c * (d * i - e * g)
        if abs(det) < 1e-15:
            raise ValueError("homography is singular")
        return (
            (e * j - f * i) / det,
            (c * i - b * j) / det,
            (b * f - c * e) / det,
            (f * g - d * j) / det,
            (a * j - c * g) / det,
            (c * d - a * f) / det,
            (d * i - e * g) / det,
            (b * g - a * i) / det,
            (a * e - b * d) / det,
        )

    def to_plane(self, image_point: tuple[float, float]) -> tuple[float, float]:
        """Undistort an image point and map it to phantom millimetres."""
        corrected = undistort(image_point, self.k, self.centre, self.scale)
        return _apply(self._inverse_homography(), corrected)

    def to_dict(self) -> dict[str, object]:
        return {
            "k": round(self.k, 5),
            "rms_residual_px": round(self.rms_residual_px, 3),
            "points": self.points,
            "centre": [round(self.centre[0], 2), round(self.centre[1], 2)],
            "scale": round(self.scale, 3),
        }


def _normalise(point: tuple[float, float], centre: tuple[float, float], scale: float) -> tuple[float, float]:
    return ((point[0] - centre[0]) / scale, (point[1] - centre[1]) / scale)


def distort(point: tuple[float, float], k: float, centre: tuple[float, float], scale: float) -> tuple[float, float]:
    nx, ny = _normalise(point, centre, scale)
    factor = 1.0 + k * (nx * nx + ny * ny)
    return (centre[0] + nx * factor * scale, centre[1] + ny * factor * scale)


def undistort(point: tuple[float, float], k: float, centre: tuple[float, float], scale: float, iterations: int = 8) -> tuple[float, float]:
    """Invert the radial model by fixed-point iteration."""
    current = point
    for _ in range(iterations):
        nx, ny = _normalise(current, centre, scale)
        radius_squared = nx * nx + ny * ny
        factor = 1.0 + k * radius_squared
        if abs(factor) < 1e-6:
            break
        current = (centre[0] + (point[0] - centre[0]) / factor, centre[1] + (point[1] - centre[1]) / factor)
    return current


def homography_ls(source: Sequence[tuple[float, float]], destination: Sequence[tuple[float, float]]) -> tuple[float, ...]:
    """Least-squares planar homography from four or more point pairs."""
    if len(source) < 4 or len(source) != len(destination):
        raise ValueError("need at least four matched point pairs")
    ata = [[0.0] * 8 for _ in range(8)]
    atb = [0.0] * 8
    for (x, y), (u, v) in zip(source, destination):
        rows = (
            ([x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y], u),
            ([0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y], v),
        )
        for row, value in rows:
            for i in range(8):
                atb[i] += row[i] * value
                for j in range(8):
                    ata[i][j] += row[i] * row[j]
    for i in range(8):
        ata[i][i] += 1e-9
    h = solve_linear(ata, atb)
    return (*h, 1.0)


def _apply(h: Sequence[float], point: tuple[float, float]) -> tuple[float, float]:
    denominator = h[6] * point[0] + h[7] * point[1] + h[8]
    if abs(denominator) < 1e-12:
        raise ValueError("point maps to infinity")
    return ((h[0] * point[0] + h[1] * point[1] + h[2]) / denominator, (h[3] * point[0] + h[4] * point[1] + h[5]) / denominator)


def target_features(image: Image, target: FiducialTarget) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Known plane points and their observed image positions."""
    registration = register(image, target)
    if not registration.valid:
        raise ValueError(f"cannot calibrate: {registration.reason}")
    plane = list(target.corners)
    observed = list(registration.corners_px)
    # Direction bar: the small neutral blob nearest the top edge.
    dark = [
        blob
        for blob in find_blobs(image, "dark", min_area=6, max_blobs=24)
        if blob.area < 0.05 * image.width * image.height and not blob.touches_border
    ]
    corners = sorted(dark[:4], key=lambda blob: blob.area)
    top_left = corners[0]
    candidates = [
        blob
        for blob in dark
        if blob not in corners and blob.area < 0.6 * top_left.area
    ]
    if candidates:
        bar = min(candidates, key=lambda blob: abs(blob.centroid_y - (top_left.centroid_y + registration.corners_px[1][1]) / 2.0))
        plane.append(target.bar_center_mm)
        observed.append((bar.centroid_x, bar.centroid_y))
    # Keep-out box corners from the blue outline's bounding box.
    blue = find_blobs(image, "blue", min_area=8, max_blobs=8)
    if blue:
        min_x = min(blob.min_x for blob in blue)
        max_x = max(blob.max_x for blob in blue)
        min_y = min(blob.min_y for blob in blue)
        max_y = max(blob.max_y for blob in blue)
        centre_x, centre_y = target.keep_out_center_mm
        half_x, half_y = target.keep_out_half_mm
        for plane_point, image_point in (
            ((centre_x - half_x, centre_y - half_y), (min_x, min_y)),
            ((centre_x + half_x, centre_y - half_y), (max_x, min_y)),
            ((centre_x + half_x, centre_y + half_y), (max_x, max_y)),
            ((centre_x - half_x, centre_y + half_y), (min_x, max_y)),
        ):
            plane.append(plane_point)
            observed.append((float(image_point[0]), float(image_point[1])))
    return plane, observed


def fit_radial(plane: Sequence[tuple[float, float]], observed: Sequence[tuple[float, float]], *, centre: tuple[float, float], scale: float, k_range: float = 0.6, steps: int = 241) -> RadialCalibration:
    """Grid-search k, fitting a homography at each value, then refine locally."""
    if len(plane) < 5:
        raise ValueError("radial calibration needs at least five points")

    def residual(k: float) -> tuple[float, tuple[float, ...]]:
        corrected = [undistort(point, k, centre, scale) for point in observed]
        h = homography_ls(plane, corrected)
        total = 0.0
        for plane_point, image_point in zip(plane, corrected):
            total += math.dist(_apply(h, plane_point), image_point) ** 2
        return math.sqrt(total / len(plane)), h

    best_k = 0.0
    best = residual(0.0)
    step = k_range / max(1, steps - 1)
    for index in range(steps):
        k = -k_range + index * step
        value = residual(k)
        if value[0] < best[0]:
            best = value
            best_k = k
    # Local refinement around the grid minimum.
    span = step
    for _ in range(30):
        span *= 0.5
        for candidate in (best_k - span, best_k + span):
            value = residual(candidate)
            if value[0] < best[0]:
                best = value
                best_k = candidate
    return RadialCalibration(best_k, best[1], best[0], len(plane), centre, scale)


def calibrate(image: Image, target: FiducialTarget) -> RadialCalibration:
    centre = (image.width / 2.0, image.height / 2.0)
    scale = max(image.width, image.height) / 2.0
    plane, observed = target_features(image, target)
    return fit_radial(plane, observed, centre=centre, scale=scale)


def undistort_image(image: Image, calibration: RadialCalibration) -> Image:
    """Resample the image through the inverse radial model."""
    out = Image(image.width, image.height)
    for y in range(image.height):
        for x in range(image.width):
            sx, sy = undistort((x, y), calibration.k, calibration.centre, calibration.scale)
            ix, iy = int(round(sx)), int(round(sy))
            if 0 <= ix < image.width and 0 <= iy < image.height:
                out.set(x, y, image.get(ix, iy))
    return out

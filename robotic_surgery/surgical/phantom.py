"""A synthetic camera view of the printed phantom.

The renderer exists so the perception path can be exercised without a physical
camera: it takes a plane-to-image homography (the "camera"), warps the printed
target into the image, and draws the tip marker at a requested plane position.
The tracker never sees the homography; it has to recover the geometry from the
markers, which is what makes the test meaningful.

A rendered image is not a photograph. Real images bring lens distortion, motion
blur, uneven light and marker wear, none of which are modelled here.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .perception import FiducialTarget, Image, apply_homography, homography


@dataclass(frozen=True)
class CameraView:
    """Plane-to-image homography plus image size, i.e. one synthetic camera."""

    image_points: tuple[tuple[float, float], ...]
    width: int = 320
    height: int = 240

    def matrix(self, target: FiducialTarget) -> tuple[float, ...]:
        return homography(list(target.corners), list(self.image_points))

    def project(self, target: FiducialTarget, point_mm: tuple[float, float]) -> tuple[float, float]:
        return apply_homography(self.matrix(target), point_mm)


def render_phantom(
    target: FiducialTarget,
    view: CameraView,
    tip_mm: tuple[float, float],
    *,
    background: tuple[int, int, int] = (40, 42, 46),
) -> Image:
    """Render the target, its printed keep-out box, and the tip marker."""
    image = Image(view.width, view.height)
    for y in range(view.height):
        for x in range(view.width):
            image.set(x, y, background)
    plane_to_image = view.matrix(target)
    image_to_plane = homography(list(view.image_points), list(target.corners))
    half = target.marker_mm / 2.0
    keep_center = target.keep_out_center_mm
    keep_half = target.keep_out_half_mm
    for y in range(view.height):
        for x in range(view.width):
            try:
                px, py = apply_homography(image_to_plane, (x, y))
            except ValueError:
                continue
            inside_sheet = 0.0 <= px <= target.width_mm and 0.0 <= py <= target.height_mm
            if not inside_sheet:
                continue
            color = (248, 246, 240)
            for index, (corner_x, corner_y) in enumerate(target.corners):
                size = target.corner_size(index) / 2.0
                if abs(px - corner_x) <= size and abs(py - corner_y) <= size:
                    color = (12, 12, 14)
                    break
            if abs(px - target.bar_center_mm[0]) <= target.bar_size_mm[0] / 2.0 and abs(py - target.bar_center_mm[1]) <= target.bar_size_mm[1] / 2.0:
                color = (12, 12, 14)
            if abs(px - keep_center[0]) <= keep_half[0] and abs(py - keep_center[1]) <= keep_half[1]:
                edge = (
                    abs(abs(px - keep_center[0]) - keep_half[0]) < 0.6
                    or abs(abs(py - keep_center[1]) - keep_half[1]) < 0.6
                )
                color = (40, 80, 220) if edge else color
            image.set(x, y, color)
    marker_px = view.project(target, tip_mm)
    radius = max(3, int(round(2.2 * math_scale(view, target))))
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx * dx + dy * dy <= radius * radius:
                image.set(int(round(marker_px[0])) + dx, int(round(marker_px[1])) + dy, (220, 30, 30))
    return image


def math_scale(view: CameraView, target: FiducialTarget) -> float:
    """Approximate pixels per millimetre, used only to size the tip marker."""
    try:
        a = view.project(target, (0.0, 0.0))
        b = view.project(target, (10.0, 0.0))
        c = view.project(target, (0.0, 10.0))
    except ValueError:
        return 1.0
    return (abs(b[0] - a[0]) + abs(c[1] - a[1])) / 20.0


def save(image: Image, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(image.to_png())
    return target

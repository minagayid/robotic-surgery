"""Degradations that approximate what a photograph contains, and a robustness run.

These are synthetic approximations, not camera physics: a box blur is not lens
defocus, a radial warp is not a calibrated lens model, and a linear gradient is
not a light. They exist to find the failure envelope of the tracker before a
printed page is photographed, and the report says which cases fail closed.

Every function is deterministic: the same image and seed produce the same result,
so a robustness run can be replayed.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Callable, Sequence

from .perception import FiducialTarget, Image, apply_homography, homography, track_tip
from .distortion import calibrate as calibrate_radial
from .phantom import CameraView, render_phantom

Color = tuple[int, int, int]


def _clamp(value: float) -> int:
    return 0 if value < 0 else 255 if value > 255 else int(value)


def gaussian_noise(image: Image, sigma: float, seed: int = 0) -> Image:
    """Additive Gaussian sensor noise per channel."""
    rng = random.Random(seed)
    out = Image(image.width, image.height)
    out.pixels = bytearray(image.pixels)
    for index in range(0, len(out.pixels), 3):
        for channel in range(3):
            out.pixels[index + channel] = _clamp(out.pixels[index + channel] + rng.gauss(0.0, sigma))
    return out


def box_blur(image: Image, radius: int) -> Image:
    """A square box blur; radius 1 is a 3x3 average."""
    if radius < 1:
        return image
    out = Image(image.width, image.height)
    width, height = image.width, image.height
    source = image.pixels
    for y in range(height):
        for x in range(width):
            r = g = b = count = 0
            for dy in range(-radius, radius + 1):
                ny = y + dy
                if not 0 <= ny < height:
                    continue
                row = ny * width
                for dx in range(-radius, radius + 1):
                    nx = x + dx
                    if not 0 <= nx < width:
                        continue
                    index = (row + nx) * 3
                    r += source[index]
                    g += source[index + 1]
                    b += source[index + 2]
                    count += 1
            index = (y * width + x) * 3
            out.pixels[index] = r // count
            out.pixels[index + 1] = g // count
            out.pixels[index + 2] = b // count
    return out


def uneven_lighting(image: Image, strength: float, *, direction: str = "horizontal") -> Image:
    """A linear brightness gradient, as a lamp on one side of the page."""
    out = Image(image.width, image.height)
    out.pixels = bytearray(image.pixels)
    width, height = image.width, image.height
    for y in range(height):
        for x in range(width):
            fraction = (x / max(1, width - 1)) if direction == "horizontal" else (y / max(1, height - 1))
            gain = 1.0 + strength * (fraction - 0.5) * 2.0
            index = (y * width + x) * 3
            for channel in range(3):
                out.pixels[index + channel] = _clamp(out.pixels[index + channel] * gain)
    return out


def vignette(image: Image, strength: float) -> Image:
    """Radial falloff towards the corners."""
    out = Image(image.width, image.height)
    out.pixels = bytearray(image.pixels)
    cx, cy = image.width / 2.0, image.height / 2.0
    maximum = math.hypot(cx, cy)
    for y in range(image.height):
        for x in range(image.width):
            radius = math.hypot(x - cx, y - cy) / maximum
            gain = 1.0 - strength * radius * radius
            index = (y * image.width + x) * 3
            for channel in range(3):
                out.pixels[index + channel] = _clamp(out.pixels[index + channel] * gain)
    return out


def barrel_distortion(image: Image, k: float) -> Image:
    """Radial lens distortion: sample the source at r(1 + k r^2)."""
    if abs(k) < 1e-9:
        return image
    out = Image(image.width, image.height)
    cx, cy = image.width / 2.0, image.height / 2.0
    maximum = math.hypot(cx, cy)
    for y in range(image.height):
        for x in range(image.width):
            nx, ny = (x - cx) / maximum, (y - cy) / maximum
            radius_squared = nx * nx + ny * ny
            factor = 1.0 + k * radius_squared
            sx = int(round(cx + nx * factor * maximum))
            sy = int(round(cy + ny * factor * maximum))
            if 0 <= sx < image.width and 0 <= sy < image.height:
                out.set(x, y, image.get(sx, sy))
            else:
                out.set(x, y, (0, 0, 0))
    return out


def occlude(image: Image, center: tuple[float, float], size: tuple[float, float], color: Color = (248, 246, 240)) -> Image:
    """Paint a rectangle over part of the scene, as a hand or an instrument would."""
    out = Image(image.width, image.height)
    out.pixels = bytearray(image.pixels)
    x0 = int(round(center[0] - size[0] / 2))
    y0 = int(round(center[1] - size[1] / 2))
    for y in range(y0, y0 + int(round(size[1]))):
        for x in range(x0, x0 + int(round(size[0]))):
            out.set(x, y, color)
    return out


@dataclass(frozen=True)
class RobustnessCase:
    name: str
    description: str
    apply: Callable[[Image], Image]


@dataclass
class RobustnessResult:
    case: str
    trials: int
    valid: int
    failures: list[str]
    errors_mm: list[float]
    corrected_errors_mm: list[float] = field(default_factory=list)

    @property
    def fail_closed(self) -> int:
        return self.trials - self.valid

    def summary(self) -> dict[str, object]:
        ordered = sorted(self.errors_mm)
        def percentile(fraction: float) -> float:
            if not ordered:
                return 0.0
            index = min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))
            return ordered[index]
        return {
            "case": self.case,
            "trials": self.trials,
            "valid": self.valid,
            "fail_closed": self.fail_closed,
            "mean_error_mm": round(sum(ordered) / len(ordered), 3) if ordered else None,
            "p95_error_mm": round(percentile(0.95), 3) if ordered else None,
            "max_error_mm": round(ordered[-1], 3) if ordered else None,
            "failure_reasons": sorted(set(self.failures)),
            "corrected_mean_error_mm": round(sum(self.corrected_errors_mm) / len(self.corrected_errors_mm), 3) if self.corrected_errors_mm else None,
            "corrected_max_error_mm": round(max(self.corrected_errors_mm), 3) if self.corrected_errors_mm else None,
        }


DEFAULT_TIPS = ((30.0, 30.0), (60.0, 40.0), (82.0, 30.0), (95.0, 55.0), (20.0, 70.0))
DEFAULT_VIEWS = (
    CameraView(image_points=((60.0, 45.0), (255.0, 35.0), (265.0, 195.0), (45.0, 185.0))),
    CameraView(image_points=((45.0, 35.0), (270.0, 45.0), (255.0, 200.0), (60.0, 190.0))),
)


def robustness_cases(target: FiducialTarget) -> list[RobustnessCase]:
    """The degradations the parent asked for, each as one named case."""
    return [
        RobustnessCase("clean", "rendered view, no degradation", lambda image: image),
        RobustnessCase("noise_sigma8", "Gaussian sensor noise, sigma 8", lambda image: gaussian_noise(image, 8.0, seed=1)),
        RobustnessCase("noise_sigma20", "Gaussian sensor noise, sigma 20", lambda image: gaussian_noise(image, 20.0, seed=2)),
        RobustnessCase("blur_r1", "box blur, radius 1", lambda image: box_blur(image, 1)),
        RobustnessCase("blur_r2", "box blur, radius 2", lambda image: box_blur(image, 2)),
        RobustnessCase("lighting_30", "linear brightness gradient, 30 percent", lambda image: uneven_lighting(image, 0.3)),
        RobustnessCase("lighting_60", "linear brightness gradient, 60 percent", lambda image: uneven_lighting(image, 0.6)),
        RobustnessCase("vignette_40", "radial vignette, 40 percent", lambda image: vignette(image, 0.4)),
        RobustnessCase("distortion_010", "barrel distortion k=0.10", lambda image: barrel_distortion(image, 0.10)),
        RobustnessCase("distortion_020", "barrel distortion k=0.20", lambda image: barrel_distortion(image, 0.20)),
        RobustnessCase(
            "occlusion_corner",
            "one corner marker half covered",
            lambda image: occlude(image, _marker_pixel(image, target, 1), (60.0, 60.0)),
        ),
        RobustnessCase(
            "occlusion_tip",
            "the tip marker covered",
            lambda image: occlude(image, _marker_pixel(image, target, -1), (26.0, 26.0)),
        ),
    ]


def _marker_pixel(image: Image, target: FiducialTarget, index: int) -> tuple[float, float]:
    """Approximate pixel position of a marker in the rendered view (for occlusion)."""
    from .perception import find_blobs

    if index < 0:
        red = find_blobs(image, "red", min_area=5)
        if red:
            return (red[0].centroid_x, red[0].centroid_y)
        return (image.width / 2.0, image.height / 2.0)
    dark = find_blobs(image, "dark", min_area=20)
    dark = [blob for blob in dark if blob.area < 0.15 * image.width * image.height]
    dark.sort(key=lambda blob: blob.area)
    if len(dark) > index:
        blob = dark[index]
        return (blob.centroid_x, blob.centroid_y)
    return (image.width / 4.0, image.height / 4.0)


def run_robustness(
    target: FiducialTarget | None = None,
    *,
    tips: Sequence[tuple[float, float]] = DEFAULT_TIPS,
    views: Sequence[CameraView] = DEFAULT_VIEWS,
    cases: Sequence[RobustnessCase] | None = None,
) -> list[RobustnessResult]:
    """Track every degraded view and record the error or the fail-closed reason."""
    target = target or FiducialTarget()
    cases = cases or robustness_cases(target)
    results: list[RobustnessResult] = []
    for case in cases:
        errors: list[float] = []
        corrected: list[float] = []
        failures: list[str] = []
        valid = 0
        for view in views:
            for tip in tips:
                image = case.apply(render_phantom(target, view, tip))
                tracked = track_tip(image, target)
                if tracked.valid:
                    valid += 1
                    errors.append(math.dist((tracked.x_mm, tracked.y_mm), tip))
                else:
                    failures.append(tracked.reason)
                # The same frame with a one-parameter radial correction fitted on
                # the printed target, to show what the calibration buys.
                try:
                    calibration = calibrate_radial(image, target)
                    fixed = track_tip(image, target, calibration=calibration)
                except ValueError:
                    continue
                if fixed.valid:
                    corrected.append(math.dist((fixed.x_mm, fixed.y_mm), tip))
        results.append(RobustnessResult(case.name, len(views) * len(tips), valid, failures, errors, corrected))
    return results


def summarize(results: Sequence[RobustnessResult]) -> dict[str, object]:
    return {
        "cases": [result.summary() for result in results],
        "note": (
            "Synthetic degradations of rendered images, not photographs. Passing "
            "these cases does not establish camera readiness."
        ),
    }

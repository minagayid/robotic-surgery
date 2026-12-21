"""Camera pose input: fiducial detection, planar registration, and tip tracking.

This module closes the loop that was open: instead of a pose written into a
procedure pack, the tip position comes from pixels. A printed target with four
dark corner markers defines a plane whose coordinates are known in millimetres;
a homography maps the image onto that plane, and a red marker on the instrument
tip is projected through the same homography to give a position on the phantom.

Two limits are stated here rather than implied:

* the tip is assumed to lie on the phantom plane, because one camera cannot
  recover height from a single view without a known-size target or a second view;
* everything has been exercised on rendered camera images, not on a photograph
  from a physical camera and not on a printed sheet. See ``docs/system/PLAN.md``.

The code is standard library only: PNG decoding, connected components, the
homography solve, and the pose fit are all implemented here so the path runs
anywhere and can be replayed.
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from .linalg import Vec3, solve_linear

Color = tuple[int, int, int]


# --------------------------------------------------------------------- image
class Image:
    """An 8-bit RGB image with a minimal PNG reader and writer."""

    def __init__(self, width: int, height: int, pixels: bytearray | None = None) -> None:
        if width < 1 or height < 1:
            raise ValueError("image dimensions must be positive")
        self.width = width
        self.height = height
        self.pixels = pixels if pixels is not None else bytearray(width * height * 3)

    def get(self, x: int, y: int) -> Color:
        index = (y * self.width + x) * 3
        return (self.pixels[index], self.pixels[index + 1], self.pixels[index + 2])

    def set(self, x: int, y: int, color: Color) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            index = (y * self.width + x) * 3
            self.pixels[index : index + 3] = bytes(color)

    @classmethod
    def from_png(cls, data: bytes) -> "Image":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("not a PNG file")
        position = 8
        width = height = 0
        bit_depth = color_type = 0
        idat = bytearray()
        while position < len(data):
            (length,) = struct.unpack(">I", data[position : position + 4])
            kind = data[position + 4 : position + 8]
            payload = data[position + 8 : position + 8 + length]
            position += 12 + length
            if kind == b"IHDR":
                width, height, bit_depth, color_type = struct.unpack(">IIBB", payload[:10])
            elif kind == b"IDAT":
                idat.extend(payload)
            elif kind == b"IEND":
                break
        if bit_depth != 8:
            raise ValueError("only 8-bit PNG images are supported")
        channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type)
        if channels is None:
            raise ValueError(f"unsupported PNG colour type {color_type}")
        raw = zlib.decompress(bytes(idat))
        stride = width * channels
        out = bytearray(width * height * 3)
        previous = bytearray(stride)
        offset = 0
        for y in range(height):
            filter_type = raw[offset]
            offset += 1
            line = bytearray(raw[offset : offset + stride])
            offset += stride
            if filter_type == 1:
                for i in range(channels, stride):
                    line[i] = (line[i] + line[i - channels]) & 0xFF
            elif filter_type == 2:
                for i in range(stride):
                    line[i] = (line[i] + previous[i]) & 0xFF
            elif filter_type == 3:
                for i in range(stride):
                    left = line[i - channels] if i >= channels else 0
                    line[i] = (line[i] + ((left + previous[i]) >> 1)) & 0xFF
            elif filter_type == 4:
                for i in range(stride):
                    a = line[i - channels] if i >= channels else 0
                    b = previous[i]
                    c = previous[i - channels] if i >= channels else 0
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    predictor = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                    line[i] = (line[i] + predictor) & 0xFF
            elif filter_type != 0:
                raise ValueError(f"unsupported PNG filter {filter_type}")
            for x in range(width):
                source = x * channels
                target = (y * width + x) * 3
                if channels >= 3:
                    out[target : target + 3] = line[source : source + 3]
                else:
                    value = line[source]
                    out[target : target + 3] = bytes((value, value, value))
            previous = line
        return cls(width, height, out)

    @classmethod
    def open(cls, path: str) -> "Image":
        """Load a PNG, or any format Pillow can read when it is installed.

        PNG is decoded here so the core path has no dependency. A phone photo is
        usually JPEG, which needs Pillow; the error says so rather than failing
        with a confusing format error.
        """
        data = Path(path).read_bytes()
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return cls.from_png(data)
        try:
            from PIL import Image as PILImage
        except ImportError as exc:  # pragma: no cover - depends on the environment
            raise ValueError("this image is not a PNG; install Pillow to read JPEG and HEIC photos") from exc
        with PILImage.open(path) as photo:
            rgb = photo.convert("RGB")
            pixels = bytearray(rgb.tobytes())
            return cls(rgb.width, rgb.height, pixels)

    def to_png(self) -> bytes:
        raw = bytearray()
        stride = self.width * 3
        for y in range(self.height):
            raw.append(0)
            raw.extend(self.pixels[y * stride : (y + 1) * stride])
        header = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)

        def chunk(kind: bytes, payload: bytes) -> bytes:
            return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)

        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")


# --------------------------------------------------------------------- blobs
@dataclass(frozen=True)
class Blob:
    label: str
    centroid_x: float
    centroid_y: float
    area: int
    mean_color: Color
    min_x: int = 0
    min_y: int = 0
    max_x: int = 0
    max_y: int = 0

    @property
    def touches_border(self) -> bool:
        return self.min_x <= 0 or self.min_y <= 0

    def to_dict(self) -> dict[str, object]:
        return {
            "label": self.label,
            "centroid": [round(self.centroid_x, 2), round(self.centroid_y, 2)],
            "area": self.area,
            "mean_color": list(self.mean_color),
        }


def white_level(image: "Image") -> float:
    """Brightest common value: the 90th percentile of luminance."""
    histogram = [0] * 256
    for index in range(0, len(image.pixels), 3):
        luminance = int(0.299 * image.pixels[index] + 0.587 * image.pixels[index + 1] + 0.114 * image.pixels[index + 2])
        histogram[luminance] += 1
    total = sum(histogram)
    if total == 0:
        return 255.0
    target = 0.9 * total
    running = 0
    for value, count in enumerate(histogram):
        running += count
        if running >= target:
            return float(value)
    return 255.0


def adaptive_dark_threshold(image: "Image") -> float:
    """A threshold tied to the page's own brightness, not to a fixed number.

    Otsu is the wrong tool here: a printed page is mostly one bright class, so
    Otsu splits the noise instead of the markers. Taking a fraction of the white
    level tracks exposure and uneven light while keeping the markers separate.
    """
    white = white_level(image)
    return max(45.0, min(130.0, 0.40 * white))


def _classify(color: Color, kind: str, dark_threshold: float = 80.0) -> bool:
    r, g, b = color
    if kind == "dark":
        luminance = 0.299 * r + 0.587 * g + 0.114 * b
        spread = max(r, g, b) - min(r, g, b)
        # Printed markers are neutral; coloured print (the blue keep-out box) is
        # not a corner, so saturation is excluded rather than thresholded.
        return luminance < dark_threshold and spread < 70
    if kind == "red":
        return r > 140 and r - g > 55 and r - b > 55
    if kind == "blue":
        return b > 120 and b - r > 40 and b - g > 20
    raise ValueError(f"unknown colour class: {kind}")


def find_blobs(image: Image, kind: str, *, min_area: int = 20, max_blobs: int = 32, dark_threshold: float | None = None) -> list[Blob]:
    """Connected components of one colour class, largest first.

    Dark markers use Otsu's threshold on the image unless one is supplied, so an
    unevenly lit page does not lose half its markers to a fixed cutoff.
    """
    if kind == "dark" and dark_threshold is None:
        dark_threshold = adaptive_dark_threshold(image)
    threshold = 80.0 if dark_threshold is None else dark_threshold
    labels = [-1] * (image.width * image.height)
    blobs: list[Blob] = []
    for y in range(image.height):
        for x in range(image.width):
            index = y * image.width + x
            if labels[index] != -1 or not _classify(image.get(x, y), kind, threshold):
                continue
            stack = [(x, y)]
            labels[index] = len(blobs)
            pixels: list[tuple[int, int]] = []
            while stack:
                cx, cy = stack.pop()
                pixels.append((cx, cy))
                for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                    if 0 <= nx < image.width and 0 <= ny < image.height:
                        neighbour = ny * image.width + nx
                        if labels[neighbour] == -1 and _classify(image.get(nx, ny), kind, threshold):
                            labels[neighbour] = len(blobs)
                            stack.append((nx, ny))
            if len(pixels) < min_area:
                labels[index] = -1
                continue
            total_r = total_g = total_b = 0
            sum_x = sum_y = 0.0
            min_x = min(p[0] for p in pixels)
            min_y = min(p[1] for p in pixels)
            max_x = max(p[0] for p in pixels)
            max_y = max(p[1] for p in pixels)
            for px, py in pixels:
                r, g, b = image.get(px, py)
                total_r += r
                total_g += g
                total_b += b
                sum_x += px
                sum_y += py
            count = len(pixels)
            blobs.append(
                Blob(
                    kind,
                    sum_x / count,
                    sum_y / count,
                    count,
                    (total_r // count, total_g // count, total_b // count),
                    min_x,
                    min_y,
                    max_x,
                    max_y,
                )
            )
    blobs.sort(key=lambda blob: blob.area, reverse=True)
    return blobs[:max_blobs]


# ---------------------------------------------------------------- homography
def homography(source: Sequence[tuple[float, float]], destination: Sequence[tuple[float, float]]) -> tuple[float, ...]:
    """Solve the 8-parameter planar homography from four point pairs."""
    if len(source) != 4 or len(destination) != 4:
        raise ValueError("a homography needs exactly four point pairs")
    rows: list[list[float]] = []
    values: list[float] = []
    for (x, y), (u, v) in zip(source, destination):
        rows.append([x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y])
        values.append(u)
        rows.append([0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y])
        values.append(v)
    h = solve_linear(rows, values)
    return (*h, 1.0)


def apply_homography(h: Sequence[float], point: tuple[float, float]) -> tuple[float, float]:
    x, y = point
    denominator = h[6] * x + h[7] * y + h[8]
    if abs(denominator) < 1e-12:
        raise ValueError("point maps to infinity")
    return ((h[0] * x + h[1] * y + h[2]) / denominator, (h[3] * x + h[4] * y + h[5]) / denominator)


# ------------------------------------------------------------------- target
@dataclass(frozen=True)
class FiducialTarget:
    """The printed target, in phantom-plane millimetres."""

    width_mm: float = 120.0
    height_mm: float = 90.0
    marker_mm: float = 12.0
    keep_out_center_mm: tuple[float, float] = (82.0, 30.0)
    keep_out_half_mm: tuple[float, float] = (8.0, 8.0)
    # The top-left marker is printed smaller and a direction bar sits along the
    # top edge, so the target has a known orientation and the correspondence
    # between printed corners and image blobs is not a guess.
    corner_scale: tuple[float, float, float, float] = (0.55, 1.0, 1.0, 1.0)
    bar_center_mm: tuple[float, float] = (30.0, 12.0)
    bar_size_mm: tuple[float, float] = (5.0, 2.0)

    def corner_size(self, index: int) -> float:
        return self.marker_mm * self.corner_scale[index]

    @property
    def corners(self) -> tuple[tuple[float, float], ...]:
        """Corner centres, clockwise from the top-left in plane coordinates."""
        w, h, m = self.width_mm, self.height_mm, self.marker_mm
        # Inset by a full marker so the printed squares never touch the sheet edge
        # and merge with whatever is behind the sheet.
        return ((m, m), (w - m, m), (w - m, h - m), (m, h - m))

    def to_dict(self) -> dict[str, object]:
        return {
            "width_mm": self.width_mm,
            "height_mm": self.height_mm,
            "marker_mm": self.marker_mm,
            "keep_out_center_mm": list(self.keep_out_center_mm),
            "keep_out_half_mm": list(self.keep_out_half_mm),
            "corners_mm": [list(corner) for corner in self.corners],
        }


@dataclass(frozen=True)
class Registration:
    homography: tuple[float, ...]
    reprojection_error_mm: float
    corners_px: tuple[tuple[float, float], ...]
    valid: bool
    reason: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "valid": self.valid,
            "reprojection_error_mm": round(self.reprojection_error_mm, 4),
            "corners_px": [list(point) for point in self.corners_px],
            "reason": self.reason,
        }


def _signed_area(points: Sequence[tuple[float, float]]) -> float:
    total = 0.0
    for index in range(len(points)):
        x1, y1 = points[index]
        x2, y2 = points[(index + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return total / 2.0


def _order_corners(blobs: Sequence[Blob]) -> list[Blob]:
    """Order four blobs clockwise starting at the one nearest the image origin."""
    cx = sum(blob.centroid_x for blob in blobs) / len(blobs)
    cy = sum(blob.centroid_y for blob in blobs) / len(blobs)
    ordered = sorted(blobs, key=lambda blob: math.atan2(blob.centroid_y - cy, blob.centroid_x - cx))
    # Start from the corner closest to the image origin so the order is stable.
    start = min(range(4), key=lambda i: ordered[i].centroid_x + ordered[i].centroid_y)
    return [ordered[(start + i) % 4] for i in range(4)]


def register(image: Image, target: FiducialTarget, *, min_area: int = 8, max_error_mm: float = 3.0) -> Registration:
    """Find the four corner markers and fit the image-to-phantom homography.

    Correspondence comes from the target's own geometry: the smallest corner is
    the top-left, and the direction bar lies on the line from the top-left corner
    to the top-right one, which identifies the neighbour without guessing. The
    winding then fixes the last two corners, because the image's y axis points
    down while the printed plane's points up.
    """
    identity = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
    raw = find_blobs(image, "dark", min_area=min_area, max_blobs=24)
    blobs = [
        blob
        for blob in raw
        if blob.area < 0.05 * image.width * image.height
        and not blob.touches_border
        and blob.max_x < image.width - 1
        and blob.max_y < image.height - 1
    ]
    if len(blobs) < 4:
        return Registration(identity, math.inf, (), False, "fewer than four corner markers in view")
    if len(blobs) < 5:
        return Registration(identity, math.inf, (), False, "target not fully in view or a marker is occluded")
    corners = sorted(blobs[:4], key=lambda blob: blob.area)
    top_left = corners[0]
    bars = [blob for blob in blobs[4:] if blob.area < 0.6 * top_left.area]
    if not bars:
        return Registration(identity, math.inf, (), False, "orientation bar not found")
    bar = bars[0]
    others = corners[1:]
    best_right = min(others, key=lambda blob: _point_segment_distance(bar.centroid_x, bar.centroid_y, top_left.centroid_x, top_left.centroid_y, blob.centroid_x, blob.centroid_y))
    remaining = [blob for blob in others if blob is not best_right]
    # In the plane the bottom-right corner is the nearer neighbour of the
    # top-right one (66 mm against 116 mm); perspective does not invert that.
    remaining.sort(key=lambda blob: math.hypot(blob.centroid_x - best_right.centroid_x, blob.centroid_y - best_right.centroid_y))
    bottom_right, bottom_left = remaining[0], remaining[1]
    ordered = [top_left, best_right, bottom_right, bottom_left]
    image_points = [(blob.centroid_x, blob.centroid_y) for blob in ordered]
    plane_points = list(target.corners)
    best: Registration | None = None
    try:
        h = homography(plane_points, image_points)
    except ValueError:
        return Registration(identity, math.inf, (), False, "homography solve failed")
    error = sum(math.dist(apply_homography(h, plane), pixel) for plane, pixel in zip(plane_points, image_points)) / 4.0
    best = Registration(h, error, tuple(image_points), True)
    if best is None:
        return Registration(identity, math.inf, (), False, "homography solve failed")
    if best.reprojection_error_mm > max_error_mm:
        return Registration(best.homography, best.reprojection_error_mm, best.corners_px, False, "corner reprojection error above tolerance")
    return best


def _point_segment_distance(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    length_squared = dx * dx + dy * dy
    if length_squared < 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / length_squared))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


# Every refusal above is written for whoever has to act on it. The reason codes
# are the machine's language; the hints are the sentence the person holding the
# phone can read and do something about, which is what decides whether we get a
# usable photo on the first try or the third.
REFUSAL_HINTS: dict[str, str] = {
    # A registration failure says the corners could not be read, not why: a page
    # too far away and a page with a corner cut off look the same to the detector,
    # so the sentence names the action that fixes either one instead of guessing.
    "fewer than four corner markers in view": (
        "The four corner squares could not be read. Fill the picture with the whole page, flat and evenly lit, and retake."
    ),
    "target not fully in view or a marker is occluded": (
        "A corner square could not be read. Keep the whole page inside the picture, fill as much of it as you can, and keep fingers and shadows off the corners."
    ),
    "orientation bar not found": (
        "The page could not be matched to the target. Check it is the 120 x 90 mm sheet printed at 100%, lying flat, and retake."
    ),
    "sheet_too_small_in_frame": (
        "The page is too far away. Move the phone closer so the page fills more of the picture."
    ),
    "view_too_oblique": (
        "The photo is taken at too much of an angle. Hold the phone flat above the page, looking straight down."
    ),
    "target_near_frame_edge": (
        "The page is touching the edge of the picture. Leave a margin of background around the whole sheet."
    ),
    "feature_residual_too_high": (
        "The printed squares do not line up with the target. Check the page is flat and printed at 100% with no scaling."
    ),
    "lens_distortion_detected": (
        "The phone lens is bending the page. Retake from further back so the page fills the picture, or use the main camera."
    ),
    "tip_marker_not_found": (
        "No red dot found. Put one small red dot in the middle of the blue box, in good light."
    ),
    "ambiguous_tip_marker": (
        "More than one red mark is visible. Use a single red dot and keep other red objects out of the picture."
    ),
    "tip_outside_target": (
        "The red dot reads as outside the page. Check that it sits inside the middle box."
    ),
}

# The first problem a person should fix: fixing a far-away page also fixes most
# of what follows from it, so the order runs from the frame outwards.
_HINT_ORDER: tuple[str, ...] = (
    "fewer than four corner markers in view",
    "target not fully in view or a marker is occluded",
    "orientation bar not found",
    "sheet_too_small_in_frame",
    "target_near_frame_edge",
    "view_too_oblique",
    "lens_distortion_detected",
    "feature_residual_too_high",
    "tip_marker_not_found",
    "ambiguous_tip_marker",
    "tip_outside_target",
)

_REASON_WRAPPERS = ("tracking_invalid:", "registration_invalid:", "quality:", "registration:")


def _hint_key(reason: str) -> str:
    """Strip the wrapper prefixes and any numeric suffix from one reason."""
    text = reason.strip()
    stripped = True
    while stripped:
        stripped = False
        for prefix in _REASON_WRAPPERS:
            if text.startswith(prefix):
                text = text[len(prefix) :]
                stripped = True
    return text.split(":", 1)[0].strip()


def explain(reason: str) -> str:
    """Turn a refusal reason into one plain sentence, or "" if it is not one we know."""
    keys = [_hint_key(part) for part in reason.split(",") if part.strip()]
    for key in _HINT_ORDER:
        if key in keys:
            return REFUSAL_HINTS[key]
    return ""


@dataclass(frozen=True)
class QualityReport:
    """Why a frame can or cannot be trusted as a pose."""

    ok: bool
    reasons: tuple[str, ...]
    quad_area_fraction: float
    side_ratio: float
    border_margin_px: float
    feature_residual_px: float
    corners: int
    distortion_k: float = 0.0

    @property
    def message(self) -> str:
        """What to tell the person who took the photo, or "" when the frame is fine."""
        return explain(",".join(self.reasons)) if not self.ok else ""

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "reasons": list(self.reasons),
            "message": self.message,
            "quad_area_fraction": round(self.quad_area_fraction, 4),
            "side_ratio": round(self.side_ratio, 3),
            "border_margin_px": round(self.border_margin_px, 2),
            "feature_residual_px": round(self.feature_residual_px, 3),
            "corners": self.corners,
            "distortion_k": round(self.distortion_k, 4),
        }


def _quad_metrics(points: Sequence[tuple[float, float]], width: int, height: int) -> tuple[float, float, float]:
    """Area fraction, opposite-side ratio, and distance to the nearest frame edge."""
    tl, tr, br, bl = points
    area = abs(_signed_area(points))
    top = math.dist(tl, tr)
    bottom = math.dist(bl, br)
    left = math.dist(tl, bl)
    right = math.dist(tr, br)
    sides = [top, bottom, left, right]
    ratio = max(sides) / max(1e-6, min(sides))
    margin = min(min(x for x, _ in points), min(y for _, y in points), min(width - 1 - x for x, _ in points), min(height - 1 - y for _, y in points))
    return area / float(width * height), ratio, margin


def assess(image: Image, target: FiducialTarget, *, max_side_ratio: float = 2.0, min_area_fraction: float = 0.05, min_border_margin_px: float = 3.0, max_residual_px: float = 2.0) -> QualityReport:
    """Gate a frame before its pose is used.

    A pose with a large residual is worse than no pose: it looks like a
    measurement. These gates refuse an oblique view, a cropped or off-frame
    sheet, and any frame whose printed features do not fit the target.
    """
    registration = register(image, target)
    if not registration.valid:
        return QualityReport(False, (f"registration:{registration.reason}",), 0.0, math.inf, 0.0, math.inf, len(registration.corners_px))
    corners = list(registration.corners_px)
    area_fraction, side_ratio, margin = _quad_metrics(corners, image.width, image.height)
    plane_points, observed_points = _printed_features(image, target, registration)
    residual = 0.0
    if len(plane_points) > 4:
        total = 0.0
        for plane_point, image_point in zip(plane_points, observed_points):
            total += math.dist(apply_homography(registration.homography, plane_point), image_point) ** 2
        residual = math.sqrt(total / len(plane_points))
    reasons: list[str] = []
    if area_fraction < min_area_fraction:
        reasons.append("sheet_too_small_in_frame")
    if side_ratio > max_side_ratio:
        reasons.append("view_too_oblique")
    if margin < min_border_margin_px:
        reasons.append("target_near_frame_edge")
    distortion_k = 0.0
    if residual > 1.0:
        # A residual that a single radial term explains is lens distortion, not a
        # bad fit: the pose is refused until the frame is corrected.
        from .distortion import calibrate as fit_radial

        try:
            distortion_k = fit_radial(image, target).k
        except ValueError:
            distortion_k = 0.0
        if abs(distortion_k) > 0.03:
            reasons.append(f"lens_distortion_detected:{distortion_k:.3f}")
    if residual > max_residual_px:
        reasons.append(f"feature_residual_too_high:{residual:.1f}px")
    return QualityReport(not reasons, tuple(reasons), area_fraction, side_ratio, margin, residual, len(corners), distortion_k)


def _printed_features(image: Image, target: FiducialTarget, registration: Registration) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Corner, bar and keep-out box points, with their plane coordinates."""
    plane = list(target.corners)
    observed = list(registration.corners_px)
    dark = [
        blob
        for blob in find_blobs(image, "dark", min_area=6, max_blobs=24)
        if blob.area < 0.05 * image.width * image.height and not blob.touches_border
    ]
    corners = sorted(dark[:4], key=lambda blob: blob.area)
    if len(corners) == 4:
        top_left = corners[0]
        candidates = [blob for blob in dark if blob not in corners and blob.area < 0.6 * top_left.area]
        if candidates:
            bar = min(candidates, key=lambda blob: abs(blob.centroid_y - (registration.corners_px[0][1] + registration.corners_px[1][1]) / 2.0))
            plane.append(target.bar_center_mm)
            observed.append((bar.centroid_x, bar.centroid_y))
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


@dataclass(frozen=True)
class TrackedTip:
    """The tip position on the phantom plane, and whether the pose can be trusted."""

    valid: bool
    x_mm: float = 0.0
    y_mm: float = 0.0
    confidence: float = 0.0
    reason: str = ""
    registration: Registration | None = None

    @property
    def message(self) -> str:
        """Plain-language version of the refusal, for whoever took the photo."""
        return explain(self.reason) if not self.valid else ""

    def to_dict(self) -> dict[str, object]:
        return {
            "valid": self.valid,
            "x_mm": round(self.x_mm, 3),
            "y_mm": round(self.y_mm, 3),
            "confidence": round(self.confidence, 3),
            "reason": self.reason,
            "message": self.message,
            "registration": self.registration.to_dict() if self.registration else None,
        }


def track_tip(image: Image, target: FiducialTarget, *, min_area: int = 12, calibration=None, max_residual_px: float = 2.0) -> TrackedTip:
    if calibration is not None:
        return _track_calibrated(image, target, calibration, min_area=min_area)
    quality = assess(image, target, max_residual_px=max_residual_px)
    if not quality.ok:
        return TrackedTip(False, reason="quality:" + ",".join(quality.reasons))
    """Detect the tip marker and project it onto the phantom plane."""
    registration = register(image, target)
    if not registration.valid:
        return TrackedTip(False, reason=f"registration_invalid:{registration.reason}", registration=registration)
    markers = find_blobs(image, "red", min_area=min_area, max_blobs=8)
    if not markers:
        return TrackedTip(False, reason="tip_marker_not_found", registration=registration)
    if len(markers) > 1:
        largest = markers[0]
        if markers[1].area > 0.5 * largest.area:
            return TrackedTip(False, reason="ambiguous_tip_marker", registration=registration)
    marker = markers[0]
    # The homography maps plane -> image; invert it by re-fitting with the pairs swapped.
    image_points = list(registration.corners_px)
    plane_points = list(target.corners)
    inverse = homography(image_points, plane_points)
    x_mm, y_mm = apply_homography(inverse, (marker.centroid_x, marker.centroid_y))
    inside = 0.0 <= x_mm <= target.width_mm and 0.0 <= y_mm <= target.height_mm
    if not inside:
        return TrackedTip(False, x_mm, y_mm, 0.0, "tip_outside_target", registration)
    confidence = max(0.0, min(1.0, 1.0 - registration.reprojection_error_mm / 3.0))
    return TrackedTip(True, x_mm, y_mm, confidence, "", registration)


def _track_calibrated(image: Image, target: FiducialTarget, calibration, *, min_area: int = 12) -> TrackedTip:
    quality = assess(image, target)
    geometry_reasons = [
        reason
        for reason in quality.reasons
        if not reason.startswith("feature_residual") and not reason.startswith("lens_distortion")
    ]
    if not quality.ok and geometry_reasons:
        return TrackedTip(False, reason="quality:" + ",".join(geometry_reasons))
    markers = find_blobs(image, "red", min_area=min_area, max_blobs=8)
    if not markers:
        return TrackedTip(False, reason="tip_marker_not_found")
    if len(markers) > 1 and markers[1].area > 0.5 * markers[0].area:
        return TrackedTip(False, reason="ambiguous_tip_marker")
    marker = markers[0]
    x_mm, y_mm = calibration.to_plane((marker.centroid_x, marker.centroid_y))
    inside = 0.0 <= x_mm <= target.width_mm and 0.0 <= y_mm <= target.height_mm
    if not inside:
        return TrackedTip(False, x_mm, y_mm, 0.0, "tip_outside_target")
    return TrackedTip(True, x_mm, y_mm, 1.0, "", None)


# ------------------------------------------------------------- robot mapping
@dataclass(frozen=True)
class PhantomCalibration:
    """Rigid map from phantom-plane millimetres to robot coordinates in metres."""

    origin_mm: tuple[float, float] = (0.0, 0.0)
    scale_mm_per_m: float = 1000.0
    rotation_deg: float = 0.0
    height_mm: float = 0.0
    depth_offset_m: float = 0.0

    def to_robot(self, x_mm: float, y_mm: float) -> Vec3:
        angle = math.radians(self.rotation_deg)
        dx = (x_mm - self.origin_mm[0]) / self.scale_mm_per_m
        dy = (y_mm - self.origin_mm[1]) / self.scale_mm_per_m
        rx = dx * math.cos(angle) - dy * math.sin(angle)
        ry = dx * math.sin(angle) + dy * math.cos(angle)
        # The phantom lies in front of the trocar: plane x is depth, plane y is
        # lateral offset, and the printed sheet sits at the calibration height.
        return (self.depth_offset_m + rx, ry, self.height_mm / 1000.0)

    def to_plane(self, point: Vec3) -> tuple[float, float]:
        angle = math.radians(-self.rotation_deg)
        shifted_x = point[0] - self.depth_offset_m
        rx = shifted_x * math.cos(angle) - point[1] * math.sin(angle)
        ry = shifted_x * math.sin(angle) + point[1] * math.cos(angle)
        return (rx * self.scale_mm_per_m + self.origin_mm[0], ry * self.scale_mm_per_m + self.origin_mm[1])

    def to_dict(self) -> dict[str, object]:
        return {
            "origin_mm": list(self.origin_mm),
            "scale_mm_per_m": self.scale_mm_per_m,
            "rotation_deg": self.rotation_deg,
            "height_mm": self.height_mm,
            "depth_offset_m": self.depth_offset_m,
        }


def keep_out_centre_in_robot(target: FiducialTarget, calibration: PhantomCalibration) -> Vec3:
    return calibration.to_robot(*target.keep_out_center_mm)

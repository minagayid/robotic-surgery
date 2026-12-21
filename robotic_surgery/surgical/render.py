"""Deterministic PNG rendering of a simulated case, using only the standard library.

Two plan views of the work envelope: depth against lateral offset (top panel) and
depth against height (bottom panel). Tissue bodies are filled discs coloured by
kind, protected fixtures are outlined in red, the trocar is the white marker, and
the instrument path runs from dark green (start) to cyan (end). It exists so a
case can be inspected as pixels, not only as numbers.
"""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

Color = tuple[int, int, int]
Clip = tuple[int, int, int, int]


@dataclass
class Canvas:
    width: int
    height: int
    background: Color = (12, 14, 20)

    def __post_init__(self) -> None:
        self.pixels = bytearray(bytes(self.background) * (self.width * self.height))

    def set(self, x: int, y: int, color: Color, clip: Clip | None = None) -> None:
        if clip is not None:
            x0, y0, x1, y1 = clip
            if not (x0 <= x < x1 and y0 <= y < y1):
                return
        if 0 <= x < self.width and 0 <= y < self.height:
            index = (y * self.width + x) * 3
            self.pixels[index : index + 3] = bytes(color)

    def rect(self, x0: int, y0: int, x1: int, y1: int, color: Color) -> None:
        for y in range(max(0, y0), min(self.height, y1)):
            for x in range(max(0, x0), min(self.width, x1)):
                self.set(x, y, color)

    def line(self, x0: int, y0: int, x1: int, y1: int, color: Color, thickness: int = 1, clip: Clip | None = None) -> None:
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        error = dx + dy
        while True:
            for ox in range(-(thickness // 2), thickness // 2 + 1):
                for oy in range(-(thickness // 2), thickness // 2 + 1):
                    self.set(x0 + ox, y0 + oy, color, clip)
            if x0 == x1 and y0 == y1:
                break
            doubled = 2 * error
            if doubled >= dy:
                error += dy
                x0 += sx
            if doubled <= dx:
                error += dx
                y0 += sy

    def circle(self, cx: int, cy: int, radius: int, color: Color, *, fill: bool = True, thickness: int = 1, clip: Clip | None = None) -> None:
        radius = max(1, radius)
        for y in range(-radius, radius + 1):
            for x in range(-radius, radius + 1):
                inside = x * x + y * y <= radius * radius
                if fill and inside:
                    self.set(cx + x, cy + y, color, clip)
                elif not fill and inside and x * x + y * y >= (radius - thickness) * (radius - thickness):
                    self.set(cx + x, cy + y, color, clip)

    def png(self) -> bytes:
        raw = bytearray()
        stride = self.width * 3
        for y in range(self.height):
            raw.append(0)
            raw.extend(self.pixels[y * stride : (y + 1) * stride])
        header = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)

        def chunk(kind: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.png())
        return target


PALETTE = {
    "organ": (176, 74, 74),
    "vessel": (200, 96, 60),
    "duct": (150, 140, 70),
    "bone": (222, 216, 200),
    "nerve": (230, 210, 90),
    "tooth": (238, 232, 214),
    "soft_tissue": (150, 96, 120),
    "wall": (110, 110, 120),
    "mass": (255, 120, 120),
}
FIXTURE = (235, 70, 70)
PATH_START = (30, 120, 70)
PATH_END = (80, 220, 235)
TROCAR = (245, 245, 245)
PANEL = (22, 26, 36)
ENVELOPE = (58, 68, 88)


def _bounds(values: Iterable[float], pad: float) -> tuple[float, float]:
    items = list(values) or [0.0, 0.1]
    low, high = min(items) - pad, max(items) + pad
    if high - low < 1e-3:
        high = low + 1e-3
    return low, high


def render_case(session, path: str | Path, *, width: int = 960, height: int = 660) -> Path:
    """Render the case scene and instrument path to a PNG."""
    patient = session.patient
    model = session.model
    tips = [record.tip for record in patient.history] or [patient.tip()]
    centers = [body.center for body in patient.bodies]
    sample = centers + tips + [model.rcm_world]
    x_low, x_high = _bounds((point[0] for point in sample), 0.008)
    y_low, y_high = _bounds((point[1] for point in sample), 0.012)
    z_low, z_high = _bounds((point[2] for point in sample), 0.012)

    canvas = Canvas(width, height)
    margin = 24
    gap = 16
    panel_height = (height - 2 * margin - gap) // 2

    panels = [
        (margin, margin, width - margin, margin + panel_height, y_low, y_high, 1),
        (margin, margin + panel_height + gap, width - margin, height - margin, z_low, z_high, 2),
    ]
    for x0, y0, x1, y1, low, high, axis in panels:
        clip = (x0, y0, x1, y1)
        canvas.rect(x0, y0, x1, y1, PANEL)
        scale_x = (x1 - x0 - 2) / (x_high - x_low)
        scale_y = (y1 - y0 - 2) / (high - low)

        def to_screen(point: Sequence[float]) -> tuple[int, int]:
            px = x0 + 1 + int((point[0] - x_low) * scale_x)
            py = y1 - 1 - int((point[axis] - low) * scale_y)
            return px, py

        apex = to_screen(model.rcm_world)
        for sign in (-1.0, 1.0):
            angle = model.envelope.max_tilt_rad * sign
            endpoint = list(model.rcm_world)
            endpoint[axis] += model.envelope.max_depth_m * math.sin(angle)
            endpoint[0] = model.rcm_world[0] + model.envelope.max_depth_m * math.cos(angle)
            canvas.line(*apex, *to_screen(endpoint), ENVELOPE, 1, clip)

        for body in patient.bodies:
            center = to_screen(body.center)
            radius = max(2, int(body.radius_m * (scale_x + scale_y) / 2))
            canvas.circle(*center, radius, PALETTE.get(body.kind, (160, 160, 160)), clip=clip)
        for fixture in getattr(session.supervisor.fixtures, "fixtures", ()):
            if hasattr(fixture, "center") and hasattr(fixture, "radius_m"):
                center = to_screen(fixture.center)
                radius = max(3, int(fixture.radius_m * (scale_x + scale_y) / 2))
                canvas.circle(*center, radius, FIXTURE, fill=False, thickness=2, clip=clip)
        count = max(1, len(tips) - 1)
        for index, (a, b) in enumerate(zip(tips, tips[1:])):
            fraction = index / count
            color = (
                int(PATH_START[0] + (PATH_END[0] - PATH_START[0]) * fraction),
                int(PATH_START[1] + (PATH_END[1] - PATH_START[1]) * fraction),
                int(PATH_START[2] + (PATH_END[2] - PATH_START[2]) * fraction),
            )
            canvas.line(*to_screen(a), *to_screen(b), color, 2, clip)
        canvas.circle(*to_screen(model.rcm_world), 4, TROCAR, clip=clip)
        canvas.circle(*to_screen(patient.tip()), 7, (250, 250, 255), fill=False, thickness=2, clip=clip)
    return canvas.save(path)


def render_path(points: Sequence[Sequence[float]], path: str | Path, *, width: int = 800, height: int = 400) -> Path:
    """Render a bare path, used by the verification report and the docs."""
    x_low, x_high = _bounds((point[0] for point in points), 0.005)
    y_low, y_high = _bounds((point[1] for point in points), 0.005)
    canvas = Canvas(width, height)
    margin = 20
    clip = (margin, margin, width - margin, height - margin)
    canvas.rect(*clip, (20, 24, 32))

    def screen(point: Sequence[float]) -> tuple[int, int]:
        px = margin + int((point[0] - x_low) / (x_high - x_low) * (width - 2 * margin))
        py = height - margin - int((point[1] - y_low) / (y_high - y_low) * (height - 2 * margin))
        return px, py

    for a, b in zip(points, points[1:]):
        canvas.line(*screen(a), *screen(b), PATH_END, 2, clip)
    return canvas.save(path)

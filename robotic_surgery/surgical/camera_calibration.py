"""Checkerboard camera calibration without a printed target.

The perception path in ``perception.py`` recovers a pose from a sheet that has
to be printed: its scale comes from the page's own millimetres, so a printer that
scales by 2% moves every number by 2%. This module removes the sheet. It has two
routes, and both were built because the printed page was the thing blocking the
work.

*Simulation.* The checkerboard is rendered into the scene by this module, so the
board's corner positions in the image are known from the camera model that drew
them rather than measured from pixels. Calibrating that board therefore tests
the solver against a known answer: the recovered focal length, principal point
and distortion are compared with the ones used to render, and the reprojection
error is reported both for the exact corners and for the corners after pixel
quantisation. Nothing physical is involved.

*Screen.* The same pattern is displayed on a phone or tablet instead of printed.
A screen is flat to within a fraction of a millimetre, its pixel grid is fixed,
and its geometry does not depend on a printer's scaling or on paper swelling
with humidity - the three things that make a printout a poor target. The one
quantity that is not known in advance is the screen's pixel pitch, so the pattern
is measured once with a ruler across the whole board and that measurement sets
the millimetres per pixel. The method follows the published practice of
calibrating from a pattern shown on an active display rather than on paper, and
the board geometry follows the da Vinci camera-robot calibration work, which uses
a 5 x 7 corner grid with 15 mm squares.

What is measured here is the camera, not the robot. Placing the tool in the
camera frame is the composition of the recovered board pose with the board's
known pose in the robot frame; the module does that composition and reports the
round-trip error in millimetres, which is the number that matters for aiming.

The solver is Zhang's planar method (closed-form intrinsics from homographies,
then a Levenberg-Marquardt bundle over intrinsics, distortion and every view's
pose). NumPy is used for the linear algebra; it is already a dependency of the
package, and the image path still goes through ``perception.Image`` so a
calibration run needs no imaging library.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from .linalg import Transform
from .perception import Image


# ------------------------------------------------------------------- camera
@dataclass(frozen=True)
class CameraModel:
    """A pinhole camera with two radial distortion terms."""

    fx: float
    fy: float
    cx: float
    cy: float
    width: int = 960
    height: int = 720
    k1: float = 0.0
    k2: float = 0.0

    @property
    def matrix(self) -> np.ndarray:
        return np.array([[self.fx, 0.0, self.cx], [0.0, self.fy, self.cy], [0.0, 0.0, 1.0]])

    def distort(self, x: np.ndarray | float, y: np.ndarray | float):
        r2 = np.asarray(x) ** 2 + np.asarray(y) ** 2
        factor = 1.0 + self.k1 * r2 + self.k2 * r2 * r2
        return np.asarray(x) * factor, np.asarray(y) * factor

    def undistort(self, xd: np.ndarray | float, yd: np.ndarray | float, iterations: int = 12):
        """Invert the radial model by fixed-point iteration."""
        x = np.array(xd, dtype=float)
        y = np.array(yd, dtype=float)
        for _ in range(iterations):
            r2 = x * x + y * y
            factor = 1.0 + self.k1 * r2 + self.k2 * r2 * r2
            x = np.asarray(xd) / factor
            y = np.asarray(yd) / factor
        return x, y

    def project(self, point: Sequence[float]) -> tuple[float, float]:
        x, y, z = point
        if abs(z) < 1e-12:
            raise ValueError("point is at the camera centre")
        xd, yd = self.distort(x / z, y / z)
        return (float(self.fx * xd + self.cx), float(self.fy * yd + self.cy))

    def ray(self, u: float, v: float) -> np.ndarray:
        """Unit direction in camera coordinates for a pixel."""
        xd = (u - self.cx) / self.fx
        yd = (v - self.cy) / self.fy
        x, y = self.undistort(xd, yd)
        direction = np.array([float(x), float(y), 1.0])
        return direction / np.linalg.norm(direction)

    def with_terms(self, fx: float, fy: float, cx: float, cy: float, k1: float, k2: float) -> "CameraModel":
        return CameraModel(fx, fy, cx, cy, self.width, self.height, k1, k2)

    @property
    def horizontal_fov_deg(self) -> float:
        return 2.0 * math.degrees(math.atan(self.width / (2.0 * self.fx)))

    def to_dict(self) -> dict[str, object]:
        return {
            "fx": round(self.fx, 4),
            "fy": round(self.fy, 4),
            "cx": round(self.cx, 4),
            "cy": round(self.cy, 4),
            "k1": round(self.k1, 8),
            "k2": round(self.k2, 8),
            "width": self.width,
            "height": self.height,
            "horizontal_fov_deg": round(self.horizontal_fov_deg, 3),
        }


# -------------------------------------------------------------------- board
@dataclass(frozen=True)
class Checkerboard:
    """A square checkerboard, described in millimetres.

    The calibration points are the centres of the black squares rather than the
    corners between them. A centroid is the average of thousands of pixels and
    survives blur, slight defocus and the moire that a screen produces under a
    phone camera, where a corner is a point whose exact position depends on how
    sharply the two edges meet. Both are valid planar point sets for Zhang's
    method; the centroid is the one that stays accurate on a display.
    """

    squares_x: int = 8
    squares_y: int = 6
    square_mm: float = 15.0

    @property
    def width_mm(self) -> float:
        return self.squares_x * self.square_mm

    @property
    def height_mm(self) -> float:
        return self.squares_y * self.square_mm

    def black_cells(self) -> list[tuple[int, int]]:
        return [(i, j) for j in range(self.squares_y) for i in range(self.squares_x) if (i + j) % 2 == 0]

    def black_centres_mm(self) -> list[tuple[float, float]]:
        s = self.square_mm
        return [((i + 0.5) * s, (j + 0.5) * s) for i, j in self.black_cells()]

    def cell_of(self, x_mm: float, y_mm: float) -> tuple[int, int]:
        return (int(math.floor(x_mm / self.square_mm)), int(math.floor(y_mm / self.square_mm)))

    def is_black_cell(self, i: int, j: int) -> bool:
        return (i + j) % 2 == 0

    def to_dict(self) -> dict[str, object]:
        return {
            "squares_x": self.squares_x,
            "squares_y": self.squares_y,
            "square_mm": self.square_mm,
            "width_mm": self.width_mm,
            "height_mm": self.height_mm,
            "calibration_points": len(self.black_centres_mm()),
        }


# --------------------------------------------------------------- rendering
def _to_array(image: Image) -> np.ndarray:
    return np.frombuffer(bytes(image.pixels), dtype=np.uint8).reshape(image.height, image.width, 3).copy()


def _from_array(array: np.ndarray) -> Image:
    height, width = array.shape[:2]
    image = Image(width, height)
    image.pixels[:] = np.clip(array, 0, 255).astype(np.uint8).reshape(-1).tobytes()
    return image


def _blur(array: np.ndarray, radius: int) -> np.ndarray:
    """Separable box blur, so a rendered frame is not sharper than a real one."""
    if radius < 1:
        return array
    out = array.astype(float)
    for axis in (0, 1):
        pad = [(0, 0)] * out.ndim
        pad[axis] = (radius + 1, radius)
        padded = np.pad(out, pad, mode="edge")
        cumulative = np.cumsum(padded, axis=axis)
        size = 2 * radius + 1
        upper = np.take(cumulative, np.arange(size, cumulative.shape[axis]), axis=axis)
        lower = np.take(cumulative, np.arange(0, cumulative.shape[axis] - size), axis=axis)
        out = (upper - lower) / size
    return out


def render_checkerboard(
    camera: CameraModel,
    board: Checkerboard,
    pose: Transform,
    *,
    blur_px: int = 0,
    margin_squares: float = 1.0,
    background: int = 60,
    noise: float = 0.0,
    seed: int = 7,
) -> Image:
    """Draw the board as a camera would see it from ``pose`` (board to camera).

    Rendering through the camera model rather than through a homography is what
    makes the simulation honest: the image carries the same radial distortion the
    solver is expected to recover, so recovering it is a test rather than a
    tautology.
    """
    rotation = np.array(pose.rotation, dtype=float)
    translation = np.array(pose.translation, dtype=float)
    us = np.arange(camera.width, dtype=float)
    vs = np.arange(camera.height, dtype=float)
    grid_u, grid_v = np.meshgrid(us, vs)
    xd = (grid_u - camera.cx) / camera.fx
    yd = (grid_v - camera.cy) / camera.fy
    x, y = camera.undistort(xd, yd)
    directions = np.stack([x, y, np.ones_like(x)], axis=-1)
    # Camera-from-board rotation applied to the ray: rd = R^T d, and rt = R^T t.
    rd = directions @ rotation
    rt = translation @ rotation
    with np.errstate(divide="ignore", invalid="ignore"):
        scale = rt[2] / rd[..., 2]
    px = scale * rd[..., 0] - rt[0]
    py = scale * rd[..., 1] - rt[1]
    inside = (
        np.isfinite(px)
        & np.isfinite(py)
        & (scale > 0)
        & (px >= 0)
        & (px <= board.width_mm)
        & (py >= 0)
        & (py <= board.height_mm)
    )
    # A white margin round the board, because a black square that touches the
    # edge of the sheet merges with whatever is behind it. On a display the
    # margin is what keeps every square a separate object for the detector.
    margin = margin_squares * board.square_mm
    on_sheet = (
        np.isfinite(px)
        & np.isfinite(py)
        & (scale > 0)
        & (px >= -margin)
        & (px <= board.width_mm + margin)
        & (py >= -margin)
        & (py <= board.height_mm + margin)
    )
    i = np.floor(np.where(inside, px, -1.0) / board.square_mm).astype(int)
    j = np.floor(np.where(inside, py, -1.0) / board.square_mm).astype(int)
    black = inside & (((i + j) % 2) == 0)
    frame = np.full((camera.height, camera.width, 3), float(background))
    frame[on_sheet] = 235.0
    frame[black] = 20.0
    if blur_px:
        frame = _blur(frame, blur_px)
    if noise:
        generator = np.random.default_rng(seed)
        frame = frame + generator.normal(0.0, noise, frame.shape)
    return _from_array(frame)


def render_screen_photo(
    camera: CameraModel,
    board: Checkerboard,
    pose: Transform,
    *,
    pixels_per_square: int = 272,
    fill_factor: float = 0.86,
    supersample: int = 3,
    blur_px: int = 1,
    noise: float = 3.0,
    margin_squares: float = 1.0,
    background: int = 55,
    seed: int = 5,
) -> Image:
    """A frame of the board *on a display*, with the display's pixel grid in it.

    A rendered board is flat colour; a screen is thousands of small emitters with
    dark gaps between them, and at this distance one display pixel covers a
    fraction of a camera pixel. That is what makes moire, and moire is the one
    failure a screen adds over paper. The frame is therefore sampled several
    times per camera pixel and the grid is applied per sample, then the samples
    are averaged - the same aliasing a real sensor would produce, rather than an
    average of an already-smooth image.
    """
    step = max(1, int(supersample))
    width, height = camera.width * step, camera.height * step
    rotation = np.array(pose.rotation, dtype=float)
    translation = np.array(pose.translation, dtype=float)
    us = (np.arange(width, dtype=float) + 0.5) / step - 0.5
    vs = (np.arange(height, dtype=float) + 0.5) / step - 0.5
    grid_u, grid_v = np.meshgrid(us, vs)
    xd = (grid_u - camera.cx) / camera.fx
    yd = (grid_v - camera.cy) / camera.fy
    x, y = camera.undistort(xd, yd)
    directions = np.stack([x, y, np.ones_like(x)], axis=-1)
    rd = directions @ rotation
    rt = translation @ rotation
    with np.errstate(divide="ignore", invalid="ignore"):
        scale = rt[2] / rd[..., 2]
    px = scale * rd[..., 0] - rt[0]
    py = scale * rd[..., 1] - rt[1]
    margin = margin_squares * board.square_mm
    on_sheet = (
        np.isfinite(px)
        & np.isfinite(py)
        & (scale > 0)
        & (px >= -margin)
        & (px <= board.width_mm + margin)
        & (py >= -margin)
        & (py <= board.height_mm + margin)
    )
    inside = on_sheet & (px >= 0) & (px <= board.width_mm) & (py >= 0) & (py <= board.height_mm)
    i = np.floor(np.where(inside, px, -1.0) / board.square_mm).astype(int)
    j = np.floor(np.where(inside, py, -1.0) / board.square_mm).astype(int)
    black = inside & (((i + j) % 2) == 0)
    frame = np.full((height, width), float(background))
    frame[on_sheet] = 235.0
    frame[black] = 6.0
    # The display's own grid: each emitter covers part of its cell, and the gap
    # between cells is dark. On a real screen this is invisible to the eye and
    # not invisible to a camera that samples it at a different rate.
    pitch = board.square_mm / pixels_per_square
    if pitch > 0:
        across = np.abs((px / pitch) - np.round(px / pitch))
        down = np.abs((py / pitch) - np.round(py / pitch))
        gap = (across > 0.5 * fill_factor) | (down > 0.5 * fill_factor)
        frame = np.where(on_sheet & gap, frame * 0.35, frame)
    frame = frame.reshape(camera.height, step, camera.width, step).mean(axis=(1, 3))
    frame = np.repeat(frame[:, :, None], 3, axis=2)
    if blur_px:
        frame = _blur(frame, blur_px)
    if noise:
        generator = np.random.default_rng(seed)
        frame = frame + generator.normal(0.0, noise, frame.shape)
    return _from_array(frame)


# --------------------------------------------------------------- detection
@dataclass(frozen=True)
class Detection:
    """One black square seen in an image: its pixel centroid and lattice cell."""

    u: float
    v: float
    area: int
    lattice: tuple[int, int] = (0, 0)


def _runs_labels(mask: np.ndarray) -> list[tuple[int, int, int, int, float, float, int]]:
    """Four-connected components via row runs and union-find.

    A pixel-by-pixel flood fill in Python is too slow for a 720p frame, and the
    number of runs per row is small, so runs plus a union-find pass is both short
    and fast.
    """
    height, width = mask.shape
    parent: list[int] = []

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    runs: list[tuple[int, int, int, int]] = []  # row, start, end, label
    previous: list[tuple[int, int, int]] = []  # start, end, label
    for y in range(height):
        row = mask[y]
        if not row.any():
            previous = []
            continue
        edges = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
        starts = np.flatnonzero(edges == 1)
        ends = np.flatnonzero(edges == -1)
        current: list[tuple[int, int, int]] = []
        for start, end in zip(starts, ends):
            label = len(parent)
            parent.append(label)
            current.append((int(start), int(end), label))
            runs.append((y, int(start), int(end), label))
        for start, end, label in current:
            for pstart, pend, plabel in previous:
                if start < pend and pstart < end:
                    union(label, plabel)
        previous = current
    components: dict[int, list] = {}
    for y, start, end, label in runs:
        root = find(label)
        entry = components.setdefault(root, [0, 0.0, 0.0, width, height, 0, 0])
        length = end - start
        entry[0] += length
        entry[1] += length * (start + end - 1) / 2.0
        entry[2] += length * y
        entry[3] = min(entry[3], start)
        entry[4] = min(entry[4], y)
        entry[5] = max(entry[5], end - 1)
        entry[6] = max(entry[6], y)
    return [(area, sx / area, sy / area, min_x, min_y, max_x, max_y) for area, sx, sy, min_x, min_y, max_x, max_y in components.values()]


def _lattice_basis(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Two shortest lattice steps from the point set, by voting over neighbours."""
    differences = points[:, None, :] - points[None, :, :]
    distances = np.linalg.norm(differences, axis=-1)
    np.fill_diagonal(distances, np.inf)
    steps = []
    for index in range(len(points)):
        order = np.argsort(distances[index])[:3]
        for neighbour in order:
            vector = differences[index, neighbour]
            if np.linalg.norm(vector) > 0:
                steps.append(vector)
    steps = np.array(steps)
    lengths = np.linalg.norm(steps, axis=1)
    if len(steps) == 0:
        raise ValueError("no lattice steps found")
    # Keep the shortest half: those are the nearest-neighbour steps, one per axis.
    keep = lengths <= np.percentile(lengths, 50)
    steps = steps[keep]
    angles = np.arctan2(steps[:, 1], steps[:, 0])
    # Cluster by direction, then take the longest vector in each of the two
    # dominant opposite pairs.
    bins: dict[int, list[int]] = {}
    for index, angle in enumerate(angles):
        key = int(round(math.degrees(angle) / 20.0))
        bins.setdefault(key, []).append(index)
    ranked = sorted(bins.values(), key=len, reverse=True)
    if len(ranked) < 2:
        raise ValueError("lattice is not two-dimensional")
    first = steps[ranked[0]].mean(axis=0)
    second = None
    for group in ranked[1:]:
        candidate = steps[group].mean(axis=0)
        cross = float(first[0] * candidate[1] - first[1] * candidate[0])
        if abs(cross) > 0.35 * float(np.linalg.norm(first) * np.linalg.norm(candidate)):
            second = candidate
            break
    if second is None:
        raise ValueError("lattice basis vectors are parallel")
    return first, second


def detect_black_centres(image: Image, *, min_area_fraction: float = 0.0002) -> list[Detection]:
    """Find the black squares in a frame and give each a lattice coordinate.

    The lattice is a labelling, not a measurement: the two step vectors are
    recovered from the image itself and every centroid is snapped to the nearest
    integer cell. Which cell is called (0, 0) and which way the axes run does not
    matter for the camera's intrinsics - a relabelling of the plane is absorbed
    by that view's pose - so no orientation marker is needed to calibrate.
    """
    array = _to_array(image).astype(float)
    luminance = array @ np.array([0.299, 0.587, 0.114])
    low, high = np.percentile(luminance, 5), np.percentile(luminance, 95)
    if high - low < 30:
        return []
    # A threshold a little below the midpoint matters: a blurred edge between a
    # black and a white square passes through the midpoint, and at the one-pixel
    # diagonal where two black squares meet, that bridge would join them into a
    # single component. Eroding once removes any remaining one-pixel bridge
    # without moving the centroid of a square, which is symmetric.
    threshold = low + 0.40 * (high - low)
    mask = luminance < threshold
    mask = mask & np.roll(mask, 1, axis=0) & np.roll(mask, -1, axis=0) & np.roll(mask, 1, axis=1) & np.roll(mask, -1, axis=1)
    mask[0, :] = mask[-1, :] = False
    mask[:, 0] = mask[:, -1] = False
    minimum = max(16, int(min_area_fraction * image.width * image.height))
    blobs = [blob for blob in _runs_labels(mask) if blob[0] >= minimum]
    if len(blobs) < 6:
        return []
    # A component that runs into the frame edge is the room, not a square.
    blobs = [blob for blob in blobs if blob[3] > 1 and blob[4] > 1 and blob[5] < image.width - 2 and blob[6] < image.height - 2]
    if len(blobs) < 6:
        return []
    areas = np.array([blob[0] for blob in blobs], dtype=float)
    median = float(np.median(areas))
    blobs = [blob for blob in blobs if 0.12 * median <= blob[0] <= 8.0 * median]
    if len(blobs) < 6:
        return []
    points = np.array([[blob[1], blob[2]] for blob in blobs], dtype=float)
    try:
        e1, e2 = _lattice_basis(points)
    except ValueError:
        return []
    basis = np.column_stack([e1, e2])
    determinant = abs(float(np.linalg.det(basis)))
    if determinant < 1e-9:
        return []
    # In this lattice every point owns two square-sized cells, one black and one
    # white, so a square's area is half the lattice cell. Perspective makes the
    # near squares much larger than the far ones, which is why the area gate is
    # this loose and the lattice residual does the real rejecting.
    expected = 0.5 * determinant
    keep = [index for index, blob in enumerate(blobs) if 0.25 * expected <= blob[0] <= 4.0 * expected]
    if len(keep) < 6:
        return []
    blobs = [blobs[index] for index in keep]
    points = points[keep]
    try:
        e1, e2 = _lattice_basis(points)
    except ValueError:
        return []
    basis = np.column_stack([e1, e2])
    if abs(float(np.linalg.det(basis))) < 1e-9:
        return []
    inverse = np.linalg.inv(basis)
    origin = points[np.argmin(np.linalg.norm(points - points.mean(axis=0), axis=1))]
    cells = (points - origin) @ inverse.T
    rounded = np.round(cells).astype(int)
    residual = np.linalg.norm(cells - rounded, axis=1)
    keep = residual < 0.25
    if keep.sum() < 6:
        return []
    detections = [
        Detection(float(points[index][0]), float(points[index][1]), int(blobs[index][0]), (int(rounded[index][0]), int(rounded[index][1])))
        for index in range(len(blobs))
        if keep[index]
    ]
    if len({detection.lattice for detection in detections}) != len(detections):
        return []
    return detections


# ------------------------------------------------------------------ solver
def _normalise(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    centroid = points.mean(axis=0)
    shifted = points - centroid
    mean_distance = np.mean(np.linalg.norm(shifted, axis=1))
    scale = math.sqrt(2.0) / mean_distance if mean_distance > 1e-12 else 1.0
    matrix = np.array([[scale, 0.0, -scale * centroid[0]], [0.0, scale, -scale * centroid[1]], [0.0, 0.0, 1.0]])
    homogeneous = np.column_stack([points, np.ones(len(points))]) @ matrix.T
    return homogeneous, matrix


def homography_dlt(source: np.ndarray, destination: np.ndarray) -> np.ndarray:
    """Least-squares planar homography from >= 4 point pairs."""
    if len(source) < 4:
        raise ValueError("a homography needs at least four point pairs")
    src, src_matrix = _normalise(source)
    dst, dst_matrix = _normalise(destination)
    rows = []
    for (x, y, _), (u, v, _) in zip(src, dst):
        rows.append([x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y, -u])
        rows.append([0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y, -v])
    _, _, vt = np.linalg.svd(np.array(rows))
    h = vt[-1].reshape(3, 3)
    h = np.linalg.inv(dst_matrix) @ h @ src_matrix
    if abs(h[2, 2]) < 1e-12:
        raise ValueError("degenerate homography")
    return h / h[2, 2]


def _rodrigues(vector: np.ndarray) -> np.ndarray:
    theta = float(np.linalg.norm(vector))
    if theta < 1e-12:
        return np.eye(3)
    axis = vector / theta
    cross = np.array([[0.0, -axis[2], axis[1]], [axis[2], 0.0, -axis[0]], [-axis[1], axis[0], 0.0]])
    return np.eye(3) + math.sin(theta) * cross + (1.0 - math.cos(theta)) * (cross @ cross)


def _rotation_vector(matrix: np.ndarray) -> np.ndarray:
    trace = float(np.trace(matrix))
    cosine = max(-1.0, min(1.0, (trace - 1.0) / 2.0))
    theta = math.acos(cosine)
    if theta < 1e-9:
        return np.zeros(3)
    if abs(math.pi - theta) < 1e-6:
        # Near a half turn the skew part vanishes; recover the axis from R + I.
        candidate = (matrix + np.eye(3)) / 2.0
        axis = np.sqrt(np.maximum(np.diag(candidate), 0.0))
        if matrix[2, 1] - matrix[1, 2] < 0:
            axis[0] = -axis[0]
        axis = axis / (np.linalg.norm(axis) + 1e-12)
        return axis * theta
    axis = np.array([matrix[2, 1] - matrix[1, 2], matrix[0, 2] - matrix[2, 0], matrix[1, 0] - matrix[0, 1]]) / (2.0 * math.sin(theta))
    return axis * theta


def _project_pose(object_points: np.ndarray, rotation: np.ndarray, translation: np.ndarray, camera: CameraModel) -> np.ndarray:
    points = np.asarray(object_points, dtype=float)
    if points.shape[1] == 2:
        points = np.column_stack([points, np.zeros(len(points))])
    rotated = points @ rotation.T + translation
    z = rotated[:, 2]
    xd, yd = camera.distort(rotated[:, 0] / z, rotated[:, 1] / z)
    return np.column_stack([camera.fx * xd + camera.cx, camera.fy * yd + camera.cy])


@dataclass
class ViewResult:
    pose: Transform
    reprojection_px: float
    points: int

    def to_dict(self) -> dict[str, object]:
        return {"reprojection_px": round(self.reprojection_px, 4), "points": self.points, "pose": self.pose.to_dict()}


@dataclass
class CalibrationResult:
    camera: CameraModel
    views: list[ViewResult]
    rms_px: float
    max_px: float
    method: str

    def to_dict(self) -> dict[str, object]:
        return {
            "method": self.method,
            "camera": self.camera.to_dict(),
            "rms_reprojection_px": round(self.rms_px, 4),
            "max_reprojection_px": round(self.max_px, 4),
            "views": [view.to_dict() for view in self.views],
        }


def calibrate(views: Sequence[tuple[np.ndarray, np.ndarray]], image_size: tuple[int, int], *, refine: bool = True) -> CalibrationResult:
    """Zhang's method, then a bundle adjustment over every view.

    ``views`` is a list of (object points in mm, image points in pixels). The
    closed-form step needs at least three views with distinct orientations; the
    bundle step then minimises the reprojection error over intrinsics, two
    distortion terms and each view's pose.
    """
    if len(views) < 3:
        raise ValueError("calibration needs at least three views")
    homographies = [homography_dlt(np.asarray(object_points, dtype=float), np.asarray(image_points, dtype=float)) for object_points, image_points in views]
    rows = []
    for h in homographies:
        h1, h2 = h[:, 0], h[:, 1]
        rows.append(
            [
                h1[0] * h2[0],
                h1[0] * h2[1] + h1[1] * h2[0],
                h1[1] * h2[1],
                h1[2] * h2[0] + h1[0] * h2[2],
                h1[2] * h2[1] + h1[1] * h2[2],
                h1[2] * h2[2],
            ]
        )
        rows.append(
            [
                h1[0] * h1[0] - h2[0] * h2[0],
                h1[0] * h1[1] + h1[1] * h1[0] - (h2[0] * h2[1] + h2[1] * h2[0]),
                h1[1] * h1[1] - h2[1] * h2[1],
                2.0 * (h1[2] * h1[0] - h2[2] * h2[0]),
                2.0 * (h1[2] * h1[1] - h2[2] * h2[1]),
                h1[2] * h1[2] - h2[2] * h2[2],
            ]
        )
    _, _, vt = np.linalg.svd(np.array(rows))
    b11, b12, b22, b13, b23, b33 = vt[-1]
    denominator = b11 * b22 - b12 * b12
    if abs(denominator) < 1e-15:
        raise ValueError("degenerate intrinsics: the views are not differently oriented")
    v0 = (b12 * b13 - b11 * b23) / denominator
    lam = b33 - (b13 * b13 + v0 * (b12 * b13 - b11 * b23)) / b11
    if lam / b11 <= 0 or lam * b11 / denominator <= 0:
        raise ValueError("degenerate intrinsics: negative focal length")
    fx = math.sqrt(lam / b11)
    fy = math.sqrt(lam * b11 / denominator)
    cx = -b13 * fx * fx / lam
    cy = v0
    width, height = image_size
    camera = CameraModel(fx, fy, cx, cy, width, height)

    poses = []
    for h in homographies:
        inverse_k = np.linalg.inv(camera.matrix)
        a = inverse_k @ h
        scale = 1.0 / np.linalg.norm(a[:, 0])
        rotation = np.column_stack([a[:, 0] * scale, a[:, 1] * scale, np.cross(a[:, 0], a[:, 1]) * scale * scale])
        u, _, vt_r = np.linalg.svd(rotation)
        rotation = u @ vt_r
        if np.linalg.det(rotation) < 0:
            rotation = u @ np.diag([1.0, 1.0, -1.0]) @ vt_r
        translation = a[:, 2] * scale
        poses.append((rotation, translation))

    if refine:
        camera, poses, rms, maximum = _bundle_adjust(views, camera, poses)
    else:
        rms, maximum = _residual_summary(views, camera, poses)

    view_results = []
    for (object_points, image_points), (rotation, translation) in zip(views, poses):
        projected = _project_pose(np.asarray(object_points, dtype=float), rotation, translation, camera)
        error = np.linalg.norm(projected - np.asarray(image_points, dtype=float), axis=1)
        view_results.append(
            ViewResult(
                pose=Transform(tuple(tuple(float(value) for value in row) for row in rotation), tuple(float(value) for value in translation)),
                reprojection_px=float(np.sqrt(np.mean(error**2))),
                points=len(error),
            )
        )
    return CalibrationResult(camera, view_results, rms, maximum, "zhang+levenberg-marquardt")


def _residuals(views, camera: CameraModel, poses) -> np.ndarray:
    residuals = []
    for (object_points, image_points), (rotation, translation) in zip(views, poses):
        projected = _project_pose(np.asarray(object_points, dtype=float), rotation, translation, camera)
        residuals.append((projected - np.asarray(image_points, dtype=float)).reshape(-1))
    return np.concatenate(residuals)


def _residual_summary(views, camera: CameraModel, poses) -> tuple[float, float]:
    residuals = _residuals(views, camera, poses)
    return float(np.sqrt(np.mean(residuals**2))), float(np.max(np.abs(residuals)))


def _pack(camera: CameraModel, poses) -> np.ndarray:
    values = [camera.fx, camera.fy, camera.cx, camera.cy, camera.k1, camera.k2]
    for rotation, translation in poses:
        values.extend(_rotation_vector(rotation).tolist())
        values.extend(translation.tolist())
    return np.array(values, dtype=float)


def _unpack(values: np.ndarray, views, width: int, height: int):
    camera = CameraModel(values[0], values[1], values[2], values[3], width, height, values[4], values[5])
    poses = []
    for index in range(len(views)):
        base = 6 + 6 * index
        rotation = _rodrigues(values[base : base + 3])
        translation = values[base + 3 : base + 6]
        poses.append((rotation, translation))
    return camera, poses


def _bundle_adjust(views, camera: CameraModel, poses, iterations: int = 40) -> tuple[CameraModel, list, float, float]:
    values = _pack(camera, poses)
    best_camera, best_poses = camera, poses
    best_cost = float(np.sum(_residuals(views, camera, poses) ** 2))
    damping = 1e-3
    for _ in range(iterations):
        base = _residuals(views, best_camera, best_poses)
        jacobian = np.zeros((len(base), len(values)))
        step = 1e-6
        for index in range(len(values)):
            shifted = values.copy()
            shifted[index] += step * max(1.0, abs(values[index]))
            candidate_camera, candidate_poses = _unpack(shifted, views, camera.width, camera.height)
            jacobian[:, index] = (_residuals(views, candidate_camera, candidate_poses) - base) / (step * max(1.0, abs(values[index])))
        normal = jacobian.T @ jacobian
        gradient = jacobian.T @ base
        improved = False
        for _attempt in range(6):
            system = normal + damping * np.diag(np.diag(normal) + 1e-9)
            try:
                delta = -np.linalg.solve(system, gradient)
            except np.linalg.LinAlgError:
                damping *= 10.0
                continue
            candidate_values = values + delta
            candidate_camera, candidate_poses = _unpack(candidate_values, views, camera.width, camera.height)
            if candidate_camera.fx <= 0 or candidate_camera.fy <= 0:
                damping *= 10.0
                continue
            cost = float(np.sum(_residuals(views, candidate_camera, candidate_poses) ** 2))
            if cost < best_cost:
                values = candidate_values
                best_cost = cost
                best_camera, best_poses = candidate_camera, candidate_poses
                damping = max(1e-9, damping * 0.3)
                improved = True
                break
            damping *= 10.0
        if not improved:
            break
    rms, maximum = _residual_summary(views, best_camera, best_poses)
    return best_camera, best_poses, rms, maximum


# ------------------------------------------------------------------- poses
def board_pose_in_camera(board: Checkerboard, azimuth_deg: float, elevation_deg: float, distance_mm: float) -> Transform:
    """A plausible hand-held view: the camera looks at the board's centre.

    The board lies in the z = 0 plane with x to the right and y up. The camera
    sits on a sphere around the board's centre, which is how a person holds a
    phone over a screen: some distance, some tilt, no roll.
    """
    azimuth = math.radians(azimuth_deg)
    elevation = math.radians(elevation_deg)
    direction = np.array([math.sin(azimuth) * math.cos(elevation), math.sin(elevation), math.cos(azimuth) * math.cos(elevation)])
    centre = np.array([board.width_mm / 2.0, board.height_mm / 2.0, 0.0])
    camera_position = centre + distance_mm * direction
    # The camera looks from its position back towards the board, so its +z axis
    # points opposite to the direction from the board to the camera.
    z_axis = -direction / np.linalg.norm(direction)
    up = np.array([0.0, 1.0, 0.0])
    x_axis = np.cross(up, z_axis)
    x_axis = x_axis / np.linalg.norm(x_axis)
    y_axis = np.cross(z_axis, x_axis)
    rotation_world_camera = np.column_stack([x_axis, y_axis, z_axis])
    rotation_camera_world = rotation_world_camera.T
    translation = -rotation_camera_world @ camera_position
    return Transform(tuple(tuple(float(value) for value in row) for row in rotation_camera_world), tuple(float(value) for value in translation))


def tool_in_camera(board_pose_in_robot: Transform, board_pose_in_camera: Transform, tip_robot_mm: Sequence[float]) -> tuple[float, float, float]:
    """Where a robot-space point lands in camera coordinates."""
    camera_from_robot = board_pose_in_camera.compose(board_pose_in_robot.inverse())
    return camera_from_robot.apply(tuple(float(value) for value in tip_robot_mm))


def ray_to_board(camera: CameraModel, board_pose_in_camera: Transform, u: float, v: float) -> np.ndarray:
    """Intersect a pixel's ray with the board plane, in board millimetres."""
    direction = camera.ray(u, v)
    rotation = np.array(board_pose_in_camera.rotation)
    translation = np.array(board_pose_in_camera.translation)
    local_direction = rotation.T @ direction
    local_origin = rotation.T @ (-translation)
    if abs(local_direction[2]) < 1e-9:
        raise ValueError("ray is parallel to the board")
    scale = -local_origin[2] / local_direction[2]
    point = local_origin + scale * local_direction
    return point


# --------------------------------------------------------------- simulation
def simulated_calibration(
    *,
    camera: CameraModel | None = None,
    board: Checkerboard | None = None,
    views: int = 5,
    distance_mm: float = 260.0,
    blur_px: int = 1,
    noise: float = 2.0,
    seed: int = 11,
) -> dict[str, object]:
    """Calibrate a camera this module rendered, and compare with the truth.

    Three numbers come out of it, and they answer different questions:

    * the exact-corner result, which is the solver tested against arithmetic;
    * the detected-centroid result, which adds what pixel sampling and a blur
      cost, and is the honest simulation of a real frame;
    * the tool placement error in millimetres, which is the composition the
      robot actually needs.
    """
    truth = camera or CameraModel(900.0, 900.0, 480.0, 360.0, 960, 720, k1=-0.18, k2=0.06)
    board = board or Checkerboard(8, 6, 15.0)
    object_points = np.array(board.black_centres_mm(), dtype=float)
    angles = [(-24.0, 6.0), (0.0, -8.0), (18.0, 10.0), (-12.0, -14.0), (26.0, 4.0), (-6.0, 16.0)]
    exact_views = []
    detected_views = []
    detection_error = []
    for index in range(views):
        azimuth, elevation = angles[index % len(angles)]
        pose = board_pose_in_camera(board, azimuth, elevation, distance_mm)
        image_points = np.array([truth.project(pose.apply(tuple(point) + (0.0,))) for point in object_points])
        exact_views.append((object_points, image_points))
        frame = render_checkerboard(truth, board, pose, blur_px=blur_px, noise=noise, seed=seed + index)
        detections = detect_black_centres(frame)
        if not detections:
            continue
        pixels = np.array([[detection.u, detection.v] for detection in detections], dtype=float)
        exact_pixels = np.array([truth.project(pose.apply(tuple(point) + (0.0,))) for point in object_points])
        for pixel in pixels:
            detection_error.append(float(np.min(np.linalg.norm(exact_pixels - pixel, axis=1))))
        # The lattice labelling is consistent inside a frame but arbitrary across
        # frames, so the object points are rebuilt from the labelling rather than
        # assumed: cell (a, b) is the black square at (a, b) in the board's own
        # numbering only up to a rigid relabelling, and a rigid relabelling is
        # exactly what a view's pose absorbs.
        cells = np.array([detection.lattice for detection in detections], dtype=float)
        cell_min = cells.min(axis=0)
        cells = cells - cell_min
        lattice_points = np.column_stack([cells * 2.0 * board.square_mm + board.square_mm])
        detected_views.append((lattice_points, pixels))

    exact = calibrate(exact_views, (truth.width, truth.height))
    result: dict[str, object] = {
        "truth": truth.to_dict(),
        "board": board.to_dict(),
        "views": len(exact_views),
        "exact_corners": {
            "camera": exact.camera.to_dict(),
            "rms_px": round(exact.rms_px, 6),
            "focal_error_percent": round(100.0 * (exact.camera.fx - truth.fx) / truth.fx, 4),
            "principal_point_error_px": round(math.hypot(exact.camera.cx - truth.cx, exact.camera.cy - truth.cy), 4),
            "k1_error": round(exact.camera.k1 - truth.k1, 6),
            "k2_error": round(exact.camera.k2 - truth.k2, 6),
        },
        "detection": {
            "views_used": len(detected_views),
            "mean_offset_px": round(float(np.mean(detection_error)), 4) if detection_error else None,
            "max_offset_px": round(float(np.max(detection_error)), 4) if detection_error else None,
        },
    }
    if len(detected_views) >= 3:
        detected = calibrate(detected_views, (truth.width, truth.height))
        result["detected_centroids"] = {
            "camera": detected.camera.to_dict(),
            "rms_px": round(detected.rms_px, 6),
            "focal_error_percent": round(100.0 * (detected.camera.fx - truth.fx) / truth.fx, 4),
            "principal_point_error_px": round(math.hypot(detected.camera.cx - truth.cx, detected.camera.cy - truth.cy), 4),
        }
        result["tool_placement"] = _placement_report(detected.camera, truth, board, distance_mm)
    return result


def screen_photo_calibration(
    *,
    camera: CameraModel | None = None,
    board: Checkerboard | None = None,
    views: int = 3,
    distance_mm: float = 260.0,
    pixels_per_square: int = 272,
    supersample: int = 3,
) -> dict[str, object]:
    """Calibrate from frames that carry the display's pixel grid, and measure it.

    This is the closest thing to the real screen route that can run without a
    camera: the pattern is on a surface made of small emitters with dark gaps,
    sampled by a sensor at a different rate, which is the arrangement that
    produces moire.
    """
    truth = camera or CameraModel(900.0, 900.0, 480.0, 360.0, 960, 720, k1=-0.18, k2=0.06)
    board = board or Checkerboard(8, 6, 15.0)
    angles = [(-24.0, 6.0), (0.0, -8.0), (18.0, 10.0), (-12.0, -14.0)]
    views_found = []
    counts = []
    for index in range(views):
        azimuth, elevation = angles[index % len(angles)]
        pose = board_pose_in_camera(board, azimuth, elevation, distance_mm)
        frame = render_screen_photo(truth, board, pose, pixels_per_square=pixels_per_square, supersample=supersample, seed=17 + index)
        detections = detect_black_centres(frame)
        counts.append(len(detections))
        if len(detections) < 6:
            continue
        cells = np.array([detection.lattice for detection in detections], dtype=float)
        cells = cells - cells.min(axis=0)
        object_points = cells * 2.0 * board.square_mm + board.square_mm
        pixels = np.array([[detection.u, detection.v] for detection in detections], dtype=float)
        views_found.append((object_points, pixels))
    if len(views_found) < 3:
        return {"views_used": len(views_found), "detections_per_frame": counts, "error": "not enough usable frames"}
    result = calibrate(views_found, (truth.width, truth.height))
    return {
        "views_used": len(views_found),
        "detections_per_frame": counts,
        "of_24_possible": 24,
        "camera": result.camera.to_dict(),
        "focal_error_percent": round(100.0 * (result.camera.fx - truth.fx) / truth.fx, 4),
        "principal_point_error_px": round(math.hypot(result.camera.cx - truth.cx, result.camera.cy - truth.cy), 4),
        "rms_px": round(result.rms_px, 4),
        "display_pixels_per_square": pixels_per_square,
        "note": "rendered with the display's emitter grid and gaps, supersampled and averaged to a sensor frame",
    }


def _placement_report(recovered: CameraModel, truth: CameraModel, board: Checkerboard, distance_mm: float) -> dict[str, object]:
    """Aim at a point on the board and measure how far the reading lands.

    The board sits in front of the trocar at a known pose in robot coordinates;
    the camera looks at it from a second known pose. A tool tip at a chosen point
    on the board is projected into the image by the camera that rendered the
    scene - the true one - and that pixel is turned back into a point on the
    board by the recovered camera. Projecting and reading back with the same
    camera would return the starting point exactly and prove nothing; the two
    cameras have to differ for the number to mean anything.
    """
    # Millimetres throughout, so the board's own coordinates and the robot frame
    # are the same units and no conversion can go missing.
    board_pose_in_robot = Transform(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), (120.0, 0.0, 0.0))
    board_pose_in_camera = board_pose_in_camera_view(board, 14.0, 8.0, distance_mm)
    errors = []
    for u_mm, v_mm in (
        (board.width_mm / 2.0, board.height_mm / 2.0),
        (0.3 * board.width_mm, 0.4 * board.height_mm),
        (0.75 * board.width_mm, 0.7 * board.height_mm),
        (board.width_mm - 10.0, board.height_mm - 10.0),
    ):
        tip_robot = board_pose_in_robot.apply((u_mm, v_mm, 0.0))
        tip_camera = tool_in_camera(board_pose_in_robot, board_pose_in_camera, tip_robot)
        pixel = truth.project(tip_camera)
        back_mm = ray_to_board(recovered, board_pose_in_camera, *pixel)
        back_robot = board_pose_in_robot.apply(tuple(float(value) for value in back_mm))
        errors.append(float(np.linalg.norm(np.array(back_robot) - np.array(tip_robot))))
    return {
        "points": len(errors),
        "mean_mm": round(float(np.mean(errors)), 4),
        "max_mm": round(float(np.max(errors)), 4),
        "note": "commanded board point, projected by the true camera and read back by the recovered one",
    }


def board_pose_in_camera_view(board: Checkerboard, azimuth_deg: float, elevation_deg: float, distance_mm: float) -> Transform:
    return board_pose_in_camera(board, azimuth_deg, elevation_deg, distance_mm)


# ------------------------------------------------------------------- screen
def screen_pattern(board: Checkerboard, ppi: float, margin_squares: float = 1.0, corner_marker: bool = True) -> Image:
    """The board as an image to display full screen on a phone or tablet.

    Pixels per inch is only used to make the pattern a sensible size on the
    display; the millimetres come from the ruler measurement at calibration time,
    because a display's reported resolution and its actual pitch rarely agree to
    better than a percent.
    """
    pixel_mm = 25.4 / ppi
    square_px = int(round(board.square_mm / pixel_mm))
    margin_px = int(round(margin_squares * square_px))
    width = board.squares_x * square_px + 2 * margin_px
    height = board.squares_y * square_px + 2 * margin_px
    image = Image(width, height)
    pixels = np.full((height, width, 3), 255.0)
    for j in range(board.squares_y):
        for i in range(board.squares_x):
            if not board.is_black_cell(i, j):
                continue
            y0 = margin_px + j * square_px
            x0 = margin_px + i * square_px
            pixels[y0 : y0 + square_px, x0 : x0 + square_px] = 0.0
    if corner_marker:
        # A half-size black square in the top-left margin, so a person can tell
        # which way up the pattern is and a script can too.
        size = max(4, square_px // 2)
        pixels[margin_px // 2 : margin_px // 2 + size, margin_px // 2 : margin_px // 2 + size] = 0.0
    image.pixels[:] = pixels.astype(np.uint8).reshape(-1).tobytes()
    return image


def screen_board_from_measurement(squares_x: int, squares_y: int, measured_width_mm: float) -> Checkerboard:
    """Set the square size from a ruler measurement across the displayed board."""
    if measured_width_mm <= 0:
        raise ValueError("measured width must be positive")
    return Checkerboard(squares_x, squares_y, measured_width_mm / squares_x)


def calibrate_from_images(images: Sequence[Image], board: Checkerboard) -> CalibrationResult:
    """Calibrate from frames of the board as detected, with no known poses."""
    views = []
    for image in images:
        detections = detect_black_centres(image)
        if len(detections) < 6:
            continue
        cells = np.array([detection.lattice for detection in detections], dtype=float)
        cells = cells - cells.min(axis=0)
        object_points = cells * 2.0 * board.square_mm + board.square_mm
        pixels = np.array([[detection.u, detection.v] for detection in detections], dtype=float)
        views.append((object_points, pixels))
    if len(views) < 3:
        raise ValueError(f"need at least three usable frames, got {len(views)}")
    return calibrate(views, (images[0].width, images[0].height))

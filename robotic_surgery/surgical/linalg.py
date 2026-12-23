"""Small deterministic linear-algebra helpers used by the kinematics stack.

Deliberately dependency-free: every routine is plain Python so the control path
can be replayed bit-for-bit on any machine without a numerical library.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence

Vec3 = tuple[float, float, float]
Mat3 = tuple[Vec3, Vec3, Vec3]


def vec3(x: float, y: float, z: float) -> Vec3:
    return (float(x), float(y), float(z))


def add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def norm(a: Vec3) -> float:
    return math.sqrt(dot(a, a))


def normalize(a: Vec3) -> Vec3:
    n = norm(a)
    if n < 1e-12:
        raise ValueError("cannot normalize a zero vector")
    return scale(a, 1.0 / n)


def distance(a: Vec3, b: Vec3) -> float:
    return norm(sub(a, b))


def clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def lerp(a: Vec3, b: Vec3, t: float) -> Vec3:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def mat_identity() -> Mat3:
    return ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def mat_mul(a: Mat3, b: Mat3) -> Mat3:
    """3x3 product, written out.

    The generator version this replaces was the hot spot of a whole case run:
    forward kinematics composes roughly 830,000 of these per case, and each one
    used to build nine generators and call sum() nine times. Unrolled, it is the
    same arithmetic in the same order - so the results are bit-identical - with no
    generator or builtin-call overhead. See docs/system/PERFORMANCE.md.
    """
    a0, a1, a2 = a
    b0, b1, b2 = b
    b00, b01, b02 = b0
    b10, b11, b12 = b1
    b20, b21, b22 = b2
    return (
        (a0[0] * b00 + a0[1] * b10 + a0[2] * b20,
         a0[0] * b01 + a0[1] * b11 + a0[2] * b21,
         a0[0] * b02 + a0[1] * b12 + a0[2] * b22),
        (a1[0] * b00 + a1[1] * b10 + a1[2] * b20,
         a1[0] * b01 + a1[1] * b11 + a1[2] * b21,
         a1[0] * b02 + a1[1] * b12 + a1[2] * b22),
        (a2[0] * b00 + a2[1] * b10 + a2[2] * b20,
         a2[0] * b01 + a2[1] * b11 + a2[2] * b21,
         a2[0] * b02 + a2[1] * b12 + a2[2] * b22),
    )


def mat_vec(a: Mat3, v: Vec3) -> Vec3:
    return (dot(a[0], v), dot(a[1], v), dot(a[2], v))


def mat_transpose(a: Mat3) -> Mat3:
    return tuple(tuple(a[j][i] for j in range(3)) for i in range(3))  # type: ignore[return-value]


def mat_add(a: Mat3, b: Mat3) -> Mat3:
    return tuple(tuple(a[i][j] + b[i][j] for j in range(3)) for i in range(3))  # type: ignore[return-value]


def rot_x(angle: float) -> Mat3:
    c, s = math.cos(angle), math.sin(angle)
    return ((1.0, 0.0, 0.0), (0.0, c, -s), (0.0, s, c))


def rot_y(angle: float) -> Mat3:
    c, s = math.cos(angle), math.sin(angle)
    return ((c, 0.0, s), (0.0, 1.0, 0.0), (-s, 0.0, c))


def rot_z(angle: float) -> Mat3:
    c, s = math.cos(angle), math.sin(angle)
    return ((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0))


def rot_axis(axis: Vec3, angle: float) -> Mat3:
    """Rodrigues rotation about a unit axis."""
    x, y, z = normalize(axis)
    c, s = math.cos(angle), math.sin(angle)
    t = 1.0 - c
    return (
        (t * x * x + c, t * x * y - s * z, t * x * z + s * y),
        (t * x * y + s * z, t * y * y + c, t * y * z - s * x),
        (t * x * z - s * y, t * y * z + s * x, t * z * z + c),
    )


def rotation_angle(a: Mat3, b: Mat3) -> float:
    """Geodesic angle between two rotations, in radians."""
    rel = mat_mul(mat_transpose(a), b)
    trace = rel[0][0] + rel[1][1] + rel[2][2]
    return math.acos(clamp((trace - 1.0) / 2.0, -1.0, 1.0))


@dataclass(frozen=True)
class Transform:
    """Rigid transform: rotation then translation."""

    rotation: Mat3 = mat_identity()
    translation: Vec3 = (0.0, 0.0, 0.0)

    def compose(self, other: "Transform") -> "Transform":
        return Transform(
            mat_mul(self.rotation, other.rotation),
            add(self.translation, mat_vec(self.rotation, other.translation)),
        )

    def inverse(self) -> "Transform":
        rt = mat_transpose(self.rotation)
        return Transform(rt, scale(mat_vec(rt, self.translation), -1.0))

    def apply(self, point: Vec3) -> Vec3:
        return add(self.translation, mat_vec(self.rotation, point))

    def apply_vector(self, vector: Vec3) -> Vec3:
        return mat_vec(self.rotation, vector)

    def to_dict(self) -> dict[str, object]:
        return {
            "rotation": [list(row) for row in self.rotation],
            "translation": list(self.translation),
        }


def pose_error(current: Transform, target: Transform) -> tuple[Vec3, float]:
    """Position error vector and orientation error angle."""
    return sub(target.translation, current.translation), rotation_angle(current.rotation, target.rotation)


def column(matrix: Sequence[Sequence[float]], index: int) -> list[float]:
    return [row[index] for row in matrix]


def transpose(matrix: Iterable[Iterable[float]]) -> list[list[float]]:
    rows = [list(row) for row in matrix]
    if not rows:
        return []
    return [list(col) for col in zip(*rows)]


def matmul(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> list[list[float]]:
    bt = transpose(b)
    return [[sum(x * y for x, y in zip(row, col)) for col in bt] for row in a]


def solve_linear(a: Sequence[Sequence[float]], b: Sequence[float]) -> list[float]:
    """Gaussian elimination with partial pivoting; raises on a singular system."""
    n = len(a)
    if n != len(b):
        raise ValueError("matrix and vector dimensions must match")
    m = [list(map(float, row)) + [float(b[i])] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            raise ValueError("singular matrix")
        if pivot != col:
            m[col], m[pivot] = m[pivot], m[col]
        pivot_value = m[col][col]
        for r in range(col + 1, n):
            factor = m[r][col] / pivot_value
            if factor == 0.0:
                continue
            for c in range(col, n + 1):
                m[r][c] -= factor * m[col][c]
    x = [0.0] * n
    for row in range(n - 1, -1, -1):
        total = m[row][n] - sum(m[row][c] * x[c] for c in range(row + 1, n))
        x[row] = total / m[row][row]
    return x

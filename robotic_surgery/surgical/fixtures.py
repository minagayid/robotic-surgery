"""Virtual fixtures: keep-out volumes, keep-in half-spaces, and tissue planes.

Fixtures are evaluated in patient coordinates (metres). They are geometric
constraints applied to the instrument tip before a command reaches the drives;
they are not a substitute for force sensing or a surgeon watching the field.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from .linalg import Vec3, add, dot, norm, normalize, scale, sub


@dataclass(frozen=True)
class FixtureViolation:
    fixture_id: str
    kind: str
    penetration_m: float
    detail: str

    def to_dict(self) -> dict[str, object]:
        return {
            "fixture_id": self.fixture_id,
            "kind": self.kind,
            "penetration_m": self.penetration_m,
            "detail": self.detail,
        }


class Fixture:
    fixture_id: str
    kind: str

    def evaluate(self, point: Vec3) -> FixtureViolation | None:  # pragma: no cover - interface
        raise NotImplementedError

    def project(self, point: Vec3, previous: Vec3) -> Vec3:  # pragma: no cover - interface
        raise NotImplementedError


@dataclass(frozen=True)
class KeepOutSphere(Fixture):
    """A protected structure the tip may not enter (nerve, vessel, root)."""

    fixture_id: str
    center: Vec3
    radius_m: float
    kind: str = "keep_out_sphere"

    def __post_init__(self) -> None:
        if self.radius_m <= 0:
            raise ValueError("sphere radius must be positive")

    def evaluate(self, point: Vec3) -> FixtureViolation | None:
        distance = norm(sub(point, self.center))
        if distance >= self.radius_m:
            return None
        return FixtureViolation(self.fixture_id, self.kind, self.radius_m - distance, "tip inside a protected sphere")

    def project(self, point: Vec3, previous: Vec3) -> Vec3:
        offset = sub(point, self.center)
        length = norm(offset)
        if length >= self.radius_m:
            return point
        if length < 1e-9:
            offset = sub(previous, self.center)
            length = norm(offset) or 1.0
        direction = scale(offset, 1.0 / length)
        return add(self.center, scale(direction, self.radius_m))


@dataclass(frozen=True)
class KeepOutBox(Fixture):
    """An axis-aligned box the tip may not enter."""

    fixture_id: str
    center: Vec3
    half_extents: Vec3
    kind: str = "keep_out_box"

    def __post_init__(self) -> None:
        if any(value <= 0 for value in self.half_extents):
            raise ValueError("box half extents must be positive")

    def evaluate(self, point: Vec3) -> FixtureViolation | None:
        delta = sub(point, self.center)
        if any(abs(delta[i]) >= self.half_extents[i] for i in range(3)):
            return None
        margins = [self.half_extents[i] - abs(delta[i]) for i in range(3)]
        axis = min(range(3), key=lambda i: margins[i])
        return FixtureViolation(self.fixture_id, self.kind, margins[axis], f"tip inside a protected box (axis {axis})")

    def project(self, point: Vec3, previous: Vec3) -> Vec3:
        delta = sub(point, self.center)
        if any(abs(delta[i]) >= self.half_extents[i] for i in range(3)):
            return point
        margins = [self.half_extents[i] - abs(delta[i]) for i in range(3)]
        axis = min(range(3), key=lambda i: margins[i])
        sign = 1.0 if delta[axis] >= 0 else -1.0
        values = list(point)
        values[axis] = self.center[axis] + sign * self.half_extents[axis]
        return (values[0], values[1], values[2])


@dataclass(frozen=True)
class KeepInPlane(Fixture):
    """The tip must stay on the positive side of a plane (depth guard)."""

    fixture_id: str
    point_on_plane: Vec3
    normal: Vec3
    kind: str = "keep_in_plane"

    def __post_init__(self) -> None:
        if norm(self.normal) < 1e-9:
            raise ValueError("plane normal must be non-zero")
        object.__setattr__(self, "normal", normalize(self.normal))

    def signed_distance(self, point: Vec3) -> float:
        return dot(sub(point, self.point_on_plane), self.normal)

    def evaluate(self, point: Vec3) -> FixtureViolation | None:
        distance = self.signed_distance(point)
        if distance >= 0.0:
            return None
        return FixtureViolation(self.fixture_id, self.kind, -distance, "tip crossed the protected plane")

    def project(self, point: Vec3, previous: Vec3) -> Vec3:
        distance = self.signed_distance(point)
        if distance >= 0.0:
            return point
        return add(point, scale(self.normal, -distance))


@dataclass(frozen=True)
class KeepInCone(Fixture):
    """The tip must stay inside a cone opening along an axis (approach corridor)."""

    fixture_id: str
    apex: Vec3
    axis: Vec3
    half_angle_rad: float
    kind: str = "keep_in_cone"

    def __post_init__(self) -> None:
        if norm(self.axis) < 1e-9:
            raise ValueError("cone axis must be non-zero")
        if not 0.0 < self.half_angle_rad < math.pi / 2:
            raise ValueError("cone half angle must be between 0 and pi/2")
        object.__setattr__(self, "axis", normalize(self.axis))

    def evaluate(self, point: Vec3) -> FixtureViolation | None:
        offset = sub(point, self.apex)
        length = norm(offset)
        if length < 1e-9:
            return None
        cosine = max(-1.0, min(1.0, dot(offset, self.axis) / length))
        angle = math.acos(cosine)
        if angle <= self.half_angle_rad:
            return None
        return FixtureViolation(self.fixture_id, self.kind, length * math.sin(angle - self.half_angle_rad), "tip outside the approach corridor")

    def project(self, point: Vec3, previous: Vec3) -> Vec3:
        offset = sub(point, self.apex)
        length = norm(offset)
        if length < 1e-9:
            return point
        cosine = max(-1.0, min(1.0, dot(offset, self.axis) / length))
        angle = math.acos(cosine)
        if angle <= self.half_angle_rad:
            return point
        # Rotate the offset back onto the cone surface, in the plane of the axis.
        perpendicular = sub(offset, scale(self.axis, dot(offset, self.axis)))
        if norm(perpendicular) < 1e-9:
            return point
        radial = normalize(perpendicular)
        direction = add(scale(self.axis, math.cos(self.half_angle_rad)), scale(radial, math.sin(self.half_angle_rad)))
        return add(self.apex, scale(direction, length))


@dataclass(frozen=True)
class FixtureSet:
    fixtures: tuple[Fixture, ...] = ()

    def evaluate(self, point: Vec3) -> list[FixtureViolation]:
        return [violation for fixture in self.fixtures if (violation := fixture.evaluate(point)) is not None]

    def project(self, point: Vec3, previous: Vec3) -> tuple[Vec3, list[FixtureViolation]]:
        """Push the point out of every violated volume, most severe first."""
        current = point
        violations: list[FixtureViolation] = []
        for _ in range(8):
            active = [fixture for fixture in self.fixtures if fixture.evaluate(current) is not None]
            if not active:
                break
            for fixture in active:
                violation = fixture.evaluate(current)
                if violation is not None:
                    violations.append(violation)
                current = fixture.project(current, previous)
        return current, violations

    def by_id(self, fixture_id: str) -> Fixture | None:
        for fixture in self.fixtures:
            if fixture.fixture_id == fixture_id:
                return fixture
        return None


def plane_fixture(fixture_id: str, point: Vec3, normal: Vec3) -> KeepInPlane:
    return KeepInPlane(fixture_id, point, normal)


def combined(*fixtures: Fixture) -> FixtureSet:
    return FixtureSet(tuple(fixtures))


def distance_to_plane(point: Vec3, plane_point: Vec3, normal: Vec3) -> float:
    return dot(sub(point, plane_point), normalize(normal))

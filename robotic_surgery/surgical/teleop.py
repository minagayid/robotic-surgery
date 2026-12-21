"""Surgeon-console teleoperation: master/slave mapping, tremor filtering, clutch.

The mapping is motion-scaled (the console handle moves further than the tip), the
clutch lets the surgeon reposition the handle without moving the instrument, and
the one-euro filter removes physiological tremor without adding the lag a fixed
low-pass filter would. Force feedback is a scaled copy of the measured tip force.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .linalg import Vec3, add, clamp, distance, scale, sub
from .robot import RobotModel


@dataclass
class OneEuroFilter:
    """Adaptive low-pass filter for a scalar signal (Casiez et al., 2012)."""

    min_cutoff: float = 1.2
    beta: float = 0.02
    d_cutoff: float = 1.0
    frequency: float = 100.0
    _previous: float | None = field(default=None, repr=False)
    _derivative: float = field(default=0.0, repr=False)

    def _alpha(self, cutoff: float) -> float:
        tau = 1.0 / (2.0 * math.pi * max(1e-6, cutoff))
        te = 1.0 / max(1e-6, self.frequency)
        return 1.0 / (1.0 + tau / te)

    def reset(self) -> None:
        self._previous = None
        self._derivative = 0.0

    def filter(self, value: float, dt: float | None = None) -> float:
        if dt and dt > 0:
            self.frequency = 1.0 / dt
        if self._previous is None:
            self._previous = float(value)
            return self._previous
        raw_derivative = (value - self._previous) * self.frequency
        derivative_alpha = self._alpha(self.d_cutoff)
        self._derivative = derivative_alpha * raw_derivative + (1.0 - derivative_alpha) * self._derivative
        cutoff = self.min_cutoff + self.beta * abs(self._derivative)
        alpha = self._alpha(cutoff)
        self._previous = alpha * value + (1.0 - alpha) * self._previous
        return self._previous


@dataclass
class TremorFilter:
    """Three independent one-euro filters, one per axis."""

    min_cutoff: float = 1.2
    beta: float = 0.02
    frequency: float = 100.0
    _axes: tuple[OneEuroFilter, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._axes = tuple(OneEuroFilter(self.min_cutoff, self.beta, frequency=self.frequency) for _ in range(3))

    def reset(self) -> None:
        for axis in self._axes:
            axis.reset()

    def filter(self, point: Vec3, dt: float | None = None) -> Vec3:
        return tuple(axis.filter(value, dt) for axis, value in zip(self._axes, point))  # type: ignore[return-value]


@dataclass
class MasterSlaveMapper:
    """Maps console-handle motion onto the instrument tip with scaling and a clutch."""

    scale: float = 0.3
    filter: TremorFilter = field(default_factory=TremorFilter)
    max_tip_speed_mps: float = 0.05
    engaged: bool = False
    _master_origin: Vec3 = (0.0, 0.0, 0.0)
    _tip_origin: Vec3 = (0.0, 0.0, 0.0)
    _last_tip: Vec3 | None = None

    def __post_init__(self) -> None:
        if not 0.05 <= self.scale <= 1.0:
            raise ValueError("motion scale must be between 0.05 and 1.0")
        if self.max_tip_speed_mps <= 0:
            raise ValueError("tip speed limit must be positive")

    def engage(self, master: Vec3, tip: Vec3) -> None:
        self.filter.reset()
        self._master_origin = master
        self._tip_origin = tip
        self._last_tip = tip
        self.engaged = True

    def disengage(self) -> None:
        self.engaged = False
        self._last_tip = None

    def target(self, master: Vec3, *, dt: float | None = None) -> Vec3:
        if not self.engaged:
            raise RuntimeError("the master-slave mapping is not engaged")
        filtered = self.filter.filter(master, dt)
        offset = sub(filtered, self._master_origin)
        wanted = add(self._tip_origin, scale(offset, self.scale))
        if self._last_tip is not None and dt and dt > 0:
            maximum = self.max_tip_speed_mps * dt
            travelled = distance(wanted, self._last_tip)
            if travelled > maximum:
                wanted = add(self._last_tip, scale(sub(wanted, self._last_tip), maximum / travelled))
        self._last_tip = wanted
        return wanted

    def clamp_to_envelope(self, model: RobotModel, point: Vec3) -> Vec3:
        """Keep the requested tip inside the trocar cone and depth envelope."""
        offset = sub(point, model.rcm_world)
        length = math.sqrt(sum(value * value for value in offset))
        if length < 1e-9:
            return point
        depth = clamp(length, model.envelope.min_depth_m, model.envelope.max_depth_m)
        direction = tuple(value / length for value in offset)
        limited = tuple(direction)
        tilt = math.acos(max(-1.0, min(1.0, sum(a * b for a, b in zip(direction, model.base.apply_vector(model.nominal_axis))))))
        if tilt > model.envelope.max_tilt_rad:
            return point  # refused rather than silently bent; the supervisor will reject it
        return add(model.rcm_world, scale(limited, depth))

    def force_feedback(self, measured_n: float, *, gain: float = 0.15, ceiling_n: float = 3.0) -> float:
        """Scaled force returned to the handle, capped so the console stays safe."""
        if measured_n <= 0:
            return 0.0
        return min(ceiling_n, measured_n * gain)

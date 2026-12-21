"""Operating-system layer for the surgical robot.

The modules in this package turn the reference runtime into a complete, runnable
system: robot model and kinematics, instruments, trajectory generation, virtual
fixtures, a procedure-aware supervisor, the procedure engine with specialty
packs, the simulated patient-side hardware, teleoperation, and verification.

Everything here runs offline and deterministically. Nothing in this package is a
certified medical device, a real-time controller, or evidence of clinical safety.
See ``docs/system/`` for the intended-use and evidence boundaries.
"""

from __future__ import annotations

__all__ = ["VERSION"]

VERSION = "1.0.0"

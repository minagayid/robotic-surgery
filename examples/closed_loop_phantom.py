"""Closed-loop pose from a rendered phantom: track, register, and refuse.

Runs the perception path end to end and prints the decision for a move into the
printed keep-out region. The camera image is rendered, not photographed; see
docs/system/PLAN.md for what that does and does not establish.

    python examples/closed_loop_phantom.py --out /tmp/phantom.png
"""

from __future__ import annotations

import argparse
import json
import math

from robotic_surgery.surgical.fixtures import FixtureSet, KeepOutSphere
from robotic_surgery.surgical.instruments import InstrumentManager
from robotic_surgery.surgical.perception import FiducialTarget, PhantomCalibration, track_tip
from robotic_surgery.surgical.phantom import CameraView, render_phantom, save
from robotic_surgery.surgical.robot import general_surgery_robot
from robotic_surgery.surgical.supervisor import ProcedureLimits, SurgicalSupervisor
from robotic_surgery.surgical.tracking import PoseGuardedController

VIEW = CameraView(image_points=((60.0, 45.0), (255.0, 35.0), (265.0, 195.0), (45.0, 185.0)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="/tmp/phantom.png", help="where to write the camera image")
    parser.add_argument("--tip-mm", nargs=2, type=float, default=(82.0, 30.0), metavar=("X", "Y"))
    args = parser.parse_args()

    target = FiducialTarget()
    calibration = PhantomCalibration(scale_mm_per_m=1000.0, depth_offset_m=0.12)
    image = render_phantom(target, VIEW, tuple(args.tip_mm))
    save(image, args.out)
    tracked = track_tip(image, target)

    model = general_surgery_robot()
    instruments = InstrumentManager("general")
    instruments.load("grasper_maryland_5", "SN-1")
    keep_out = calibration.to_robot(*target.keep_out_center_mm)
    supervisor = SurgicalSupervisor(
        model=model,
        instruments=instruments,
        limits=ProcedureLimits(max_tip_force_n=12.0, max_speed_mps=0.05),
        fixtures=FixtureSet((KeepOutSphere("printed_keep_out", keep_out, 0.012),)),
    )
    supervisor.interlocks.set("sterile_field", True)
    supervisor.enter_phase("pose", ("grasper_maryland_5",), ("sterile_field",))
    controller = PoseGuardedController(model, supervisor, target, calibration)

    decision, state = controller.command(
        image,
        keep_out,
        phase_id="pose",
        step_id="enter_keep_out",
        instrument_id="grasper_maryland_5",
        timestamp_ns=0,
        duration_s=1.0,
        force_limit_n=6.0,
    )
    report = {
        "image": args.out,
        "tracked_mm": [round(tracked.x_mm, 2), round(tracked.y_mm, 2)],
        "tracked_valid": tracked.valid,
        "keep_out_robot_m": [round(value, 4) for value in keep_out],
        "decision": decision.status,
        "reasons": list(decision.reasons),
        "clamped_by": [item.fixture_id for item in decision.clamped],
        "effective_tip_m": [round(value, 4) for value in decision.effective_tip] if decision.effective_tip else None,
        "displacement_mm": round(math.dist(decision.effective_tip, keep_out) * 1000.0, 2) if decision.effective_tip else None,
    }
    print(json.dumps(report, indent=2))
    return 0 if decision.status == "clamped" else 1


if __name__ == "__main__":
    raise SystemExit(main())

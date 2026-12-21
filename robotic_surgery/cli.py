"""Command-line entrypoint for the offline reference runtime."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .benchmark import run_benchmark
from .mechanics import planar_two_link_static_load
from .scenarios import run_demo, run_five_heart_demo


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Robotic Surgery offline simulation runtime")
    subparsers = parser.add_subparsers(dest="command", required=True)

    demo = subparsers.add_parser("demo", help="run the deterministic safety demo")
    demo.add_argument("--journal", type=Path, default=Path("runtime-data") / "demo-events.jsonl")
    demo.add_argument("--json", action="store_true", help="emit compact JSON")

    five_heart = subparsers.add_parser(
        "five-heart-demo",
        help="run the four-extremity plus orchestration simulation",
    )
    five_heart.add_argument("--journal", type=Path, default=Path("runtime-data") / "five-heart-events.jsonl")
    five_heart.add_argument("--json", action="store_true", help="emit compact JSON")

    benchmark = subparsers.add_parser("benchmark", help="benchmark local safety decisions")
    benchmark.add_argument("--iterations", type=int, default=1_000)
    benchmark.add_argument("--json", action="store_true", help="emit compact JSON")

    mechanics = subparsers.add_parser(
        "mechanics-demo", help="calculate idealized static loads for a planar two-link arm"
    )
    mechanics.add_argument("--links-m", nargs=2, type=float, default=(0.2, 0.18), metavar=("L1", "L2"))
    mechanics.add_argument("--angles-rad", nargs=2, type=float, default=(0.0, 0.0), metavar=("Q1", "Q2"))
    mechanics.add_argument("--force-n", nargs=2, type=float, default=(0.0, 5.0), metavar=("FX", "FY"))
    mechanics.add_argument("--json", action="store_true", help="emit compact JSON")

    learning = subparsers.add_parser("learning", help="run the offline data and learning pipeline")
    learning.add_argument("learning_args", nargs=argparse.REMAINDER)

    procedures = subparsers.add_parser("procedures", help="list the procedure packs")
    procedures.add_argument("--json", action="store_true", help="emit compact JSON")

    case = subparsers.add_parser("case", help="run one complete simulated surgical case")
    case.add_argument("--procedure", default="general_lap_chole", help="procedure id (see `procedures`)")
    case.add_argument("--journal", type=Path, default=None, help="journal path")
    case.add_argument("--render", type=Path, default=None, help="write a PNG plan view of the case")
    case.add_argument("--json", action="store_true", help="emit compact JSON")

    verify = subparsers.add_parser("verify", help="run the fault, soak, replay, and procedure suite")
    verify.add_argument("--soak-minutes", type=float, default=5.0)
    verify.add_argument("--out", type=Path, default=None, help="write the full report JSON here")
    verify.add_argument("--json", action="store_true", help="emit compact JSON")

    console = subparsers.add_parser("console", help="serve the surgeon console dashboard")
    console.add_argument("--host", default="127.0.0.1")
    console.add_argument("--port", type=int, default=8765)
    console.add_argument("--procedure", default=None, help="start this procedure immediately")

    robot = subparsers.add_parser("robot", help="describe a patient-side manipulator model")
    robot.add_argument("--specialty", default="general", choices=("general", "dental", "veterinary"))
    robot.add_argument("--json", action="store_true", help="emit compact JSON")

    photo = subparsers.add_parser("photo", help="calibrate and track a photograph of the printed target")
    photo.add_argument("--image", required=True, help="path to the photo (PNG, or JPEG with Pillow installed)")
    photo.add_argument("--json", action="store_true", help="emit compact JSON")

    robustness = subparsers.add_parser("robustness", help="track degraded synthetic images and report the error envelope")
    robustness.add_argument("--out", type=Path, default=None, help="write the full report JSON here")
    robustness.add_argument("--json", action="store_true", help="emit compact JSON")

    protocol = subparsers.add_parser("protocol-demo", help="round-trip a command frame through the wire codec")
    protocol.add_argument("--json", action="store_true", help="emit compact JSON")

    args = parser.parse_args(argv)
    if args.command == "procedures":
        from .surgical.procedure.registry import available_procedures

        print(json.dumps(available_procedures(), separators=(",", ":") if args.json else None, indent=None if args.json else 2))
        return 0
    if args.command == "case":
        from .surgical.render import render_case
        from .surgical.session import SurgicalSession

        session = SurgicalSession.start(args.procedure, journal_path=args.journal, case_id=args.procedure)
        report = session.run()
        if args.render is not None:
            render_case(session, args.render)
        payload = report.to_dict()
        payload["journal"] = str(session.journal.path)
        payload["render"] = str(args.render) if args.render else None
        print(json.dumps(payload, separators=(",", ":") if args.json else None, indent=None if args.json else 2))
        return 0
    if args.command == "verify":
        from .surgical.verification import run_verification, summarize

        report = run_verification(soak_minutes=args.soak_minutes, output=args.out)
        if args.json:
            print(json.dumps(report.to_dict(), separators=(",", ":")))
        else:
            print(summarize(report))
            print(json.dumps(report.to_dict()["soak"], indent=2))
        return 0 if report.passed else 1
    if args.command == "console":
        from .surgical.console import ConsoleServer

        server = ConsoleServer(host=args.host, port=args.port)
        print(f"console on http://{args.host}:{args.port}/ (simulated patient; Ctrl-C to stop)")
        try:
            server.serve_forever(args.procedure)
        except KeyboardInterrupt:
            server.shutdown()
        return 0
    if args.command == "robot":
        from .surgical.robot import robot_for_specialty

        print(json.dumps(robot_for_specialty(args.specialty).to_dict(), separators=(",", ":") if args.json else None, indent=None if args.json else 2))
        return 0
    if args.command == "photo":
        from .surgical.distortion import calibrate
        from .surgical.perception import FiducialTarget, Image, assess, track_tip

        target = FiducialTarget()
        image = Image.open(args.image)
        quality = assess(image, target)
        calibration = None
        try:
            calibration = calibrate(image, target)
        except ValueError:
            calibration = None
        raw = track_tip(image, target)
        corrected = track_tip(image, target, calibration=calibration) if calibration else None
        pose = corrected or raw
        payload = {
            "image": args.image,
            "size": [image.width, image.height],
            "usable": pose.valid,
            "message": pose.message,
            "quality": quality.to_dict(),
            "calibration": calibration.to_dict() if calibration else None,
            "pose_raw": raw.to_dict(),
            "pose_corrected": corrected.to_dict() if corrected else None,
            "expected_if_dot_centred_mm": list(target.keep_out_center_mm),
        }
        if args.json:
            print(json.dumps(payload, separators=(",", ":")))
        else:
            if pose.valid:
                print(f"Pose read from the photo: {pose.x_mm:.2f}, {pose.y_mm:.2f} mm on the page.")
                print(f"The red dot should read {target.keep_out_center_mm[0]:.0f}, {target.keep_out_center_mm[1]:.0f} mm if it was centred in the box.")
            else:
                print("This photo cannot be used as a measurement.")
                if pose.message:
                    print(f"  {pose.message}")
            print()
            print(json.dumps(payload, indent=2))
        return 0 if pose.valid else 2
    if args.command == "robustness":
        from .surgical.degradation import run_robustness, summarize

        report = summarize(run_robustness())
        if args.out is not None:
            args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        if args.json:
            print(json.dumps(report, separators=(",", ":")))
        else:
            for case in report["cases"]:
                print(
                    f"{case['case']:<18} valid {case['valid']}/{case['trials']}  "
                    f"raw mean {case['mean_error_mm']} max {case['max_error_mm']} mm  "
                    f"corrected mean {case['corrected_mean_error_mm']} max {case['corrected_max_error_mm']} mm  "
                    f"{','.join(case['failure_reasons'])}"
                )
            print(report["note"])
        return 0
    if args.command == "protocol-demo":
        from .surgical.hal import FrameCodec, LoopbackLink

        codec = FrameCodec()
        link = LoopbackLink()
        raw = codec.encode_command(1, (0.0, 0.0, 0.2, 0.0, 0.0, 0.0, 0.6), 0.01, 5.0)
        link.write(raw)
        joints, duration_s, force_limit_n = codec.decode_command(codec.decode(link.read(len(raw))))
        print(json.dumps({"frame_bytes": len(raw), "joints": list(joints), "duration_s": duration_s, "force_limit_n": force_limit_n}, separators=(",", ":") if args.json else None, indent=None if args.json else 2))
        return 0
    if args.command == "learning":
        from .learning_pipeline.cli import main as learning_main

        return learning_main(args.learning_args)
    if args.command == "demo":
        result = run_demo(args.journal)
    elif args.command == "five-heart-demo":
        result = run_five_heart_demo(args.journal)
    elif args.command == "mechanics-demo":
        result = {
            "model": "planar_two_link_static_external_force",
            "units": {"length": "m", "force": "N", "torque": "N*m", "angles": "rad"},
            "assumptions": [
                "rigid planar two-link arm",
                "static external end-effector force only",
                "gravity, inertia, friction, compliance, and contact uncertainty omitted",
                "analysis only; output is not an actuator command or safety limit",
            ],
            **planar_two_link_static_load(args.links_m, args.angles_rad, args.force_n).to_dict(),
        }
    else:
        result = run_benchmark(args.iterations)
    print(json.dumps(result, separators=(",", ":") if args.json else None, indent=None if args.json else 2))
    return 0

# One-page plan

**What is real and what is a stub, before anything else.**

| Subsystem | State |
|---|---|
| Arm model and kinematics | real mathematics, deterministic, tested; computes from a model, not from encoders |
| Motion planning and limits | real, tested; targets are authored, not perceived |
| Safety supervisor | real logic, gating every command; the force it supervises is simulated |
| Procedure engine and packs | real state machine and gating; step content has had no clinician review |
| Instrument catalogue and accounting | real logic; identity is a string, not an RFID read |
| Teleoperation mapping | real algorithms; no console hardware, synthetic input |
| Camera pose input (registration, tracking) | new and working on rendered camera images; no physical camera or printed sheet yet |
| Wire protocol and hardware boundary | codec real and loopback-verified; never run against a controller |
| Simulated patient | stub: spherical tissue, linear stiffness, a linear bleed rate past a penetration threshold, and a named instrument that closes an open vessel; no deformation, no coagulation, no hemodynamics |
| Console | real UI over simulated state |

The patient is simulated, the clock is simulated, no hardware has been
commanded, and no clinician has reviewed the step lists. The eight procedure
packs are software evidence, not surgical evidence.

**Goal.** A clinician-supervised robotic system for veterinary and dental
surgery, built in simulation first and moved onto a bench with real sensing
before anything else is added. Human general surgery is out of scope: it carries
a regulatory and clinical burden this project cannot meet.

**Non-goals.** No clinical use claim. No autonomy above S3. No paid service, no
card, no tier that expires. Every dependency stays free and open.

**Where it stands.** Eight complete simulated cases across the three
specialties, a procedure-aware supervisor that gates every command, kinematics
and planning against a 7-DOF trocar-constrained model, instrument accounting,
teleoperation mapping, a loopback-verified wire protocol, a fault/soak/replay
suite, and a console. All of it runs against a simulated patient: spherical
tissue, a simulated clock, no hardware.

**The gap that matters, and the first step taken.** Every pose the system used to
act on was authored by hand in a procedure pack. A camera path now exists:
printed fiducials, planar registration, and a tracked tip that feeds the
supervisor (see `robotic_surgery/surgical/perception.py`). It is verified on
rendered camera images only, so the next step is to run the same path on a real
photograph of a printed sheet.

**Printable target and degradation envelope.** The target is now a one-page A4
PDF at exact millimetres with a 100 mm scale check
(`scripts/make_phantom_target.py`), and the tracker has been run against
degraded synthetic images: noise, blur, uneven light, vignetting, lens
distortion, and occluded markers. It holds under noise, blur and light, fails closed when a marker is lost, and a
single radial correction fitted on the printed features brings a strongly
distorted frame back to 0.21 mm mean and 0.44 mm worst. None of that is a
photograph, and nothing here claims camera readiness; the photo path is ready to
run the same correction on the first real image, and it refuses a frame it cannot
trust (oblique, cropped, off-frame, distorted, or with an occluded marker)
instead of returning a pose with a large residual.

**Next milestone: real pose input on a phantom.** A free camera (phone or
webcam), a printed fiducial target on a phantom, point-set registration, and a
live tip-pose estimate streamed into the existing supervisor and fixtures. Exit
test: the system refuses a commanded move that would put the tracked tip inside
a printed keep-out region, with the tip pose coming from pixels, not constants.
That single change turns eight scripted cases into one closed-loop case, and it
is the cheapest step that makes every later claim testable.

**Then, in order.** Force sensing with a calibrated sensor and a stated
uncertainty; instrument identity read by the controller, not typed; a real-time
controller with a hardware watchdog and measured jitter; hardware-in-the-loop
fault injection. Each has an exit test in `docs/system/VALIDATION.md`.

**What would make this cross the line into clinical use, and why it will not
happen here.** A quality management system, design controls, a clinical
investigation, usability validation, electrical and biocompatibility testing,
and a regulator's clearance. Until those exist, the software stays a research
bench, and the documents say so in every place a reader might forget it.

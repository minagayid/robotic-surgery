# One-page plan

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

**The gap that matters.** Every pose the system acts on is authored by hand in a
procedure pack. Nothing in the loop reads a real sensor. Registration, tracking
and perception are the stubs, and they are the reason the rest is open-loop.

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

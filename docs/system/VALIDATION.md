# Verification and validation status

## How to run it

```bash
python -m robotic_surgery procedures
python -m robotic_surgery case --procedure general_lap_chole --render /tmp/case.png
python -m robotic_surgery verify --soak-minutes 5 --out /tmp/verification.json
python -m robotic_surgery console --port 8765
python -m unittest discover -s tests
```

`verify` runs the fault suite, a continuous soak, all three procedure packs, and
a journal replay, and exits non-zero if anything fails.

## Test inventory

| Area | Tests | What they establish |
|---|---|---|
| Kinematics | 10 | FK against hand computation, Jacobian against finite differences, IK convergence, joint limits, structural trocar constraint, envelope detection |
| Instruments | 6 | catalogue consistency, specialty clearance, single-use refusal, energy/rpm caps, sterility, accounting |
| Trajectory | 7 | joint and Cartesian plans respect velocity limits, reach targets, refuse unreachable goals, retraction speed |
| Fixtures | 5 | sphere/box/plane/cone geometry, projection, multi-fixture collection |
| Supervisor | 20 | approval, clamping, and every rejection path including replay, autonomy, force, interlock, calibration |
| Patient side | 6 | contact force, energy accounting, rejected commands do not move, sensor health |
| Teleoperation | 8 | scaling, clutch, speed limit, tremor attenuation, force-feedback cap, envelope clamp |
| Wire protocol | 9 | CRC vector, round trip, corruption, replay, loopback transmission, rejected commands never sent |
| Procedure packs and engine | 8 | all three packs complete, journal coverage, interlock abort, emergency-stop abort, pack validation |
| Verification suite | 5 | 14 injected faults stop closed, soak invariants, replay integrity, tamper detection |
| Rendering | 4 | PNG structure, clipping, case scene |
| Console | 3 | page, state API, run and stop |
| Camera pose input | 10 | PNG round trip, blob detection, homography recovery, tip accuracy across three perspective views (max error 0.29 mm), fail-closed on a missing, off-frame or ambiguous target, and the closed-loop refusal |

Total: 157 tests, including the 70 pre-existing tests for the earlier runtime.

## Results

All eight packs complete end to end, with the supervisor gating every command: 43, 33, 28, 26, 23, 32, 32 and 28 steps; 2,525 to 5,714 supervisor decisions per case; peak contact force 1.68 to 7.83 N against per-procedure caps of 12 to 25 N; counts reconciled in every case; 3 to 6 clinician checkpoints per case.
The soak keeps the trocar error at zero and force under the procedure cap.

## Pack consistency pass

Every pack was read back against its own instruments and phases, and the loader
now enforces what the read found: a step's instrument must be in its phase's
allow-list, and its force, energy, and rpm must be inside that instrument's
limits. Three corrections followed from the pass: each case now withdraws every
working instrument before the final count (three retract steps for the
cholecystectomy, two for the implant, three for the ovariohysterectomy); the
dental "verify torque" step was renamed and now verifies position and insertion
force, because the simulated patient does not measure torque; and the implant
seating step says in its notes that carrier torque is not modelled.

## Closed-loop pose refusal

`python examples/closed_loop_phantom.py --out /tmp/phantom.png` renders a camera
view with the tip inside the printed keep-out box, tracks it (82.1, 29.8 mm
against a true 82, 30), converts to robot coordinates, and asks the supervisor
for a move to that point. The supervisor clamps it: the command is refused entry
and the effective tip is pushed 12.0 mm to the boundary of the protected sphere.
The pose in that test comes from pixels; no coordinate is passed to the
supervisor.

## Robustness on degraded synthetic images

`python -m robotic_surgery robustness` runs the tracker over the same two views
and five tip positions with each degradation applied. Results, ten trials per
case:

| Case | Valid | Raw mean / max | Corrected mean / max | Notes |
|---|---|---|---|---|
| clean | 10/10 | 0.17 / 0.29 mm | 0.19 / 0.36 mm | correction fitted on a clean frame changes little |
| Gaussian noise, sigma 8 | 10/10 | 0.17 / 0.29 mm | 0.19 / 0.36 mm | unchanged |
| Gaussian noise, sigma 20 | 10/10 | 0.18 / 0.29 mm | 0.19 / 0.35 mm | unchanged |
| Box blur, radius 1 | 10/10 | 0.17 / 0.29 mm | 0.19 / 0.36 mm | unchanged |
| Box blur, radius 2 | 10/10 | 0.16 / 0.29 mm | 0.18 / 0.35 mm | unchanged |
| Lighting gradient 30% | 10/10 | 0.17 / 0.29 mm | 0.19 / 0.36 mm | adaptive threshold absorbs it |
| Lighting gradient 60% | 10/10 | 0.29 / 1.29 mm | 0.30 / 1.28 mm | the darkest corner starts to clip |
| Vignette 40% | 10/10 | 0.17 / 0.29 mm | 0.19 / 0.36 mm | unchanged |
| Barrel distortion k=0.10 | 0/10 | refused: lens distortion detected | 0.26 / 0.41 mm | raw pose refused, corrected pose used |
| Barrel distortion k=0.20 | 0/10 | refused: lens distortion detected | 0.21 / 0.44 mm | raw pose refused, corrected pose used |
| Corner marker half covered | 0/10 | fails closed | fails closed | registration invalid |
| Tip marker covered | 0/10 | fails closed | fails closed | tip not found |

The correction is one radial coefficient fitted on the nine printed features (four
corners, the direction bar, four keep-out box corners), followed by a
least-squares homography, then the same model applied to the tracked tip
(`robotic_surgery/surgical/distortion.py`, `python -m robotic_surgery
robustness`). A single term takes the k=0.20 case from 1.3 mm mean and 2.0 mm
worst to 0.21 mm mean and 0.44 mm worst, which is inside the accuracy the rest
of the stack assumes.

Two changes came out of the degradation work: the dark threshold follows the
page's own white level instead of a fixed 80, which is what lets uneven light
through; and dark markers must be neutral in colour, so the blue keep-out print
is not read as a corner.

## Quality gates: refusing a frame instead of answering it

A pose with a large residual looks like a measurement, so the tracker gates every
frame before it returns one (`perception.assess`):

| Condition | Reason returned |
|---|---|
| fewer than four markers, a marker cut by the frame, or one occluded | `registration:...` |
| the sheet covers less than 5 percent of the frame | `sheet_too_small_in_frame` |
| opposite sides of the sheet differ by more than 2:1 | `view_too_oblique` |
| a marker within 3 pixels of the frame edge | `target_near_frame_edge` |
| the printed features do not fit the target | `feature_residual_too_high:Npx` |
| a residual that one radial term explains (fitted |k| > 0.03) | `lens_distortion_detected:k` |

Every refusal also carries a plain sentence for the person holding the phone
(`TrackedTip.message`, printed by the `photo` command), because a reason code
decides nothing on its own. The sentences name an action rather than a cause: a
page too far away and a page with a corner cut off look the same to the
detector, so the message says to fill the picture with the whole page instead of
guessing which of the two happened. The machine reasons above stay in the JSON.

The last two are what stop a confident wrong millimetre: an uncorrected distorted
frame is refused outright, and the same frame passes only when the fitted radial
correction is applied. Occluded markers and off-frame sheets fail closed in every
trial. The gate costs 0.15-0.4 s per frame on the reference machine, which is
fine for a photo path and too slow for a control loop; a real deployment would
run detection on the frame and correction on a slower cadence.

## The photo command

`python -m robotic_surgery photo --image <file>` loads a PNG (decoded here) or a
JPEG/HEIC (through Pillow when installed), reports the quality gate, fits the
radial correction, and prints both the raw and corrected pose. On a JPEG of the
rendered target at quality 88 it returns 82.06, 29.79 mm against a designed 82,
30.0 mm with the quality gate passing. That is a compressed synthetic frame, not
a photograph, and it is recorded as such.

## What these numbers are measured against

Every number above is measured against **synthetic degradation of a rendered
sheet**: a synthetic camera homography, synthetic noise, synthetic blur,
synthetic lens distortion, synthetic occlusion. There is no photograph in this
table, no real lens, no real printer and no real light. The numbers say how the
algorithm behaves when its input is degraded in modelled ways; they do not say
how a phone camera behaves.

When a real photograph is run, its results belong beside this table, in their own
rows, not in place of it. Both columns stay.

## The printable target

`python scripts/make_phantom_target.py --out /downloads/phantom-target-120x90mm.pdf`
writes an A4 page with the 120 x 90 mm target, the corner markers, the direction
bar, the keep-out box and a 100 mm scale line. The file name carries the size.

Verified by rasterizing the PDF at 300 dpi and running the tracker on the
raster: registration succeeds with zero corner error, and the printed keep-out
box maps to (81.99, 30.73) mm against a designed (82, 30) mm. That checks the
PDF's dimensions against the software's expectation; it does not check a printer.

## What remains unverified

- Real-time behaviour, jitter, and watchdog deadlines (simulated clock only).
- A physical camera and a printed sheet: the pose path is verified on rendered
  images only.
- Hardware, force sensing, and instrument identity.
- Any animal or human use.
- Long-duration reliability beyond the simulated soak.
- The clinical content of the packs: the steps are plausible and internally
  consistent, but no surgeon, dentist, or veterinarian has reviewed them.

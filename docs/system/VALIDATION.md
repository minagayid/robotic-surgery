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

## What remains unverified

- Real-time behaviour, jitter, and watchdog deadlines (simulated clock only).
- Hardware, force sensing, and instrument identity.
- Any animal or human use.
- Long-duration reliability beyond the simulated soak.
- The clinical content of the packs: the steps are plausible and internally
  consistent, but no surgeon, dentist, or veterinarian has reviewed them.

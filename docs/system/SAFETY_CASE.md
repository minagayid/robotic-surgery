# Safety case (software, simulated patient)

This is the software safety argument for the operating-system layer. It is not a
medical-device safety case: there is no hardware, no clinical evidence, and no
regulatory submission behind it. It states what the software does, what it
proves in simulation, and what remains open.

## Hazard analysis (excerpt)

| Hazard | Cause | Control in this repository | Evidence |
|---|---|---|---|
| Instrument drives past the planned depth | planning error, wrong target | trocar envelope check in the planner and again in the supervisor | `envelope_breach`, envelope tests |
| Excessive force on tissue | contact, misplacement | per-step force envelope, instrument limit, procedure cap, measured-force margin | `force_overshoot`, force tests |
| Wrong instrument used | exchange error | phase instrument allow-list, specialty clearance, seated/sterile/exhausted checks | supervisor tests |
| Energy applied at the wrong setting | console error | instrument and procedure energy caps | `energy_over_instrument` |
| Motion after a stop | latched stop not enforced | emergency-stop latch, reset requires operator plus visual-field confirmation | `emergency_stop` |
| Stale or frozen state | controller hang | heartbeat age and regression detection | `stale_heartbeat` |
| Blind motion after a sensor fault | failed sensor ignored | all-joint sensor health required | `sensor_dropout` |
| Wrong calibration | unregistered or mismatched calibration | calibration sentinel required on every command | `calibration_lost` |
| Retained instrument or swab | count error | instrument accounting and reconciliation at closure | `count_mismatch` |
| Replayed or duplicated command | network or software fault | monotonic sequence per source | `replayed_sequence` |
| Autonomy creep | a pack or caller asks for more | ceiling enforced at load and per command | `autonomy_escalation` |
| Protected structure struck | tip enters a keep-out volume | fixtures clamp and re-solve; unreachable clamps reject | fixture tests |
| Undetected record tampering | log edit | SHA-256 hash chain verified on replay | tamper test |

## Fail-closed behaviour

Every check returns a reason code; a single reason stops the command. The engine
turns a rejection into a case abort, records it, and attempts a rate-limited
retraction. If the retraction itself is refused (for example because the force
is still above the ceiling), the refusal is recorded rather than overridden.

## What the suite proves

- Fourteen injected faults each stop the case with the expected reason.
- A continuous simulated run keeps force under the procedure cap and the
  trocar error at zero.
- The three packs complete with counts reconciled and forces inside limits.
- Journals verify, and a single edited payload breaks the chain.

## What it does not prove

- No hardware, animal, or human testing.
- The patient model has no biomechanics, bleeding, or tissue damage.
- Timing is simulated; no real-time deadline, jitter, or watchdog hardware is
  exercised.
- The supervisor is host software; a real device needs an independent safety
  controller with its own power domain and a physical emergency stop.
- Usability, alarm fatigue, sterilization, and electrical safety are unaddressed
  beyond the documents in this folder.

## Residual risks to close before any clinical work

1. Independent safety controller and drive-level safe torque-off.
2. Hardware-in-the-loop fault injection on the real controller and bus.
3. Real force sensing with calibrated uncertainty, not a penalty spring.
4. Verified instrument identity (RFID or equivalent) and single-use enforcement.
5. Clinical hazard analysis per procedure with a qualified risk file (ISO 14971).
6. Usability validation of the console (IEC 62366-1) including alarm design.
7. Cybersecurity architecture and signed software/model/calibration bundles.

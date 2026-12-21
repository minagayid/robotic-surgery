# Hardware reference design

The software above is written against a defined hardware boundary. This document
states that boundary so a real machine can be built to it, and states plainly
what has and has not been verified.

## Patient-side manipulator (per arm)

| Item | Specification used in the model | Rationale |
|---|---|---|
| Degrees of freedom | 7 (yaw, pitch, insertion, roll, wrist pitch, wrist yaw, jaw) | dVRK-style remote-centre layout |
| Remote centre | structural, at the trocar | the shaft passes through the port by construction |
| Insertion range | general 120–300 mm, dental 50–160 mm, veterinary 100–320 mm | procedure envelopes |
| Cone | general ±55°, dental ±35°, veterinary ±60° | abdominal vs intraoral vs canine access |
| Joint speed | 0.9 rad/s large joints, 0.12 m/s insertion, 2.4 rad/s wrist | envelope in `JointSpec` |
| Tip force | 1–30 N by instrument; procedure caps 12–25 N | tissue and instrument limits |
| Wrist | 2 DOF, ±1.2 rad (dental ±0.9) | suturing and drilling orientation |
| Jaw | 0–1.3 rad, 1.5 N·m | grasp and needle handling |

## Suggested bill of materials (research bench)

- Two instrument arms and one camera arm on a rigid cart with a mechanical
  remote centre, or a dVRK-class research arm where available.
- Sterilizable instrument shafts with RFID identity and a use counter.
- Six-axis force/torque sensor at the wrist plus motor-current estimation as a
  cross-check.
- Stereo endoscope with a calibrated camera model and a registration target.
- Control cabinet: real-time industrial PC (EtherCAT), an independent safety
  controller with a physical emergency stop and safe torque-off, and an isolated
  power domain for the drives.
- Console: two master handles with force feedback, foot pedals, clutch, and a
  dedicated hardware stop within reach.

## Control interface

The software talks to a `RobotBackend`. On hardware the serial backend speaks a
framed protocol:

```
0xAA 0x55 | type (1) | sequence (2) | length (4) | payload | CRC-16/CCITT (2)
type 0x01 command: 7 float64 joints, float64 duration, float64 force limit
type 0x02 state, 0x03 emergency stop, 0x04 reset (operator id)
```

Frames are rejected on bad magic, length mismatch, CRC mismatch, and
non-increasing sequence per type. The codec and backend are verified against a
loopback link in `tests/surgical/test_hal.py`. **They have never been run against
a real controller.** Before they are:

1. replace the loopback with a real transport and add timeouts and reconnect
   policy;
2. define the state frame layout and the units on the wire, and validate both
   ends against a fixed test vector;
3. add a heartbeat with a hardware watchdog, not only a software timer;
4. prove that a link loss stops motion within a stated deadline;
5. measure latency and jitter end to end and set the supervisor's timing
   constants from the measurement, not from this repository's defaults.

## Sterility and reprocessing

Instrument shafts and the sterile drape are single-case items. The arm above the
drape is not sterile. Instrument identity must be read by the controller, not
typed by the operator, and a used serial must be refused (the software already
refuses it). Reprocessing validation is out of scope here and is a prerequisite
for any clinical work.

## Electrical and mechanical safety

Isolation, leakage current, EMC, and mechanical strength are device-level
requirements (IEC 60601-1 and IEC 80601-2-78 for medical robots). Nothing in this
repository substitutes for that testing.

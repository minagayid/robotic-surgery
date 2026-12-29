# Operating-system architecture

The repository now contains a complete, runnable surgical-robot software stack:
a surgeon console, teleoperation mapping, motion planning, a procedure-aware
safety supervisor, instrument management, three specialty procedure packs, a
simulated patient side, a hardware abstraction with a framed wire protocol, and
a verification suite.

Nothing in it has been run on hardware, an animal, or a person. The honest
boundary is stated once here and repeated where it matters: **this is a
software system with a simulated patient, not a medical device.**

## Layers

```text
 console (HTTP + canvas)          teleoperation (master/slave, tremor filter)
        |                                   |
        +---------------+-------------------+
                        |
              camera pose input (fiducials -> homography -> tip)
                        |
              procedure engine  <--  procedure packs (JSON)
                        |
             surgical supervisor  <--  interlocks, autonomy ceiling
                        |
        motion planner + virtual fixtures + kinematics
                        |
              instrument manager / energy control
                        |
             hardware abstraction (RobotBackend)
                |                        |
        simulated patient side     framed serial protocol (CRC-16)
```

### 1. Robot model and kinematics (`robotic_surgery/surgical/robot.py`, `kinematics.py`)

A 7-DOF patient-side manipulator: yaw, pitch, insertion, roll, wrist pitch,
wrist yaw, jaw. The first two joints and the prismatic insertion are built so the
shaft passes through the trocar by construction; `rcm_error` is therefore a model
check that stays at zero rather than a controller objective. Inverse kinematics
is damped least squares over a geometric Jacobian, with joint-limit clamping and
a deterministic iteration budget.

Three models ship: `psm-general` (12–30 cm insertion, 55° cone), `psm-dental`
(5–16 cm, 35°, quarter speed), `psm-veterinary` (10–32 cm, 60°).

### 2. Instruments (`instruments.py`)

Seventeen instrument models with shaft geometry, wrist degrees of freedom, tip
force limits, energy, rpm, torque, single-use status, and specialty clearance.
The manager refuses an instrument that is not sterile, out of uses, or not
cleared for the specialty, and it reconciles the field and the used set at the
end of the case. A serial number cannot be loaded twice.

### 3. Trajectory planning (`trajectory.py`)

Two planners. A synchronised minimum-jerk joint move whose duration is set from
each joint's velocity and acceleration limit, and a Cartesian move that samples
the straight path, solves IK at every sample, checks the trocar envelope, then
re-times the path until every joint is inside its limit. Retraction has its own
tip-speed-limited variant. Every plan is a list of timestamped samples, which is
what the recorder writes and the player replays.

### 4. Virtual fixtures (`fixtures.py`)

Keep-out spheres and boxes, keep-in half-spaces, and approach cones. The
supervisor projects a violating tip back to the boundary, re-solves IK for the
projected point, and marks the command `clamped`. If the projection cannot be
reached, the command is rejected.

### 5. Supervisor (`supervisor.py`)

The single gate before the drives. In order it checks: emergency stop latch,
phase context, autonomy ceiling, sensor health, calibration, heartbeat age and
regression, command age, sequence replay, phase interlocks, instrument
permission and state, instrument and procedure force/energy/rpm envelopes,
joint limits, trocar envelope, measured contact force, joint speed, and tip
speed. Any failure returns `rejected` or `stopped`; nothing is passed through.
Fixtures are applied only after the hard checks pass.

### 6. Procedure engine and packs (`procedure/`)

A pack is JSON: metadata, limits, instruments, fixtures, tissue, and phases made
of steps. Step kinds are `check`, `checkpoint`, `move`, `dwell`, `energy`,
`drill`, `verify`, `count`, `retract`, and `complete`. Each step declares an
autonomy level; the pack declares a ceiling that cannot exceed S3 without a new
governance decision. The engine walks the phases, attests interlocks through the
simulated care team, plans and executes motion, records a hash-chained event for
every transition, and on any rejection aborts the case and attempts a
rate-limited safe retraction.

### 7. Simulated patient side (`patient.py`)

Spherical tissue bodies with linear contact stiffness, a deterministic clock,
sensor health flags, energy accounting, and an execution history. It is a test
fixture, not a biomechanical model: no deformation, perfusion, or tissue damage.

### 8. Teleoperation (`teleop.py`)

Motion scaling (0.05–1.0), clutch re-engagement without tip motion, a one-euro
filter per axis for physiological tremor, tip-speed limiting, envelope clamping,
and capped force feedback to the handle.

### 9. Hardware boundary (`hal.py`)

`RobotBackend` is the interface; `SimBackend` is the only implementation that has
been exercised. `FrameCodec` and `SerialBackend` implement a framed protocol
(`0xAA55`, type, sequence, length, payload, CRC-16/CCITT) that rejects corrupt
and replayed frames; the tests drive it over a loopback link only. See
[HARDWARE.md](HARDWARE.md) for what a real controller must establish.

### 10. Camera pose input (`perception.py`, `phantom.py`, `tracking.py`)

A printed target carries four dark corner markers (the top-left one smaller), a
direction bar along the top edge, a blue keep-out box, and a red marker on the
instrument tip. Registration finds the markers as connected components, resolves
the corner correspondence from the target's own asymmetry, and fits the
image-to-plane homography. The tip marker is projected through the inverse
homography onto the phantom plane, converted to robot coordinates by a rigid
calibration, and solved for joints; that state is what the supervisor authorizes
against.

`PoseGuardedController` refuses a command before the supervisor when the pose is
invalid, so a lost marker or an off-frame target stops the move rather than
repeating the last good pose. The whole path is standard library only and runs
on PNG images.

Boundaries: the tip is assumed to lie on the phantom plane (one camera cannot
recover height without a known-size target), and everything is exercised on
rendered images, not photographs. Lens distortion, motion blur and uneven light
are not modelled.

### 11. Console and rendering (`console.py`, `render.py`)

A standard-library HTTP server with a dashboard: live phase, force against limit,
instrument state, supervisor counts, event stream, and a plan view. `render.py`
writes a two-panel PNG of the same scene with no third-party dependency, so the
geometry can be inspected in CI and in review.

Every panel is computed from the same state the engine and the supervisor act on:
the briefing reads the pack, the interlock panel reads the supervisor's own
required/attested sets, the comparison reads the stored last run, and the event
stream groups the journal. None of them carries a verdict.

The next-step line is the one that needs its limit stated. It reads the pack's own
step list and shows the next step id and kind, the phase, the instrument the step
names, the autonomy level, the force limit, and the interlocks the phase requires.
It is a statement of requirement, not advice: the console does not say what the
operator should do, because in a training environment that would be clinical
direction. When the pack does not define a next step - the case has not started,
or its last step is running or done - the line says `not determinable from the
pack` and gives the reason, rather than naming the nearest step.

## Data flow of one command

```text
procedure step
  -> target tip pose (shaft pointed from the trocar)
  -> Cartesian plan (IK per sample, envelope checked, time-scaled)
  -> per sample: Command(sequence, instrument, joints, duration, force limit,
                         phase, step, autonomy)
  -> supervisor.authorize(state, now)   -> approved | clamped | rejected | stopped
  -> patient.execute(decision)          -> joints, contact force, energy, time
  -> journal event (hash chained)
```

## Determinism and replay

The clock is simulated, IK is deterministic, and no wall-clock or random source
enters the control path. A case replayed from its journal produces the same
decision sequence. The journal is a SHA-256 hash chain; editing any payload
breaks verification, which the tests demonstrate.

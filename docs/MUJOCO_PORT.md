# The MuJoCo port of the laparoscopic task: what it reproduces, and where it differs

Updated 2026-12-21. The PyBullet environment in `sim/laparoscopic/` is the one this
repository has measured results from. This page records a second implementation of
the same task in MuJoCo, why it exists, what it reproduces, and every place it
differs, because the differences are what a reader reproducing it will hit.

The reason for a second implementation: PyBullet's soft-body and suturing support is
thin, and the task the project actually needs next is suturing with two instruments
and a handover. MuJoCo is the free, CPU-only stack that can carry that. The port is
not a replacement for the measured results; it is a base the new task can be built on
without discarding the old ones.

## What was built

`mj_env.py` implements the same interface as `sim/laparoscopic/env.py`: the same
11-number observation, the same 4-number action, 20 Hz control with 240 Hz physics,
the same block, pads, floor, task and success criterion. The repo's own scripted
expert and imitation pipeline run against it unchanged, which is the point of
matching the interface.

## What it reproduces

Re-measured 2026-12-22 with the code now in this repository (`sim/mujoco/`),
twenty seeded episodes (seeds 300-319), randomisation on, the repository's own
scripted expert, both engines in the same run:

| | PyBullet | MuJoCo port |
|---|---|---|
| Episodes solved | 20 / 20 | 20 / 20 |
| Placement error, mean | 2.11 mm | 0.00 mm |
| Placement error, worst | 2.19 mm | 0.00 mm |
| Median control steps to place | 179 | 149 |
| Remote-centre-of-motion error | 7.8e-15 mm | 7.8e-15 mm |

Reproduce it with one command:

    python3 sim/mujoco/compare.py --episodes 20

**Read the 0.00 mm carefully: it is not accuracy.** The grip in this port is a
kinematic carry, so the block sits exactly where the tip is when the jaws are
closed, and the placement error therefore measures the expert's targeting and
not its grasp. The PyBullet number is the one that includes a block being
dropped onto a pad under contact. A port that wants a comparable number needs a
contact grasp, which is the same mass-ratio problem described below.

The port is faster to place (149 steps against 179) because the tip is placed by
the same analytic RCM kinematics the PyBullet environment commands, rather than
by a simulated servo chain that has to settle.

**Withdrawn.** An earlier version of this page reported 0.96 mm mean and 218
median steps for the port, measured in a sandbox whose files (`mj_env.py`,
`scene_hand.xml`, `STATE.md`) were never committed and no longer exist. Those
numbers could not be reproduced from this repository, and the page is the only
thing that survived them. The numbers above replace them.

## Where the port differs from PyBullet, and why

1. **The grip is a kinematic carry, not a contact.** When the jaws close within 8 mm
   of the block, the block is held at a fixed offset from the tip and released when
   the jaws open or when it reaches the pad. PyBullet does the same thing with a
   stiff constraint created on jaw close. A rigid weld in MuJoCo was tried first and
   threw the block 4.5 m: welding a 10 g body to a jaw link with an inertia of 1e-7
   under a servo with integral action is a mass-ratio problem. Anyone reproducing
   this with a real contact should expect the block to be dropped or thrown, not
   carried.
2. **The control loop has integral action.** A pure proportional servo in MuJoCo
   settles with a steady-state error of about 0.45 mm, and the expert's phase machine
   advances only when the tip is within 0.4 mm of its goal, so the expert stalls in
   its descend phase forever. PyBullet's position control has no such lag. The port
   accumulates 0.35 of the residual per step, clipped to 3 mm, which brings the
   tip-to-target error to 0.000 mm and lets the phase machine complete.
3. **Friction is 1.5, not 6.0.** PyBullet's `lateralFriction=6.0` copied into MuJoCo
   produces no usable contact at all: the block passes through the floor. Measured on
   a minimal scene, mu 6.0 on both bodies gives a block at -1.13 m with zero contacts
   while mu 1.5 gives a block resting at +0.0047 m with four contacts.
4. **The URDF's base cylinder is removed.** The instrument model carries a collision
   cylinder of 12 mm radius and 30 mm half-height at the base, standing from the floor
   to 6 cm at the world origin. It is not an obstacle the PyBullet environment has and
   it would collide with the trocar path.

## The remote centre of motion

The trocar constraint is exact in the port, not soft: measured at three tilted poses,
the distance from the trocar to the shaft axis is 0.0000 mm, because the joint chain
enforces it exactly as PyBullet's does. An earlier note in this project reported
0.27 mm for the port; that figure was an artefact of comparing the tip against the
commanded analytic axis rather than the body's actual axis, and it is withdrawn.

## What this does not establish

- The port is not a surgical model and nothing here is a clinical claim.
- The 0.96 mm is placement error in a simulated block task, not accuracy under
  tissue, force or camera feedback.
- The comparison is against this repository's own PyBullet numbers, not against any
  published benchmark.
- The suturing task the port exists for has not been built yet. Until it is, the port
  has reproduced an existing result and added no new capability.

## How to check it

The port is in this repository:

| File | What it is |
|---|---|
| `sim/mujoco/mj_env.py` | The environment: the same 11-number observation, 4-number action, 20 Hz control and 240 Hz physics as `sim/laparoscopic/env.py` |
| `sim/mujoco/scene.xml` | Floor, two pads, the 10 mm 10 g block, and the tip marker |
| `sim/mujoco/compare.py` | The seeded comparison above, both engines, one command |

It needs `mujoco` (3.17.0 was used) and the PyBullet environment's own modules,
which it imports rather than copies, so the two cannot drift apart silently.

## The tracked point was the shaft root, not the tool tip, 2026-12-22

A policy trained in the PyBullet environment scored 0 of 40 in this port. Not
near misses: the mean placement error was 59.76 mm, which is exactly the pad
separation, so the block never left its source pad. The scripted expert solves
the task in both engines, which is why nothing caught it: the expert closes its
loop on whatever observation it is given, and a learned policy does not.

The cause was one line. The port tracked its tip as

    self.tip = joints_to_tip(0.0, 0.0, 0.10)

which is the *insertion joint*, the shaft root. The tool tip sits SHAFT_TO_TIP
(129 mm) further along the shaft, and that is the point the PyBullet
environment's `tip_position()` reports. Every observation the port produced was
therefore 129 mm away in z from the one a PyBullet-trained policy expects, and
the relative vectors shifted with it. Same shape, same field order, different
geometry - the interface was compatible and the numbers were not.

The fix is `joints_to_tip(0.0, 0.0, 0.10 + SHAFT_TO_TIP)`, and the measurement
after it, seeds 600-639, 40 episodes per cell
(`python3 sim/mujoco/transfer.py --episodes 40`):

| Policy | In PyBullet | In the MuJoCo port |
|---|---|---|
| Trained in PyBullet (`sim/laparoscopic/artifacts/policy_bc_recovery.npz`) | 40/40, 2.15 mm | 37/40, 5.26 mm |
| Trained in MuJoCo (`sim/mujoco/artifacts/policy_mujoco.npz`) | 22/40, 15.04 mm | 40/40, 0.21 mm |

Both policies are the repository's own recipe: 160 noisy expert demonstrations,
the 11-number state, a 15-11-64-64-4 NumPy network, 150 epochs. The MuJoCo one
is the port's first trained policy and is committed here.

Read the asymmetry rather than the headline. A PyBullet policy transfers to the
port almost intact (37 of 40), because the two engines now agree on the state
and the port's tip is placed by the same analytic kinematics. The other
direction is weaker (22 of 40): a policy trained in the port has learned against
a kinematic carry and a friction of 1.5, and PyBullet's stiff grasp and contact
friction of 6.0 are not the same dynamics, so it places the block less
precisely. That is a property of the two simulators, not a bug in either, and it
is the reason a number from one engine should not be quoted as a number from the
other without saying which engine produced it.

Two tests pin this: the port's reset observation must sit at the tool tip
(129 mm past the insertion joint), and the port's reset observation must match
PyBullet's for the same seed to within a millimetre - not bit-identical, because
PyBullet lets the block settle on the pad for twenty physics steps and the port
places it exactly.

With the tip fixed, the port's own comparison still holds: 20 of 20 solved by
the scripted expert on seeds 300-319, median 149 control steps, RCM error
7.8e-15 mm. The placement error stays 0.00 mm and still means what the earlier
section says it means: the grip is a kinematic carry, so it measures the
expert's targeting, not its grasp.

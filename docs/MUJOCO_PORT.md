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

Twenty seeded episodes with the scripted expert, randomisation on, twenty distinct
block starting positions:

| | PyBullet | MuJoCo port |
|---|---|---|
| Episodes solved | 20 / 20 | 20 / 20 |
| Placement error, mean | 2.08 mm | 0.96 mm |
| Placement error, worst | not recorded | 1.19 mm |
| Median control steps to place | 178 | 218 |

Six of the twenty MuJoCo episodes did not meet the port's own placement-detection
condition before the 600-step cap, although all six ended with the block on the
target pad. That is a limitation of the detector used in the comparison run, not of
the episodes, and it is stated rather than smoothed away.

Read the table as agreement on the outcome and a difference in the details: the port
succeeds as often, places more tightly, and takes about forty control steps longer to
settle.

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

The port lives beside this repository's work in the sandbox that produced it:
`mj_env.py`, `scene_hand.xml`, and the probe scripts `mj_port.py` through
`mj_port4.py`, with a running log in `STATE.md`. Every number above was produced by
those files on CPU only, with no GPU and no paid compute, from the public Cholec80
and CholecSeg8k downloads described in `docs/SURGICAL_VIDEO_CORPUS.md`.

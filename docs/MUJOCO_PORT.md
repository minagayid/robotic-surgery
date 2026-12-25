# The MuJoCo port of the laparoscopic task: what it reproduces, and where it differs

Updated 2026-12-23. The PyBullet environment in `sim/laparoscopic/` is the one this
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
| Median control steps to place | 179 | 150 |
| Remote-centre-of-motion error | 7.8e-15 mm | 7.8e-15 mm |

Reproduce it with one command:

    python3 sim/mujoco/compare.py --episodes 20

**Read the 0.00 mm carefully: it is targeting, not grasp quality.** The grip is
a compliant weld, and at the speed the expert places the block the block tracks
the tip to within a few millimetres and settles on it, so the number says where
the expert put the tip. The grasp is nonetheless real enough to fail: lift at
2 mm per control step and the block rises 16.25 mm of the 20 mm asked for with a
worst lag of 3.75 mm; open the jaws and it drops the whole 16.25 mm back; lift at
10 mm per step and it does not come with the tip at all (it rises -0.06 mm of
100 mm) because the constraint is torn off. All three are pinned by
`tests/surgical/test_mujoco_port.py::test_the_grasp_is_a_constraint_that_can_be_lost`,
so a teleport creeping back into the port fails the third one. The PyBullet
number is the one that includes a block being dropped onto a pad under contact
friction of 6.0.

The port is faster to place (149 steps against 179) because the tip is placed by
the same analytic RCM kinematics the PyBullet environment commands, rather than
by a simulated servo chain that has to settle.

**Withdrawn.** An earlier version of this page reported 0.96 mm mean and 218
median steps for the port, measured in a sandbox whose files (`mj_env.py`,
`scene_hand.xml`, `STATE.md`) were never committed and no longer exist. Those
numbers could not be reproduced from this repository, and the page is the only
thing that survived them. The numbers above replace them.

## Where the port differs from PyBullet, and why

1. **The grip is a compliant weld, not a contact and no longer a carry.** When the
   jaws close within 6 mm of the block, an equality weld between the tip body and the
   block is switched on at the offset the block was grasped at, with `solref 0.02 1`
   and `solimp 0.9 0.95 0.001`; opening the jaws switches it off. It is a constraint
   with finite stiffness, so the block lags under acceleration, swings on the jaws and
   is torn off by a fast enough lift (numbers in the section above).
   Two earlier attempts are worth recording because both look reasonable and neither
   works. A *rigid* weld threw the block 4.5 m: welding a 10 g body to a link with an
   inertia of 1e-7 under a servo with integral action is a mass-ratio problem, and the
   solver's default 2 ms of stiffness time makes it worse. A *contact* grasp - two
   2 g pads on force-limited position slides, `contype=0` only for the visual markers -
   solved nothing either: commanding a gap smaller than the block extruded it out of
   the jaws (0 of 5 expert episodes, measured 2026-12-23), which is the same mass-ratio
   problem from the other side. What works is the middle: a stiff-but-not-rigid
   constraint whose stiffness is set in the model, not in the solver's default.
   Until 2026-12-23 the port instead *teleported* the block to a fixed offset from the
   tip on every substep. The grasp could not fail, so the dynamics a policy learned
   here were not the dynamics of any other engine, and a policy trained in the port
   transferred badly (table below).
2. **The control loop has integral action.** A pure proportional servo in MuJoCo
   settles with a steady-state error of about 0.45 mm, and the expert's phase machine
   advances only when the tip is within 0.4 mm of its goal, so the expert stalls in
   its descend phase forever. PyBullet's position control has no such lag. The port
   accumulates 0.35 of the residual per step, clipped to 3 mm, which brings the
   tip-to-target error to 0.000 mm and lets the phase machine complete.
3. **Friction is 6.0, as in PyBullet - but only once the contact impedance is set.**
   This page used to say friction could not be 6.0, because a block with
   `lateralFriction=6.0` copied in sank through the floor. That diagnosis was wrong:
   the friction was not the problem, the contact impedance was. Re-measured on a
   minimal scene (10 g block dropped on a plane, 240 steps of 4.2 ms), block height
   after settling:

   | mu | contact parameters | block z |
   |---|---|---|
   | 1.5 | solver defaults | +4.66 mm |
   | 6.0 | solver defaults | -27.88 mm (through the floor) |
   | 6.0 | `solref 0.004 1`, `solimp 0.9 0.95 0.001` | -6.76 mm |
   | 6.0 | `solref 0.002 1`, `solimp 0.99 0.999 0.0001` | -0.04 mm |

   With the tighter impedance a high-friction contact is stable, and the port now uses
   friction 6.0 on the block, pads and floor, which is what PyBullet has. This is a
   parameter choice inside MuJoCo's contact model, not a different model of contact.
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
- The suturing task the port exists for was built on 2026-12-25
  (`sim/mujoco/suture_env.py`, `suture_expert.py`, `docs/SUTURING_TASK.md`): two
  instruments, a needle, a handover, a deformable membrane and a thread, 10 of 10
  seeded episodes complete at 0.725 mm entry error. It is a puncture and a bite
  depth, not a throw: the needle's pose is prescribed so it carries no force, the
  membrane has no wound channel, and there is no exit, second bite or knot. Those
  are named in that document rather than implied here.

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
| Trained in PyBullet (`sim/laparoscopic/artifacts/policy_bc_recovery.npz`) | 40/40, 2.15 mm | 36/40, 6.62 mm |
| Trained in MuJoCo (`sim/mujoco/artifacts/policy_mujoco.npz`) | 30/40, 16.09 mm | 40/40, 0.35 mm |

Both policies are the repository's own recipe: 160 noisy expert demonstrations,
the 11-number state, a 15-11-64-64-4 NumPy network, 150 epochs. The MuJoCo one
is the port's trained policy and is committed here.

Read the asymmetry rather than the headline. A PyBullet policy transfers to the
port almost intact (36 of 40), because the two engines now agree on the state
and the port's tip is placed by the same analytic kinematics. The other
direction is weaker (30 of 40): a policy trained in the port has learned against
a weld where PyBullet has a stiff constraint, and that difference survives the
friction match. That is a property of the two simulators, not a bug
in either, and it is the reason a number from one engine should not be quoted as
a number from the other without saying which engine produced it.

**One seed is not a result.** The training seed moves these numbers as much as
the grasp does, so the table above is the committed artifact (seed 0) and the
comparison that isolates the grasp is a distribution over three training seeds,
same recipe, same evaluation seeds 600-639, only the grasp mechanism changed
(`--train-on mujoco --seed {0,1,2}`):

| Carry | Seed | In the port | In PyBullet |
|---|---|---|---|
| kinematic carry (before 2026-12-23) | 0 | 40/40, 0.21 mm | 22/40, 15.04 mm |
| | 1 | 15/40, 37.49 mm | 3/40, 52.73 mm |
| | 2 | 14/40, 0.45 mm | 0/40, 22.84 mm |
| | **total** | **69/120** | **25/120 (20.8 %)** |
| compliant weld, friction 1.5 | 0 | 40/40, 0.32 mm | 34/40, 11.09 mm |
| | 1 | 34/40, 2.12 mm | 12/40, 31.36 mm |
| | 2 | 11/40, 43.63 mm | 6/40, 51.46 mm |
| | **total** | **85/120** | **52/120 (43.3 %)** |
| compliant weld, friction 6.0 (now) | 0 | 40/40, 0.35 mm | 30/40, 16.09 mm |
| | 1 | 39/40, 0.24 mm | 29/40, 11.97 mm |
| | 2 | 26/40, 18.03 mm | 11/40, 41.01 mm |
| | **total** | **105/120** | **70/120 (58.3 %)** |

The weld doubles the port-trained policy's success in the other engine at every
seed (22 to 34, 3 to 12, 0 to 6). Matching the friction raises the total again
(52 to 70 of 120), though not at every seed: seed 0 falls from 34 to 30 while
seeds 1 and 2 rise from 12 to 29 and 6 to 11, which is the same training variance
that makes seed 2 a bad run in every condition (11 to 26 of 40 in its own
engine). With 120 episodes per cell a 18-point difference is about two standard
errors: suggestive, not settled. Nothing here is a significance claim.

Two things to keep straight. First, the port is no longer a place where a grasp
cannot fail, so a policy learned there meets dynamics that exist. Second, the
port-trained policy still fails 50 of 120 in PyBullet: the two engines agree on
the state, on the tip kinematics and now on friction, and they still do not agree
on the grasp, because one holds the block with a constraint and the other with
contact. That is a modelling difference and it is not closed here.

Two tests pin this: the port's reset observation must sit at the tool tip
(129 mm past the insertion joint), and the port's reset observation must match
PyBullet's for the same seed to within a millimetre - not bit-identical, because
PyBullet lets the block settle on the pad for twenty physics steps and the port
places it exactly.

With the tip fixed and the grasp a constraint, the port's own comparison still
holds: 20 of 20 solved by the scripted expert on seeds 300-319, median 149
control steps, RCM error 7.8e-15 mm, placement error 0.00 mm - which means what
the earlier section says it means: it measures the expert's targeting, because
at that speed the block settles onto the tip.

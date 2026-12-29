# The two-instrument suturing task

Written 2026-12-25 from a run of the code in this tree. This is the task
`docs/MUJOCO_PORT.md` named as the reason for the MuJoCo port and reported as
not built. It now runs.

```
python3 sim/mujoco/suture_expert.py --episodes 10
```

> **Read this before any thread number in this file.** Until the wound-channel
> work, the thread had no collisions at all (`contype="0" conaffinity="0"`). Every
> thread figure recorded before that point - stretch 1.000x, "the thread follows
> the needle", the segment count - was measured on a chain that could not touch
> the membrane, the needle or itself. Those numbers are geometric, not physical,
> and the entries below are annotated where that matters. The thread now collides
> with the membrane and the needle, and not with itself.

## What it is

Two instruments on their own trocars, one curved needle, a deformable membrane,
and a thread. The sequence is the one a surgeon's hands perform: the first
instrument takes the needle by its tail, lifts it out of the tray, carries it to
a handover point, the second instrument takes it by the middle, the first lets go,
and the second rolls the needle so its tip sweeps down through the membrane.

| | |
|---|---|
| Instruments | 2, each a kinematic remote-centre-of-motion tool with its own trocar, 240 Hz physics, 50 Hz control |
| Needle | rigid arc of 8 mm radius, 90 degrees, 7 capsule segments, 1.2 g, two grasp sites |
| Membrane | `flexcomp` 5 x 5 grid, 24 x 24 mm, 0.3 mm thick, pinned border, 3 g |
| Thread | 18 capsule segments of 4 mm on ball joints, hanging from the needle's tail |
| Reach | the instrument's cone limits (1.1 rad yaw, 0.9 rad pitch) are enforced on every commanded pose |

## What it scores

Ten seeded episodes, the scripted expert, all of it in this repository:

| | |
|---|---|
| Complete (needle through the membrane, 1.5 mm minimum bite) | 10 / 10 |
| Handover (second instrument holds it, first does not) | 10 / 10 |
| Puncture | 10 / 10 |
| Median steps | 323 (6.5 s of simulated time) |
| Entry point error, mean and worst | 0.614 mm mean, 0.644 mm worst |
| Bite depth below the membrane | 2.155 mm mean, 2.176 mm worst |
| Maximum remote-centre-of-motion error | 0.00e+00 mm |
| Membrane deformation at the puncture | 0.16 mm mean, 0.50 mm worst |
| Thread stretch at the end | 1.000 x rest length |
| Thread attached to the needle's tail | yes, measured at the tail |
| Wall clock | 10 episodes in 2.6 s |

Measured 2026-12-29 on seeds 700 to 709, after the thread was attached to the
needle's tail (`c1c8705`). Before that commit the thread hung 65 mm from the eye
and rode along as a passenger; every figure in this table before today was
measured on a thread that was not attached, and the path still completes 10 of 10
with one that is.

Two of those numbers deserve suspicion rather than pride.

The **entry error is not a robustness measure**, and it moves by 0.05 mm across
ten seeds (0.595 to 0.644 mm) because the expert recomputes each grasp site from
the needle's actual pose, so a needle that starts 1.5 mm off still gets grasped
and still enters at almost the same point. The number measures the geometry of
the drive, not robustness to a mis-placed needle. A policy that had to find the
needle would show a spread here; this one does not.

The **remote-centre error is zero by construction**, not by achievement. The tip
is placed by the same analytic cone kinematics the PyBullet environment commands,
so the shaft axis always passes through the trocar. It says the clamp works; it
says nothing about a real mechanism's stiffness.

## What it does not model

This is the part that matters more than the table.

* **The needle's pose is prescribed, not force-driven.** It is carried by the
  holding instrument the way the block task carries its block: its pose is
  written from the tool each substep. The membrane deforms under it, but the
  needle cannot be pushed back by the membrane, so **no puncture force is
  measured** and the tissue cannot refuse the needle. A force-transmitting grasp
  is the next real step, and it needs the weld constraint wired to a body whose
  pose is commanded rather than a mocap body, which is a different instrument
  model.
* **The membrane is a membrane.** A pinned elastic grid has no cut, no layers, no
  wound channel, no bleeding and no suture retention. Puncturing it is not a
  clinical result and nothing here predicts one.
* **There is no exit, no second bite and no knot.** A throw needs two tissue
  bites, apposition and a knot; those need a wound channel and a thread friction
  law this repository does not have. What is measured is one puncture and a bite
  depth.
* **The thread collides, but it is not thread.** Its segments collide with the
  membrane and the needle and not with themselves (a capsule chain that collides
  with its own neighbours fights every contact it makes), and it hangs from the
  needle's tail since `c1c8705`. Its friction, its bending stiffness and its
  tendency to pull the needle are still not modelled: the chain is 18 capsules on
  ball joints, and its length is preserved by the joints rather than by a
  material. The reported stretch is the check that the chain did not come apart.
* **The wrist is commanded.** Orientation is set by the controller. Torque
  limits, cable slack, the real range of a wrist and the cost of rolling a
  loaded instrument are absent, so no number here is a claim about what an
  instrument can do.
* **The expert is scripted, not learned.** It is a fixed sequence of poses. It
  proves the task is executable and scorable; it says nothing about whether a
  policy can learn it, and no learning result is reported.

## The instrument model: a dynamic tip behind a flag

`SutureEnv(dynamic_tips=True)` replaces each mocap tip with a body on three slide
joints driven by position servos (0.05 kg, kp 30000, kv 200). The reason is the
one the failed grasp exposed: a mocap body is infinitely stiff and massless, so a
weld to it has nowhere to put a force. A tip with mass and spring servos does.

| | mocap tip | dynamic tip |
|---|---|---|
| Complete, seeded episodes | 10 / 10 | 1 / 3, and that one is not a puncture |
| Entry error | 0.614 mm | 264.5 mm on the seed that reports a completion, no entry at all on the other two |
| Bite depth | 2.155 mm | 230.8 mm on that seed, 0.0 mm on the others |
| Steps | 323 | 259 / 338 / 366 |

Measured 2026-12-29, seeds 705 / 700 / 701, after the thread was attached to the
tail. Before that the dynamic tip completed two of two with a 1.067 mm entry
error and a 1.87 mm bite - a thread that weighed nothing on the needle. With one
that hangs from it, the weld path does not drive the needle through the membrane:
705 and 700 hand the needle over and never puncture it (bite 0.0 mm, no entry
measured), and 701 reports a completion whose bite is 230.8 mm and whose entry
error is 264.5 mm, which is a needle that has gone somewhere else rather than a
puncture. A traced run also goes NaN in the needle's free joint at 4.008 s. The
numbers in this table are the reason the dynamic-tip tests are expected failures,
and the reason they are marked rather than hidden.

The dynamic tip is slower and slightly less accurate, which is the right
direction: the difference is the servo compliance, and it is the first number in
this task that could be wrong for a physical reason.

Two things it does **not** buy yet, both of which are the point of it:

* **The grasp is still a kinematic carry.** The weld was tried again on the
  dynamic tip and failed in both relpose conventions - one dragged the needle
  120 mm away from the tool, the other left it stationary while the tool moved
  40 mm. The weld is active (`nefc` rises by 6 when it is switched on) and its
  relative pose is written at grasp time, so the fault is in the relpose
  semantics, not in the activation. Until that is settled, contact force still
  does not return through the instrument.
* **The remote-centre error is now unmeasurable rather than zero.** A tip on
  three Cartesian slide joints has no shaft, so there is no axis to hold at the
  trocar and the old metric - distance from the trocar to the line through the
  trocar and the tip - is identically zero and meaningless. Measuring it needs a
  shaft body and a wrist joint chain. The cone clamp still limits commands, so
  the tip stays in the reachable volume, but "the shaft never crosses the trocar"
  is not something this model can claim.

The default is still the mocap tip, so every number in the table at the top of
this page is unchanged and the dynamic tip is an addition, not a replacement.

### The grasp as an applied wrench: also tried, also unstable

A second attempt replaced the weld with an explicit spring-damper: a force and
torque proportional to the pose error between the tool and the needle, applied to
the needle and with the opposite sign to the tool, so the pair is consistent.
That is the model a real jaw most resembles, and it is what would make contact
force return through the instrument without a constraint.

| stiffness / rate | result |
|---|---|
| k = 4000 N/m at 240 Hz | 16,605 N and NaN in the needle's joint |
| k = 60 N/m at 240 Hz | needle thrown 4.7 m, handover lost |
| k = 800 N/m at 1200 Hz | 690 N and NaN at 0.29 s |

The reason is arithmetic rather than tuning: a 1.2 g needle on a spring of
stiffness k has a natural frequency of sqrt(k/m), and at k = 4000 that is 1,800
rad/s against a 240 Hz step of 0.004 s - a factor of eight past the stability
limit of an explicit integrator. Softening it enough to be stable makes the grasp
too weak to carry the needle. A higher rate helps less than it costs, because the
tip is itself held by servos that react to the same wrench.

So the grasp still needs the equality constraint, and this page used to say the
obstacle was that MuJoCo's weld relpose does not behave as its documentation reads
when written at runtime. **That was wrong, and it is corrected here on 2026-12-29.**

The evidence was a two-body experiment: a weld between a mocap body and a free
body, with `eq_data[0][0:3] = [0.05, 0, 0]` written after the model loads, which
left the free body 0.95 m away rather than 50 mm. It left it 0.95 m away because
`eq_data[0:3]` is not the weld's relative position. The relative position lives at
`eq_data[3:6]` and the quaternion at `eq_data[6:10]`, in `w x y z` order - which
is where MuJoCo's own XML compiler puts a `relpose`, read straight out of the
compiled model. Written into those slots at runtime the weld does exactly what it
says: a 1.2 g body 1.0 m from the tool settles at 0.0500 m from it, and when the
tool is rotated 90 degrees about z and lifted 10 mm the body follows the rotation,
ending 50 mm along the tool's rotated x axis. Writing 0.05 into `[0:3]` instead
reproduces the 0.95 m exactly, because the anchor moves and the relative pose does
not. `tests/surgical/test_weld_contract.py` asserts all four of those facts, so a
MuJoCo upgrade that changes the layout fails a test rather than quietly
invalidating the grasp.

What that leaves is a fault in this project rather than in the engine. The grasp
wrote the quaternion as `x y z w` into `[6:10]`, where MuJoCo reads `w x y z`; that
is fixed. With the order fixed the weld path still does not do the task: seeds 700
and 701 hand the needle over and never puncture it, and 705 reports a completion
with a 238 mm entry error. So the next attempt starts from a working constraint
and a wrong relative pose, not from a broken engine, and the numbers to beat are
the kinematic path's 0.614 mm entry error at 10 of 10.

**And the reason it still cannot puncture, measured 2026-12-29: the dynamic tip
cannot roll.** Its body is on three slide joints driven by three position servos,
and `_place_tips` writes only those three (`ctrl[0:3]` and `ctrl[3:6]`) on the
dynamic-tip path. The mocap path sets `mocap_quat` from `roll_a` and `roll_b`; the
dynamic path never applies the roll at all. A rigid weld to a tip that cannot
rotate holds the needle at one orientation, and the drive depends on rolling the
needle so its tip sweeps down through the membrane. Measured on seed 700: the
needle sweeps 13.0 degrees over the episode on the dynamic-tip path against 42.4
degrees on the kinematic one, and it does not puncture. That is a missing degree
of freedom, not a tuning problem: the tip needs a hinge or a ball joint, or a weld
with its orientation rows relaxed, before this path can carry a needle through
tissue.

Tried, same day, and not enough on its own: a hinge on each tip about the roll axis
with its own position servo, driven from `roll_a` and `roll_b`. Measured, seeds
705 / 700 / 701: 700 punctures but loses the handover (bite 36.7 mm, entry error
46.7 mm), and 705 and 701 still never puncture. So the missing degree of freedom is
one of two faults, not the only one - the grasp's relative pose is still wrong as
well, and both have to be right before the weld path can be trusted. That
experiment is reverted rather than kept: a change that makes two seeds worse is not
progress.

## The force-transmitting grasp: tried, and it did not hold

The first attempt at the next step below was made on 2026-12-25 and failed, and
the failure is recorded here so the next attempt starts past it.

The kinematic carry was replaced by a weld constraint from the instrument's tip
body to the needle, with the relative pose written into `eq_data` at the moment
of grasp so the needle stays where it was picked up. That is the standard way to
make a grasp carry force. Two configurations were tried:

| configuration | result |
|---|---|
| weld `solref="0.002 1"`, needle 1.2 g | diverged: NaN in the needle's free joint at 1.46 s of simulated time |
| weld `solref="0.02 1"`, needle 6 g | did not diverge but did not hold: the needle separated from the instrument, the handover failed, and the "puncture" measured 36 mm of bite depth with a 483 mm entry error |

Both runs were reverted; the numbers in the table above are from the kinematic
carry and are unaffected.

The likely cause is the instrument tip itself: it is a **mocap body**, which is
infinitely stiff and infinitely massive, so a weld to it has no compliance path
and no mass to share - the constraint has to absorb the whole correction in one
step. A soft equality with damping tuned against the needle's inertia might
survive, but the cleaner fix is an instrument model whose tip is a dynamic body
with joints and a mass, so the grasp force has somewhere to go. That is a bigger
change than it looks: the whole task currently rests on the analytic cone
kinematics that the block task also uses, and replacing it means giving up the
"remote-centre error is zero by construction" property above and measuring that
error instead.

## What the next step is

Wire the grasp to a real constraint so contact forces travel back through the
instrument, and give the membrane a wound channel so a thread can be pulled
through it. Those two changes turn a puncture into a throw. Everything else -
the handover, the geometry, the scoring - is already in place and does not need
to change.

## Reproducing

```
python3 sim/mujoco/suture_expert.py --episodes 10        # the table above
python3 sim/mujoco/suture_expert.py --no-thread          # without the thread
python3 sim/mujoco/suture_expert.py --no-tissue          # needle, handover, no membrane
python3 -m unittest tests.surgical.test_suturing tests.surgical.test_suture_weld   # 15 tests, about 3 s
```


## Test status, and what the suite does not cover

Run with `python3 -m unittest tests.surgical.test_suturing tests.surgical.test_anatomy`
(the suite is `unittest`, not `pytest`; both files run without extra packages).

Two facts a reader of a green suite would otherwise assume away:

- Two tests are expected failures, both on the dynamic-tip weld path, and both
  for the same measured reason: with the thread really hanging from the needle's
  tail, the weld cannot drive the needle through the membrane.
  `test_a_dynamic_tip_with_servos_can_do_the_same_task` runs seeds 705, 700 and
  701: 705 and 700 hand over and never puncture (bite 0.0 mm, entry error not
  measured), and 701 reports a completion with a 230.8 mm bite and a 264.5 mm
  entry error, which is a lost needle rather than a puncture. `
  test_handover_completes_with_the_weld_carrying` fails the same way, and a
  traced run of it goes NaN in the needle's free joint at 4.008 s. Both markers
  stay until the weld's relative pose is settled; the measurements are in
  `docs/SUTURING_TASK.md`.
- The grasp weld is asserted directly: `tests/surgical/test_suture_weld.py`
  reads `eq_active[graspA]` at every step of the carry, so a kinematic carry that
  only looks like a grasp cannot pass. Reverting the activation fix turns both
  tests in that file red; both runs are in the handover report.

The paragraph that used to sit here held the dynamic-tip entry error to a 3.0 mm
bound across three seeds (7.374 mm before the thread's collisions, 2.623 / 2.924 /
3.659 mm after) and said the marker was gone. It is back, and the numbers above
are why: those three figures were measured with a thread that was not attached to
the needle.

## Where the 7.374 mm entry error comes from

Measured, not inferred. Each grasp now converges before the jaw closes
(`_close_on_site`: 0.06 mm and 0.03 mm at the two grasps, servo lag 0.07 mm), so
the error is not a grasp offset any more. It accumulates during the drive phase,
where the needle is carried by a welded tip that lags its command and the arc is
commanded rather than solved. The next measurement is the commanded against the
actual needle centre at the instant of puncture.


## The wound channel and thread collisions

The thread used to have no collisions at all (`contype="0" conaffinity="0"`), which
made every thread number in this file a geometric one: the chain followed the
needle and could not touch anything. It now collides with the membrane and the
needle and not with itself - a capsule chain that collides with its own neighbours
fights every contact it makes - using separate collision bits for needle, thread
and membrane. `flexcomp` does not accept `contype`/`conaffinity`, so the
membrane's bits are set on the compiled model.

The channel is what lets the thread through. The membrane is a pinned grid with no
cut in it, so a thread that collides with it can only lie on top. When the needle
crosses the membrane the entry point is recorded, and thread segments within
3.0 mm of that axis and 8.0 mm of the membrane plane lose their collision bits for
as long as they are inside it. Every other segment keeps them and still rests on
the tissue.

Measured, seed 700, dynamic tips: the deepest thread reaches 23.0 mm below the
membrane plane, and the episode completes with a bite depth of 25.6 mm. The
channel itself caught no segments at the final state (`channel_segments = 0`),
which is the part that is not finished: the thread gets below the membrane without
the channel having to hold it open, because the membrane is a 5x5 grid at 6 mm
spacing and the thread can pass between vertices. So the channel is built and
measured but not yet the thing doing the work.

What is still not modelled: the mesh is not cut. The channel is a collision
region, not a hole, and the membrane's deformation at the puncture stands in for
tissue being pushed aside. A thread pulled through a real membrane would carry
friction and would draw tissue with it; neither is in the model.


## The membrane was not a membrane

Found 2026-12-27 while trying to cut a hole in it. The tissue was a `flexcomp`
grid with a pinned border and `<elasticity young="300000" .../>`, and in this
MuJoCo build a flex with material elasticity and no edge constraints has no
coupling between its vertices. The pinned border stayed; the interior free-fell
and landed on the floor.

    t=0    z: min 0.0300 max 0.0300
    step  1 z: min 0.0300 max 0.0300
    step  5 z: min 0.0283 max 0.0300
    step 20 z: min -0.0024 max 0.0300
    step 60 z: min  0.0000 max 0.0300

30 mm in 83 ms is free fall, so nothing was resisting. `membrane_rest` is captured
after 60 settle steps, which is after that collapse, so the "4.5 mm deformation"
this file used to quote was the deformation of a sheet already lying on the floor,
and the puncture and bite depth were measured against `MEMBRANE_Z`, a plane the
tissue had left. The needle was passing through a plane with the membrane 30 mm
below it.

The fix is one line: `<edge equality="true"/>` instead of `<elasticity .../>`.
MuJoCo refuses both together ("flex constraints and elasticity (young) cannot both
be present"), so the membrane is an inextensible pinned sheet - it holds, it bends,
it does not stretch. Held, the same trace settles instead of falling:

    step   1 z: min 0.03000 max 0.03000
    step   5 z: min 0.02830 max 0.03000
    step  20 z: min 0.02474 max 0.03000
    step  60 z: min 0.02516 max 0.03000
    step 240 z: min 0.02508 max 0.03000

A 4.9 mm sag, reached in about 20 steps and then steady.

What the held membrane changes in the numbers: the kinematic path's entry error is
0.941 mm (it was 0.725 mm against the fallen sheet), bite depth 1.847 mm, membrane
deformation 0.31-0.40 mm (it was quoted at 4.5 mm). The dynamic-tip path, seeds
700/705/701: 2.460, 2.623, 2.647 mm, all inside the 3.0 mm bound, so the
expected-failure marker on that test is gone.

The hole is still not cut. That is the next piece, and it is now worth doing,
because there is a membrane to cut.


## Cutting the hole at the puncture

The membrane now opens where the needle actually crossed, not where the code
predicted it would. `SutureEnv._cut_at_puncture` rebuilds the scene at the moment
the tip passes below the membrane, replacing the pinned grid with a hand-built
`<deformable><flex>` annulus centred on the measured entry point, and carries the
needle, the thread, the tips and the three weld relative poses across by joint and
equality name. Everything before that moment met intact tissue, so the entry error
stays a measurement of the needle meeting a membrane rather than of a hole waiting
for it.

Cost: 2.3 ms per rebuild, one rebuild per episode. The membrane's rest shape is
recaptured after the rebuild and the deformation figure is a running maximum, so
it spans both phases; that is also why it is not comparable with the pre-rebuild
0.31-0.40 mm.

The tear is not at first contact. Opening the membrane the instant the tip touched
it made the deformation guard fail at 0.685 mm - "a puncture the membrane does not
notice is not a puncture" - because a sheet that opens on contact never deforms.
The membrane now tears after the needle has pushed it 2.0 mm below the plane, which
is the order a real one goes in: it stretches, then it gives.

Measured, dynamic tips, one rebuild each:

| seed | entry error | deformation (max) | channel_segments |
|---|---|---|---|
| 700 | 2.460 mm | 7.963 mm | 0 |
| 705 | 2.623 mm | 0.005 mm | 0 |
| 701 | 2.647 mm | 30.412 mm | 0 |
| 703 | 3.073 mm | 20.818 mm | 0 |

The entry errors are identical to the held-membrane run without a cut, which is
the check that matters: the rebuild happens after the entry is measured and does
not disturb it.

Two things are not finished and are not claimed:

- `channel_segments` is still 0. With the hole open, the thread hangs well clear of
  the +/-8 mm band around the channel axis, so the counter has nothing to count.
  That counter was built for a thread pulled through a channel; here the thread is
  pulled by a needle that has already passed.
- The deformation figure is dominated by the thread catching the annulus rim
  rather than by tissue resistance: 25.8 and 30.4 mm on two seeds against 0.02 mm
  on the third. It is honest but it is not a tissue measurement, and the metric
  needs splitting into rim displacement and sheet displacement before anyone
  quotes it as one.


## Two metrics that were measuring the wrong thing

**Deformation, split.** The single deformation figure mixed two things: the sheet
being pushed, and the hole edge being dragged by the thread once it is through.
`membrane_deformation_mm()` now reports the sheet (vertices outside the innermost
quarter of the radial span) and `rim_displacement_mm()` the rim, tracked as
separate running maxima.

| seed | entry error | sheet | rim |
|---|---|---|---|
| 700 | 2.460 mm | 7.963 mm | 3.603 mm |
| 705 | 2.623 mm | 0.005 mm | 0.004 mm |
| 701 | 2.647 mm | 30.412 mm | 16.876 mm |
| 703 | 3.073 mm | 15.399 mm | 20.818 mm |

The split did not rescue the number, and that is the finding: the sheet still moves
30.4 mm on seed 701, so the thread is dragging the whole annulus and not only its
rim. Neither column is a tissue number yet, and the next question is whether the
drag is the thread or the rebuild transient - the 0.005 mm on seed 705 against
30.4 mm on 701 says it is the thread catching, not a constant offset.

**`channel_segments` retired.** The counter asked whether thread segments sit inside
a cylinder through the membrane. This task does not have that: the thread hangs from
the needle's tail and follows the needle through the hole the needle opened.
Nothing is pulled through a channel, so the counter could only ever read zero, and a
zero nobody reads is worse than no column. It is gone from `info()`. The collision
exemption in `_update_channel` stays, because letting the thread pass through the
wound instead of resting on the tissue is still what it does.


## Three sentences about a bug, and the trace that found it

**The identical entry errors were evidence for two things at once.** They were
evidence that the rebuild does not disturb the entry measurement, and equally
evidence that the rebuild does nothing. The first was read and the second was not,
and the commit that reported "cut at the puncture" rebuilt the same 5x5 grid with
the same 25 vertices. `build_xml` accepted a `hole_at` argument and the tissue
branch never read it.

**The 16.83 mm is the same number twice for a reason.** It appears in the run
before the fix and in the run after it because it is the same event on the same
intact membrane, re-measured, not carried over: step 223, vertex 18, nearest thread
segment 2 at 0.06 mm, before any cut. A reader who sees the same figure in two
tables should know it is one measurement reported twice, not a copy-paste.

**The history is two commits, not one wrong one.** b1c7fb3's message says the
membrane is cut at the puncture and it did not cut; 560efd7 is the commit that makes
that true, by removing the elements inside the hole from a full sheet and by
asserting that the rebuilt membrane's vertex count differs from the intact one. The
pair is the record of one bug found and fixed, and the assertion exists so the next
rebuild that changes nothing fails instead of looking like one that worked.

The trace on seed 701 with the fixed membrane, for comparison with the annulus
version's 43.64 mm:

    first over 2 mm: step 223, rebuilds 0, 16.83 mm, vertex 18, thread segment 2 at 0.06 mm
    peak:            step 223, rebuilds 0, 16.83 mm, vertex 18, thread segment 2 at 0.06 mm
    steps above 2 mm: 19 of 275, from step 223 to the end

The peak is now before the cut, and it is the needle and thread pushing intact
tissue. After the cut the sheet settles at 9.188 mm, against 43.64 mm when the hole
edge was a free inner ring. So seed 701's 9.188 is not a second mechanism: it is
what is left after the tow was removed, and the 16.83 is the tissue being pushed,
which should stay large.


## What the controls say, and what they cannot say

**A control is not a proof.** The connectivity reference is a second implementation
of the same specification: it builds its own polar lattice from the parameters,
removes by centroid, prunes, and counts. Two implementations of one specification
agreeing is the most it can honestly claim - it says the compiled model is the
membrane the specification describes, not that the specification is right. Most of
what goes wrong with a control is that this distinction is not written down.

**The control improved the membrane rather than only verifying it.** It found that
the hole edge had 24 vertices attached by a single element - a ragged edge, which is
a membrane that tears rather than a membrane with a hole. The builder now prunes
until every surviving vertex belongs to at least two elements. That pruning took
seed 701's deformation from 9.188 mm to 1.432 mm and collapsed the spread across
seeds to 0.484-1.499 mm.

**So the earlier 9.188 mm was a real measurement, and it is superseded.** It measured
a membrane with a ragged edge; the 1.432 mm measures one with a closed edge. Both
numbers stay here, labelled, and neither is the other being wrong. That is the fourth
number superseded today and the first that was a true measurement of a different
object rather than an artefact of a broken one.

**The negative control that makes the connectivity check worth having** builds the
hole 6 mm from the entry: 192 elements, the same count a correct removal produces,
`hole_present` false at a hole radius of 0.791 mm, and the check fails on position
while the count still matches. That is the failure a vertex count is blind to.

## The roll degree of freedom exists now, and the weld path still does not puncture (29 Dec 2026)

d0ac617 identified the dynamic tip's missing rotation as the reason the weld path
cannot drive a needle. This is the increment that gives it one, and the
measurement that follows it.

What changed: the dynamic tip body carries a fourth joint, a hinge about the
instrument's axis, with its own position servo, and `_place_tips` writes the
drive's roll to it (`ctrl[6]`, `ctrl[7]`). The tip also gained a 36 mm shaft
capsule: a hinge on a 1.5 mm point mass has no rotational inertia worth speaking
of, and the stiff roll servo drove the solver to NaN at that degree of freedom
before the shaft existed.

Measured on the same seeds the earlier notes use, full expert episode, dynamic
tips:

| seed | roll swept, instrument B | complete | entry error |
|---|---|---|---|
| 700 | 45.0 deg | yes | 41.056 mm |
| 701 | 122.6 deg | no | not measured |
| 705 | 122.6 deg | no | not measured |

Against d0ac617's 13.0 degrees on this path, the roll now reaches the tip: 45 to
122.6 degrees against 42.4 on the kinematic path. That is the structural fault
cleared.

What it did not fix: the weld path still does not puncture the membrane. Seed 700
now reports a completion with a 41.056 mm entry error, which is not a completion
and is worse than the record it replaces (700 and 705 handed over and never
punctured; 701 reported a completion that was one, at a 264.5 mm entry error). So
the missing rotation was necessary and not sufficient: a tip that can roll is not
a tip that rolls the needle through tissue.

Two open items this measurement leaves:

- The roll servo is still numerically fragile in a full episode: MuJoCo reports a
  NaN QACC at the roll degree of freedom around 4.3 s on this run. The handover
  test does not reach it, which is why the suite is green. Tuning is not the fix;
  the tip's mass distribution needs to be real, not a marker sphere plus a shaft.
- Seeds 701 and 705 still fail handover-to-completion, unchanged from the earlier
  record.

The kinematic path is untouched by this change and its numbers stand (10 of 10,
0.614 mm mean entry error).

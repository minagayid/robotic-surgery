# What the simulation proves, and what it does not

This page is the plain-language boundary for the simulated laparoscopic task in
`sim/laparoscopic/`. Read it before reading any number from that directory.

## What it proves

A learned controller can drive a laparoscopic instrument through a complete
manipulation task in a physics simulator, on hardware with no GPU.

Specifically, in simulation:

1. The instrument can only enter and move through one fixed point, the trocar.
   The shaft never sweeps sideways through the body wall, and that holds to
   about 1e-14 mm across every episode we ran.
2. A scripted controller solves the task: pick a block off a pad, lift it,
   carry it 60 mm, set it down inside a marked target, release, withdraw. It
   succeeded in 20 of 20 randomised episodes.
3. A policy trained only from demonstrations and its own mistakes solves the
   same task. The weights shipped in this repository score 16 of 20 on 20 fresh
   randomised episodes (2.31 mm mean placement error), 14 of 20 with 0.5 mm of
   observation noise and 9 of 20 with 1.0 mm. It is a small NumPy network,
   trained on a CPU in under a minute.
4. The environment, the expert, the evaluation harness and the control path are
   reproducible: one dependency (PyBullet), one command to evaluate, one to
   record a video, and tests that run without a GPU. **The learned policy's
   training is not yet reproducible.** Re-running the shipped training script
   with its own defaults reaches 8 of 20 on fresh episodes, and small changes
   to epochs, learning rate or demonstration count collapse it to 0-2 of 20. The
   17 of 20 quoted in earlier versions of this page was measured on the episodes
   the checkpoint was selected on and cannot be regenerated. The shipped weights
   are better than anything the pipeline can retrain today; see the
   reproducibility table in
   [LAPAROSCOPIC_SIM.md](LAPAROSCOPIC_SIM.md#reproducibility-check-2026-12-21).

That is a software result. It says the control path, the simulator integration,
the learning loop and the evaluation harness all work end to end.

## What it does not prove

- **It is not surgery.** There is no tissue, no blood, no anatomy, no
  deformation, no camera, no wrist, no force feedback, and no patient. The task
  is a block on a pad. The procedure engine's patient side separately carries
  spherical tissue bodies and a linear blood-loss model
  ([COMPLICATIONS.md](system/COMPLICATIONS.md)); that model produces a millilitre
  count from a rate, which is not blood.
- **It is not a surgical robot.** The instrument is a simplified model with a
  remote centre of motion. It is not the dVRK PSM and it has never touched
  hardware.
- **It is not a clinical or certified system.** There is no quality system, no
  hazard analysis for a patient, no regulatory clearance, and no clinical
  evidence. Nothing here may be used to make a decision about a person.
- **The grasp is simplified.** When the jaws close on the block, a stiff
  constraint holds it. Real grasping involves contact, slip and deformation,
  and this does not simulate them.
- **The numbers are simulator numbers.** 16 of 20 means the policy works in
  this simulator on this task. It does not transfer to a real instrument, a
  real camera, or a different task without new work and new measurement.

## What would have to be true before it meant more

- A deformable-tissue simulator at useful fidelity, which needs either a large
  source build (LapGym on SOFA) or RTX hardware (Isaac Sim).
- A policy that sees the endoscopic camera image instead of the object's
  position, trained and evaluated the same way.
- Two instruments and a handover, which is what the real peg-transfer drill is.
- Phantom, ex-vivo and cadaver validation, a quality management system and
  independent clinical review.

None of those is a compute problem alone. The first two are the next
engineering steps; the last one is a clinical programme.

## The next step, and what it would take

The obvious next version keeps this task and this simulator and replaces the
11-number observation with the rendered endoscopic image: a small convolutional
network, the same demonstrations, the same evaluation harness, and a comparison
against the state-based policy on the same held-out layouts.

It was not started in this pass because it does not fit the available time on
CPU-only hardware: rendering frames for every training step, then training a
convolutional network without a GPU, is hours of compute, not minutes, and a
half-trained vision policy would produce a number that means less than no
number at all. What it needs is either several hours of CPU time for a
low-resolution version, or a free GPU session for a full one.

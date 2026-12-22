# Surgical simulation on free, CPU-only hardware

Trial date: 2026-12-16. The question this answers: the project owner has no
NVIDIA RTX machine and no lab, so which open surgical simulation stacks can
actually run on free CPU compute, and which of them can be driven by a learned
policy?

This extends `docs/SIMULATION_PLATFORMS.md`, which recorded the Isaac Sim
verdict and the MuJoCo two-link demo. The finding there stands: Isaac Sim needs
an NVIDIA GPU and the free Kaggle T4 image could not initialise its graphics.
This document covers the open surgical stacks specifically.

## What each stack needs, checked against its own documentation

| Stack | Physics | Rendering | What it needs to run | Runs here? |
|---|---|---|---|---|
| **AMBF** (WPI-AIM) | Bullet, C++ | CHAI3D / OpenGL, GLFW | Built with CMake against CHAI3D, Eigen, yaml-cpp; ROS for its full feature set; tested on Ubuntu 16.04/18.04; real-time OpenGL window for the simulator | **No.** Not a pip install, needs a desktop OpenGL context, and its Python client drives the running OpenGL simulator. |
| **SurRoL** (med-air) | PyBullet | OpenGL / EGL through PyBullet | Python 3.7, a pinned Gym 0.15.6, TensorFlow 1.14 and baselines for its RL runs; the Dev branch adds Taichi for soft bodies. Ships a dVRK PSM URDF at `surrol/assets/psm/psm.urdf` | **Partly.** PyBullet installs and renders on CPU here, but SurRoL's own pinned stack (Gym 0.15.6 + TF 1.14 on Python 3.7) is not something a current Python 3.10 machine can install cleanly, and its baselines are GPU-oriented. |
| **LapGym** (Scheikl et al., JMLR 2023) | SOFA (FEM soft bodies) | Godot | The SOFA framework compiled from source plus its plugins, and a Godot binary for the visual scenes | **No.** SOFA is a large C++ build with its own dependency chain; not feasible in a CPU container inside a working session. |
| **Surgical Gym** (2023) | GPU-batched physics | GPU | An NVIDIA GPU with CUDA for both physics and RL | **No.** GPU-only by design. |
| **PyBullet** (Bullet 3, zlib licence) | Rigid bodies, contacts | TinyRenderer software rasteriser, no GPU | `pip install pybullet`; DIRECT mode needs no display | **Yes.** Verified: a URDF instrument loads, physics steps at 240 Hz, and `getCameraImage` returns frames through TinyRenderer on one CPU core. |

Sources: `github.com/WPI-AIM/ambf` (README), `github.com/med-air/SurRoL`
(README, `surrol/assets/psm/psm.urdf`), `github.com/ScheiklP/lap_gym` and the
LapGym JMLR paper, the Surgical Gym paper (arXiv 2310.04676), and the PyBullet
quickstart guide.

## What was built on the stack that runs

`sim/laparoscopic/` is a self-contained PyBullet environment: a trocar-mounted
instrument with a remote centre of motion, a two-finger jaw, a 10 mm block, two
work pads, a scripted expert, a NumPy imitation-learning pipeline, closed-loop
evaluation, and an MP4 recorder. It needs one dependency, `pybullet`, and no
GPU.

Measured on one CPU core:

- scripted expert: 20/20 episodes, median 178 control steps (8.9 s of simulated
  operating), mean placement error 2.08 mm;
- learned policy (behaviour cloning plus DAgger): 17/20 episodes, median 172
  steps, mean placement error 2.38 mm, and 15/20 with 0.5 mm observation noise;
- RCM deviation at the trocar: about 1e-14 mm across every episode.

## Limits of this proof

- One instrument, one rigid block, no tissue, no camera, no wrist, no force
  feedback. Real peg transfer uses two instruments and a handover.
- Grasping is a stiff constraint created when the jaws close, not a solved
  contact problem. Slip inside the jaws is not simulated. Details and the
  reason are in `sim/laparoscopic/README.md`.
- A PyBullet rigid-body task is not a surgical model. Success here says the
  learning loop and the control path work end to end; it says nothing about
  patient anatomy, tissue behaviour or clinical safety.

## What would need hardware

- Deformable tissue interaction at useful fidelity: LapGym/SOFA on a machine
  that can compile and run it, or Isaac Sim with RTX access.
- Camera-based (endoscopic image) policies at scale: GPU training.
- Anything resembling surgical validity: phantom, ex-vivo and cadaver work, and
  a quality system, none of which is a compute problem.

## Reproducibility check, 2026-12-21

The numbers above were re-measured on a fresh machine today (Python 3.10,
pybullet installed from the current wheel, same CPU-only path). The committed
weights still hold up; retraining them from the shipped code does not.

| Measurement | Result |
|---|---|
| Committed `policy_bc.npz`, 20 fresh episodes (seeds 600-619), no noise | 16/20, mean placement error 2.31 mm |
| Same, 0.5 mm observation noise | 14/20, 2.34 mm |
| Same, 1.0 mm observation noise | 9/20, 7.79 mm |
| Retrained with the shipped defaults (24 demos, 80 epochs, 3 DAgger rounds), best round | 9/20 on the selection seeds, 8/20 on the fresh seeds |
| Retrained, 60 epochs instead of 80 | 0/20 in every round |
| Retrained, 48 demonstrations instead of 24 | 1/20 at best |
| Retrained, learning rate 1e-3 instead of 2e-3 | 0/20 in every round |
| Retrained with observation-noise augmentation | 2/20 at best |
| Committed weights with an exponential observation filter at inference | 0-2/20 |

So the 17/20 headline is **not reproducible from this repository's own training
code today**: the same script, the same seeds and the same machine reach 8-9/20,
and small changes to epochs, learning rate or demonstration count collapse the
policy to zero. The committed artifact is better than anything the pipeline can
regenerate, which means the training loop is on a knife edge and the earlier
number was one lucky configuration rather than a stable result.

This does not change what the simulation is worth - the expert still solves the
task 20/20 and the control path and refusal logic are unaffected - but it does
mean the learned-policy number should be quoted as "the committed policy scores
16/20 on fresh seeds", not as "this pipeline trains a policy that scores 17/20".

The harness can reproduce every row: `--epochs`, `--lr`, `--seed-offset`,
`--noise-aug` and `evaluate(..., ema=)` in `sim/laparoscopic/train_bc.py`.

### What fixed it: choose on validation, report on held-out

`sim/laparoscopic/stability_grid.py` trains a grid of configurations (epochs
80/120/160 by three seed offsets), chooses one on a validation block
(seeds 400-419) and evaluates the chosen checkpoint once on a held-out block
(seeds 600-619) that nothing in the selection saw. Measured 2026-12-21:

| Configuration | Validation (seeds 400-419) | Round successes (BC, DAgger 1-3) |
|---|---|---|
| 120 epochs, seed offset 1000 | **13/20**, 2.48 mm | 0, 0, 13, 0 |
| 80 epochs, seed offset 0 | 11/20, 17.31 mm | 0, 5, 11, 1 |
| 160 epochs, seed offset 1000 | 8/20, 19.95 mm | 0, 8, 4, 0 |
| 160 epochs, seed offset 2000 | 8/20, 8.60 mm | 0, 2, 8, 0 |
| 120 epochs, seed offset 2000 | 3/20, 10.76 mm | 0, 3, 3, 0 |
| 160 epochs, seed offset 0 | 2/20, 29.39 mm | 0, 1, 0, 2 |
| 120 epochs, seed offset 0 | 1/20, 19.78 mm | 0, 1, 0, 0 |
| 80 epochs, seed offset 2000 | 1/20, 36.26 mm | 0, 1, 0, 0 |
| 80 epochs, seed offset 1000 | 0/20, 45.41 mm | 0, 0, 0, 0 |

Chosen on validation, the 120-epoch/seed-1000 checkpoint scores **15/20 on the
held-out block** (75 per cent, mean placement error 7.08 mm, median 205 control
steps). That is the number this pipeline can now defend: it was selected without
looking at the held-out episodes, and re-running the grid reproduces it because
every seed in it is fixed.

Widened to 40 held-out episodes (seeds 600-639), the chosen checkpoint scores
**32/40 (80 per cent)**, mean placement error 6.78 mm, median 200 steps, against
the shipped artifact's **35/40 (87.5 per cent)** and 2.29 mm on the same block.

### The wider validation block, same answer

Re-run with a validation block twice the size (seeds 400-439, 40 episodes), the
same configuration wins: 120 epochs at seed offset 1000, 27/40 on validation
(67.5 per cent, 5.07 mm), ahead of 80/0 at 25/40, 160/1000 at 18/40, 160/2000 at
14/40, 120/2000 at 9/40, 120/0 at 5/40, 160/0 at 4/40, 80/1000 at 2/40 and
80/2000 at 1/40. Its held-out score is unchanged at 32/40, because the held-out
block was never consulted either time.

That the choice survived a doubled validation block is the useful part: the
configuration is not an artefact of a 20-episode sample, even though the
selection over nine configurations still flatters whichever one wins.

Read the three limits with it. Twenty episodes was a small block, and even at 40
the interval around 32/40 is roughly 64 to 90 per cent and around 35/40 roughly
73 to 95 per cent - the two overlap, so the pipeline has caught up with the
shipped artifact rather than beaten it, and neither number is a claim to a
decimal. Nine configurations means the validation block chose the best of nine
on a 20-episode sample, which flatters the winner; widening the validation block
is the next thing to do, not adding more configurations. And the retrained
checkpoint's placement error is three times the shipped one's, so it succeeds
more slowly and less precisely even when it succeeds.

## What made it reproducible, 2026-12-22

The section above ends with a pipeline that could not regenerate its own
artifact. This one records what changed, measured on the same machine and the
same PyBullet wheel.

Two things were wrong, and each was isolated by running the other one alone.

**1. The demonstrations had no recovery data.** The expert drives one clean
trajectory. A policy cloned from it has never seen a state a few millimetres
past a phase boundary, and this task has several: lift until the block is 45 mm
clear, lower until it rests on the pad, close the jaws when the block is between
them. A behaviour-cloned policy overshoots one of those once and never comes
back. A trace of the first failure shows it exactly: the jaws close, the block
is grasped, the policy keeps commanding "lift", the tip runs into its insertion
limit, and the next 200 steps are spent stuck against it with the block 100 mm
from the target. The fix is to give the expert's rollouts action noise: execute
a noisy action, but label the state that was actually reached with the expert's
action. That is recovery data, and it is what a person watching an expert would
imitate too.

**2. The input contained the previous action.** The 15-number input was the
11-number state plus the last command, on the theory that the command carries
the expert's phase. At run time that slot holds the policy's own smooth output,
not the expert's saturated one, so the cue is not there. It is worth being
precise about the size of this effect, because it is larger than expected: with
recovery data present, the legacy input still scores 0/40.

Ablation, all on closed-loop episodes the training run never saw:

| Input | Demonstrations | Closed-loop success |
|---|---|---|
| state + previous action | 40 clean | 0/20 |
| state only | 40 clean | 0/20 |
| state only | 40, 0.2 action noise | 14/20 |
| state + previous action | 160, 0.2 action noise | 0/40 |
| state only | 80, 0.2 action noise | 38/40, 39/40, 28/40 (three training seeds) |
| state only | 160, 0.2 action noise | 38/40, 40/40, 40/40 (three training seeds) |

The last two rows are the reason the default is 160 demonstrations and not 80:
80 works twice out of three and collapses to 28/40 once, and 160 has not been
seen to collapse. Training is 27 seconds on one CPU core either way, so the
larger set costs nothing.

The shipped defaults now produce `artifacts/policy_bc_recovery.npz`:

| Block | Success | Median steps | Mean placement error |
|---|---|---|---|
| seeds 400-439, the run's own reporting block | 40/40 | 207 | 2.23 mm |
| seeds 600-639, held out | 40/40 | 207 | 2.15 mm |
| seeds 800-839, fresh | 40/40 | 206 | 2.19 mm |
| seeds 600-639, 0.5 mm observation noise | 38/40 | 203 | 1.99 mm |
| seeds 600-639, 1.0 mm observation noise | 29/40 | 200 | 2.24 mm |

For comparison on the same held-out block, the 2026-12-16 artifact scores 35/40
at 2.29 mm and the scripted expert 40/40 at 2.09 mm. The learned policy is
therefore level with the expert on success and 0.06 mm behind it on placement
precision, while taking about 30 more control steps (1.5 s of simulated
operating) to finish. Under 1.0 mm observation noise it holds 29/40 where the
older artifact held 9/20.

Read the limits with the numbers. Forty episodes puts the interval around 40/40
at roughly 91 to 100 per cent, so this is "it no longer fails on these blocks",
not "it cannot fail". The demonstrations themselves are not clean: with 0.2
action noise, only 95 of 160 noisy expert rollouts end in success, so the
training set deliberately contains recoveries and some failures. The 3 mm
success radius is a task definition, not a clinical tolerance. Nothing here is
evidence about tissue, two-instrument handover, or a real instrument.

`train_bc.py --dagger N` still runs the DAgger loop of the previous section, and
`stability_grid.py` still reproduces the nine-configuration grid, both unchanged
in behaviour. Neither is needed for the default recipe: DAgger defaults to 0
rounds now because the noise-based demonstrations already cover the states the
policy visits.

## Vision only, 2026-12-22

Every learned policy in this repository reads the 11-number state; nothing here
had ever tried to see. `sim/laparoscopic/vision_baseline.py` closes that gap as
far as a dependency-free linear model can, and records where it stops.

The setup is the honest one: demonstrations are noisy expert rollouts rendered
through the endoscope camera, the observation is the frame box-averaged to 60x80
and cropped to the work box (about 6,700 numbers), the model is a fixed random
projection to 1024 dimensions plus a ridge read-out fitted in closed form, and
evaluation is closed loop on seeds nothing was fitted on.

| Model | Closed-loop success | Mean placement error |
|---|---|---|
| Linear read-out, 60x80 frames, four demonstration seeds | 1-3 of 16 | 30-43 mm |
| The same model, one earlier crop variant | 7 of 16 | 34 mm |
| State-only policy of `train_bc.py` | 40/40 (seeds 600-639) | 2.15 mm |

Two things are visible in those numbers. The spread across seeds is the first:
this is not a policy that either works or does not, it is one whose behaviour
depends on which thirty demonstrations it saw and on details as small as where
the crop falls, which is what a linear read-out of pixels looks like when the
task needs discrete decisions. The second is resolution: at a 15x20 grid the
10 mm block is under two pixels and an exploratory run of the same model never
picked it up at all (0 of 20, placement error equal to the pad separation, so
the block never left the source pad), while at 60x80 the block is about five
pixels, the instrument reaches it, and the failures move to the phase
boundaries: the jaws close on the way down because a linear model averages
"descend" and "close" into one command.

Iterative relabelling did not rescue it (3/16 before, 2-4/16 after three DAgger
rounds, in the exploratory harness). The fix is a nonlinearity the model does
not have: a convolutional encoder trained end to end, which needs a framework
this repository deliberately does not depend on, or a camera resolution where
the block is a stable shape rather than five pixels, or several hundred
demonstrations. None of those is a flag on the script.

What this changes in the project's claims: nothing about the state policy, which
stands as measured, and nothing about the learning pipeline, whose policy is
still nearest-neighbour retrieval over mock records. What it adds is a measured
statement where there was none: the repository can now say what a cheap vision
policy reaches on this task, and why that is not a controller.

### Then with a convolutional encoder

`sim/laparoscopic/vision_cnn.py` repeats the experiment with a small
convolutional encoder (16-32-32 channels, 64-unit head) trained with Adam on
mean squared action error, on the same frames and the same noisy demonstrations.
Torch is an optional extra (`pip install -e ".[vision]"`); the core package and
CI still run without it. One configuration throughout: 60 epochs, batch 128,
learning rate 1e-3, 16 closed-loop episodes per block, blocks 700-715 and
800-815, nothing selected on either block.

| Configuration | Block 700-715 | Block 800-815 |
|---|---|---|
| 60 demonstrations, training seed 0 | 11/16 | 8/16 |
| 60 demonstrations, training seed 1 | 3/16 | 4/16 |
| 60 demonstrations, training seed 2 | 0/16 | 0/16 |
| 60 demonstrations, training seed 3 | 2/16 | 2/16 |
| 150 demonstrations (episodes 100-249), all rollouts | 0/16 | 1/16 |
| 150 demonstrations, successful rollouts only (89 of 150) | 5/16 | 7/16 |
| Linear read-out of the same frames, four demonstration seeds | 1-3/16 | - |
| State-only policy of `train_bc.py` | 40/40 on seeds 600-639 | - |

**Correction, 2026-12-22.** An earlier version of this section reported 9/16 and
10/16 for the convolutional encoder. Those were the best of four training seeds
on one set of demonstrations, not a typical result: the same data and the same
recipe with three other initialization seeds gives 3/16 and 4/16, 0/16 and 0/16,
and 2/16 and 2/16. The corrected claim is the table above.

What the table says, in order of how much it matters:

1. **The spread is the result.** At a fixed configuration, changing nothing but
   the training seed moves the success count from 0 to 11 of 16. No comparison
   between data sizes means anything until that spread is smaller than the
   effect being measured, and it is not.
2. **Demonstration count is not the lever, and failed rollouts are part of the
   poison.** Growing the demonstrations from 60 to 150 made the policy worse
   (0-1 of 16), which cannot be a data-scarcity effect because the 150 set
   contains the 60 set. Dropping the rollouts the noisy expert itself failed
   (89 of 150 succeed) recovers it to 5-7 of 16, so bad demonstrations do
   damage; but it does not beat the best 60-demonstration run, so filtering is
   not the whole story either.
3. **The failures are precision, not blindness.** Mean placement error on the
   weak runs is 15-55 mm against a 3 mm success radius, and the good runs sit at
   10-23 mm: the block usually reaches the right part of the pad and misses the
   tolerance, or is never picked up at all when the run is bad.
4. **Two things did not help, both measured.** One DAgger round on a 60-epoch
   model dropped it from 9/16 to 2/16, and 120 demonstrations at 35 epochs
   reached 0/16 at 21-29 mm, undertrained rather than overfitted.

`vision_cnn.py --runs N` trains N models with different training seeds and
reports the distribution, and every checkpoint it writes records both seeds, the
demonstration range and the training seed, so a reader can tell which of the
four above they are looking at without rerunning anything.

The honest next step is not another architecture and not more demonstrations:
it is a training procedure whose outcome does not swing from 0 to 11 of 16 on
the initialization seed, which probably means several trained models per
condition and reporting the distribution rather than one run, and only then
asking what data size buys. Until that exists, the vision path stays an
experiment and the state-only policy remains the result that works.


# Laparoscopic transfer: a simulated task the model executes

This directory holds a small, reproducible proof that the learning stack in
this repository can drive a laparoscopic instrument through a real task in a
physics simulator on CPU-only hardware, with no GPU, no lab and no paid
software.

> Scope: research and simulation only. Nothing here is a certified, clinical
> or validated surgical system, and every output is a simulation result that a
> clinician would have to check before it meant anything about a patient.
>
> Read [docs/WHAT_THE_SIMULATION_PROVES.md](../../docs/WHAT_THE_SIMULATION_PROVES.md)
> first: it says in plain language what this proves and what it does not.

## What runs

| Piece | What it is |
|---|---|
| `env.py` | The task: a block-transfer drill on a work box, driven through a trocar-mounted instrument with a remote centre of motion (RCM). PyBullet physics at 240 Hz, control at 20 Hz, rendering with PyBullet's software rasteriser. |
| `assets/psm_lite.urdf` | The instrument: yaw and pitch about the trocar, insertion along the shaft, and a two-finger jaw. It is not the dVRK PSM (no wrist, no roll), but it has the property that matters: the shaft can only rotate and slide through one fixed point. |
| `expert.py` | A scripted phase machine that solves the task with proportional tip control. It is the baseline and the source of demonstrations. |
| `policy.py` | A 15-11-64-64-4 NumPy network. No PyTorch, no GPU. |
| `train_bc.py` | Behaviour cloning from the expert, then DAgger: run the learned policy, label the states it actually visits with the expert, retrain. Keeps the best checkpoint. |
| `evaluate.py` | Closed-loop evaluation over randomised episodes. |
| `record.py` | Renders a run and encodes an MP4 with ffmpeg. |

## Task

A 10 mm block sits on a source pad. The instrument must approach it, close the
jaws on it, lift it 45 mm clear, carry it 60 mm across the work box, lower it
onto a marked target pad, release it, and withdraw. Success means the block
ends up within 3 mm of the target mark, resting on the pad, with the jaws open
and the instrument clear.

Both pads move by up to 2 mm per episode, so a policy cannot simply replay one
trajectory.

## Measured results

Two checkpoints ship, and the gap between them is the useful part.

`artifacts/policy_bc_recovery.npz` is what `python3 train_bc.py` produces with its
current defaults: 160 expert demonstrations collected with 0.2 action noise, the
11-number state as input, 150 epochs, 27 seconds on one CPU core. Every number
below comes from a block the run itself never looked at.

| Block | Policy | Success | Median steps | Mean placement error |
|---|---|---|---|---|
| seeds 400-439, the run's reporting block | `policy_bc_recovery.npz` | 40/40 | 207 | 2.23 mm |
| seeds 600-639, held out | `policy_bc_recovery.npz` | 40/40 | 207 | 2.15 mm |
| seeds 800-839, fresh | `policy_bc_recovery.npz` | 40/40 | 206 | 2.19 mm |
| seeds 600-639, 0.5 mm observation noise | `policy_bc_recovery.npz` | 38/40 | 203 | 1.99 mm |
| seeds 600-639, 1.0 mm observation noise | `policy_bc_recovery.npz` | 29/40 | 200 | 2.24 mm |
| seeds 600-639 | `policy_bc.npz`, the 2026-12-16 artifact | 35/40 | 173 | 2.29 mm |
| seeds 600-639 | scripted expert | 40/40 | 178 | 2.09 mm |

The same recipe re-run with three different training seeds reaches 38/40, 40/40
and 40/40 on the validation block, so the result is a property of the pipeline
rather than of one lucky initialization. `python3 evaluate.py --episodes 40
--seed0 600` reproduces any row above, and `--weights artifacts/policy_bc.npz`
reproduces the older one.

Two things changed to get there, both measured rather than argued:

1. **The demonstrations carry recovery data.** The expert alone drives one clean
   trajectory, and a policy cloned from it has never seen the states just past a
   phase boundary, so the first small overshoot (lifting a few millimetres too
   far, closing the jaws one step early) is unrecoverable. Adding 0.2 Gaussian
   noise to the action the expert executes, while keeping the label as the
   expert's action at the state that was actually visited, turns that into
   recovery data. On 40 demonstrations this alone moves closed-loop success from
   0/20 to 14/20.
2. **The input no longer contains the previous action.** The old 15-number input
   was the state plus the last command, on the theory that the command carried
   the expert's phase. At run time that slot holds the policy's own smooth
   output instead of the expert's saturated one, so the cue the network learned
   to read is simply not there. With recovery data and the legacy input the
   policy still scores 0/40; with the same data and the state alone it scores
   40/40.

The history is worth keeping in view. The 2026-12-16 artifact was the only thing
that worked: re-running the training script of that day reached 8-9/20, and
small changes to epochs, learning rate or demonstration count collapsed it to
0-2/20. That is why the earlier pages quoted 16/20 as "a property of the shipped
weights, not a reproducible training result". The default pipeline no longer has
that caveat. The old artifact, the nine-configuration grid in
`stability_grid.py` and the 2026-12-21 analysis in
[docs/LAPAROSCOPIC_SIM.md](../../docs/LAPAROSCOPIC_SIM.md#reproducibility-check-2026-12-21)
are left as they were, and
[the section that follows it](../../docs/LAPAROSCOPIC_SIM.md#what-made-it-reproducible-2026-12-22)
records what fixed it.

## Vision experiments, not controllers

Two vision policies exist as measured experiments, not as shipped controllers:
a linear read-out of the rendered frames (`vision_baseline.py`, 1-3 of 16
closed-loop episodes) and a small convolutional encoder (`vision_cnn.py`, 0 to
11 of 16 depending on the training seed alone, with torch as an optional extra).
The state-only policy above is still the one that works: on these frames the
vision policy's outcome is dominated by initialization and by which
demonstrations it saw, not by how many. Numbers and interpretation are in
[docs/LAPAROSCOPIC_SIM.md](../../docs/LAPAROSCOPIC_SIM.md#vision-only-2026-12-22).

## What is real and what is simplified

Real physics: rigid-body dynamics and contact for the instrument, the block and
the work box; the RCM constraint through the inverse kinematics; the approach,
the transport path, the release and the final placement; joint limits and
motor force limits.

Simplified, and stated here rather than buried:

- **Grasping is a constraint.** When the jaws close with the block between
  them, a stiff fixed constraint is created and removed when they open.
  Contact-only grasping of a 10 g block was numerically marginal in Bullet:
  the block slipped out of a parallel-jaw pinch under lift, and clamping
  harder made it worse. Slip and deformation inside the jaws are therefore
  not simulated.
- **The block, not a ring.** The FLS peg-transfer drill uses rings. A round
  tube rolls out of a flat pinch, so the manipulated object is a block.
- **One instrument.** Real peg transfer uses two instruments and a handover.
  This is a single-arm task.
- **No vision.** The policy sees 11 numbers (tip pose, block and target
  positions relative to the tip, jaw state, held flag) plus its previous
  command. A camera-based policy is not part of this proof.
- **No tissue, no bleeding, no force feedback, no wrist.** None of the parts of
  surgery that make it hard.

## Why these choices

`docs/LAPAROSCOPIC_SIM.md` records the platform survey behind them: what AMBF,
SurRoL, LapGym and Surgical Gym each need, and why PyBullet on CPU is the
backend that actually ran here.

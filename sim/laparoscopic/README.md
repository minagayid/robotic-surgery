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

Re-measured 2026-12-21 on 20 fresh randomised episodes (seeds 600-619) that no
checkpoint was selected on. Full numbers land in `artifacts/train_report.json`.

| Policy | Success | Median steps | Mean placement error |
|---|---|---|---|
| Scripted expert | 20/20 | 178 | 2.08 mm |
| Learned, shipped weights `artifacts/policy_bc.npz` | 16/20 | 174 | 2.31 mm |
| Same weights, 0.5 mm observation noise | 14/20 | - | 2.34 mm |
| Same weights, 1.0 mm observation noise | 9/20 | - | 7.79 mm |

A retrained checkpoint, chosen on a validation block and scored once on held-out
episodes it never saw, reaches 15/20 (7.08 mm) and 32/40 (80 per cent, 6.78 mm)
when the block is widened. The grid and its selection rule
are in `stability_grid.py` and the table is in
[docs/LAPAROSCOPIC_SIM.md](../../docs/LAPAROSCOPIC_SIM.md#what-fixed-it-choose-on-validation-report-on-held-out).

**Read the learned row as a property of the shipped weights, not as a
reproducible training result.** The 17/20 published earlier was measured on the
same 20 episodes the checkpoint was selected on, and it cannot be regenerated:
re-running `train_bc.py` with its own defaults on a current machine reaches 8 of
20 on the fresh episodes and 9 of 20 on the selection ones, and 60 epochs, 48
demonstrations, a learning rate of 1e-3, noise-augmented training or an
observation filter each collapse the policy to 0-2 of 20. The full table and
the flags that reproduce every row are in
[docs/LAPAROSCOPIC_SIM.md](../../docs/LAPAROSCOPIC_SIM.md#reproducibility-check-2026-12-21).
To reproduce the numbers above, evaluate the committed weights:
`python3 evaluate.py --episodes 20 --seed0 600`.

The expert row is the stored run of 2026-12-16 and was not re-measured on
2026-12-21.

Control steps are 50 ms of simulated time, so a run is about nine seconds of
operating. The RCM error, the distance from the trocar to the shaft axis, stays
at about 1e-14 mm across every episode: the instrument never sweeps sideways
through the trocar point.

Videos: `artifacts/transfer_expert.mp4` and `artifacts/transfer_learned.mp4`.
Frame sheets: `artifacts/frames_expert.png`, `artifacts/frames_learned.png`.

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

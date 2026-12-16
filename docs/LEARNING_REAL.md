# Real training: what was measured

The learning half of this repository used to be mock-only: adapters that read no
files, a "pretrainer" that computed a statistic and never optimised, no
checkpoint, no metric, and a pipeline that scored 0.0 against its own 0.60 gate.
This document records what replaced it, what it actually scored, and where it
still fails.

Everything below was produced by `training/train_kaggle.py` running on a Kaggle
notebook with a Tesla T4, with the datasets mounted read-only under
`/kaggle/input` and no network access at runtime.

Notebook: https://www.kaggle.com/code/minagayid/robotic-surgery-real-training-v1
Run of record: version 9 (`v9-big-320px-6k-frames-60-epochs-balanced`),
1 h 35 m 38 s of one T4 including data loading.

## Corpus

| Dataset | Licence (as published on the dataset page) | Size on disk | Used for |
|---|---|---|---|
| CholecSeg8k (`newslab/cholecseg8k`) | CC BY-NC-SA 4.0 | 3.0 GB, 8,080 frames from 17 laparoscopic cholecystectomy videos, 13-class pixel masks | laparoscopic scene segmentation |
| Kvasir-Instrument (`debeshjha1/kvasirinstrument`) | data files (c) original authors | 206 MB, 590 GI-endoscopy frames with tool masks | instrument segmentation |
| Teeth segmentation on dental radiographs (`humansintheloop/...`) | CC0 1.0 | 5.3 GB, 598 panoramic radiographs, per-tooth polygons | dental tooth segmentation |

Both surgical sets are non-commercial or author-held. This is research use.

## Method

One architecture for all three tasks: a U-Net with 3x3 convolutions, nearest
neighbour upsampling, no normalisation layers, base width 16, 535,997 parameters.
That shape is deliberate - every layer is a convolution, a ReLU, a 2x2 max pool or
a nearest upsample, which is what makes the exported weights runnable in NumPy
without a framework.

Loss is cross-entropy with inverse-frequency class weights, normalised to mean 1
and capped at 20. Without that weighting the network collapses to "background
everywhere" and reports a flattering pixel accuracy while segmenting nothing; the
first run of this pipeline did exactly that and the class weights are the fix.

Splits are by video for CholecSeg8k (test videos 43 and 55, validation 37 and 52,
the other 13 train) and by image for the two single-source sets.

## Results

| Task | Test mIoU | Test pixel acc | Majority-class pixel acc | Class of interest |
|---|---|---|---|---|
| CholecSeg8k, 13 classes, 4,240 train frames at 320x320, 60 epochs | 0.2209 | 0.6215 | 0.8524 | L-hook IoU 0.322, gallbladder 0.221, grasper 0.203 |
| Kvasir-Instrument, 470 train frames, 12 epochs | 0.6833 | 0.9028 | 0.9079 | instrument IoU 0.473, Dice 0.642 |
| Dental teeth, 478 train images, 10 epochs | 0.6733 | 0.8625 | 0.8496 | teeth IoU 0.507, Dice 0.673 |

Read the baseline column carefully: on pixel accuracy the laparoscopic model is
far *worse* than predicting background everywhere (0.41 against 0.85), because it
insists on labelling structures. Its mIoU (0.16) is above the trivial predictor's
mIoU (about 0.07, since the trivial predictor scores zero on every non-background
class), which is the number that says it learned something. Neither number is
good.

CholecSeg8k per-class test IoU (classes present in the two held-out videos):
background 0.614, L-hook electrocautery 0.322, gallbladder 0.221, grasper 0.203,
fat 0.143, liver 0.103, abdominal wall 0.097, GI tract 0.065. Connective tissue,
blood, cystic duct, hepatic vein and liver ligament do not appear in the held-out
videos, so they have no test IoU at all.

Run-to-run variance is real: the smallest configuration scored 0.1608 in one run
and 0.1736 in another. Treat the numbers as good to about +/-0.01.

## Scaling the laparoscopic task

Three runs, same architecture, same video split, increasing data and resolution.

| Run | Configuration | Test mIoU | Test pixel acc | Baseline |
|---|---|---|---|---|
| v7 | 1,430 frames at 160x160, 12 epochs | 0.1608 | 0.4119 | 0.8519 |
| v8 | 3,250 frames at 160x160, 30 epochs | 0.1979 | 0.6228 | 0.8528 |
| v9 | 4,240 frames at 320x320, 60 epochs, class-balanced sampling | 0.2209 | 0.6215 | 0.8524 |

The two levers that mattered were resolution and sampling, not schedule length.
Between v8 and v9 the input went from 160 to 320 pixels and frames started being
drawn in proportion to how rare the structures in them are; GI tract went from
IoU 0.003 to 0.065 and gallbladder from 0.139 to 0.221, which is exactly what the
sampling change was for.

Cost: v7 was about 9 minutes of one T4, v9 was 1 hour 36 minutes. A larger run is
affordable on the free tier (30 GPU-hours a week) but each step is roughly linear
in cost, and nothing here suggests the next 10x would return another +12%.

## Offline path

The trained model is exported as per-tensor int8 weights (720,215 bytes of JSON,
36 tensors, per-tensor scales 0.0044-0.0186, SHA-256
`6505d517cc7a268fd73c41650fe0bda238b0da45eb74dfa88c39651d536e8991`) and run
through a NumPy reimplementation of the same network inside the training run.

Measured parity on four held-out frames: 95.0%, 95.2%, 95.9%, 95.1% of pixels get
the identical class from the torch model and from the int8 NumPy path - mean
95.32%. The residual is int8 quantisation, not a logic difference.

The first attempt at this comparison crashed, and the crash is worth recording:
PyTorch stores convolution weights as (out, in, kh, kw) while the NumPy forward
pass wants (kh, kw, in, out). With the wrong layout the arrays broadcast silently
and the model returns nonsense. The local self-test missed it because it generated
its own weights in the NumPy layout; the shipped code now transposes explicitly
and the run compares against real predictions.

## Reinforcement learning

A planar two-link arm, joint limits +/-2.6 rad, action = joint delta clipped to
+/-0.15 rad, 60-step horizon, random reachable target, reward = minus end-effector
distance with a +1 bonus inside 0.08. PPO, 300 iterations, 8 environments, 128
steps per iteration, 200 evaluation episodes.

| Policy | Success rate | Mean return | Mean final distance |
|---|---|---|---|
| PPO (300 iters) | 3.5% | -79.1 | 1.273 |
| Random actions, resampled every step | 2.0% | -123.7 | 1.962 |

The learned policy cuts the final distance to the target by 35% against random
and earns a clearly better return, so it is learning to move toward the target.
It reaches it in 3.5% of episodes against 2.0% for random - better, but with 200
episodes that difference is not statistically meaningful. This is a kinematic reaching toy: no tissue, no force, no contact
model, no clinical endpoint. It is not evidence of surgical capability and should
not be described as such.

## Plain language

- **Laparoscopic video.** It can mark where the large structures and the
  instruments are in a still frame from an operation like the ones it was trained
  on, at roughly a fifth of the overlap a surgeon's eye would need. It cannot be
  trusted on a different operation, a different surgeon's video, or any patient.
- **Endoscopy tool tracking.** It outlines the tool correctly about two times in
  three. Good enough to show where the tool is on a screen; not good enough to let
  a robot decide where to move.
- **Dental X-rays.** It outlines teeth in a panoramic X-ray at about two-thirds
  overlap with the human annotation. A working demo of the dental track; not
  usable for implant planning.
- **Reinforcement learning.** In simulation the arm moves toward a target clearly
  better than random and reaches it in about one episode in thirty. Nothing here
  transfers to a real instrument.

## What is out of reach

- **Veterinary.** No labelled public veterinary surgical corpus of usable size
  exists. What is public is single-case video with no annotations. Training on it
  would be unsupervised and could not be scored, so it is a stated gap rather than
  a filled row.
- **Robot kinematics.** JIGSAWS is the only public set with real da Vinci
  kinematics, and it requires an academic-use declaration signed by the researcher.
  It is not in this corpus.
- **Any claim of clinical use.** None of these models has been externally
  validated, none runs in a control loop, and the repository's safety layer is
  independent of them by design.

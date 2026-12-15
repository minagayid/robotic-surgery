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
Run of record: version 7 (`v7-numpy-weight-layout-fixed-honest-rl-baseline`),
522 s wall clock including data loading.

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
| CholecSeg8k, 13 classes, 1,430 train frames, 12 epochs | 0.1608 | 0.4119 | 0.8519 | grasper IoU 0.219, L-hook IoU 0.230 |
| Kvasir-Instrument, 470 train frames, 12 epochs | 0.6995 | 0.9132 | 0.9079 | instrument IoU 0.494, Dice 0.661 |
| Dental teeth, 478 train images, 10 epochs | 0.6378 | 0.8370 | 0.8496 | teeth IoU 0.466, Dice 0.635 |

Read the baseline column carefully: on pixel accuracy the laparoscopic model is
far *worse* than predicting background everywhere (0.41 against 0.85), because it
insists on labelling structures. Its mIoU (0.16) is above the trivial predictor's
mIoU (about 0.07, since the trivial predictor scores zero on every non-background
class), which is the number that says it learned something. Neither number is
good.

CholecSeg8k per-class test IoU (classes present in the two held-out videos):
background 0.385, abdominal wall 0.061, liver 0.114, GI tract 0.048, fat 0.099,
grasper 0.219, L-hook electrocautery 0.230, gallbladder 0.131. Connective tissue,
blood, cystic duct, hepatic vein and liver ligament do not appear in the held-out
videos, so they have no test IoU at all.

Run-to-run variance is real: an earlier run of the same configuration scored
mIoU 0.1736 on the same split. Treat the laparoscopic number as ~0.16-0.17, not a
precise figure.

## Offline path

The trained model is exported as per-tensor int8 weights (720,217 bytes of JSON,
36 tensors, per-tensor scales 0.0028-0.0091, SHA-256
`d790660e3a0712b895e2e7cf1c5bd6259519ef20fc11abd0f43f13cf68d3a95b`) and run
through a NumPy reimplementation of the same network inside the training run.

Measured parity on four held-out frames: 96.0%, 95.9%, 96.0%, 96.8% of pixels get
the identical class from the torch model and from the int8 NumPy path - mean
96.19%. The residual is int8 quantisation, not a logic difference.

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
| PPO (300 iters) | 1.0% | -87.8 | 1.336 |
| Random actions, resampled every step | 2.0% | -123.7 | 1.962 |

The learned policy halves the final distance compared with random and earns a
better return, so it is learning to move toward the target. It almost never
actually reaches it, and its success rate is not distinguishable from random at
200 episodes. This is a kinematic reaching toy: no tissue, no force, no contact
model, no clinical endpoint. It is not evidence of surgical capability and should
not be described as such.

## Plain language

- **Laparoscopic video.** It can mark roughly where the large structures and the
  instruments are in a still frame from an operation like the ones it was trained
  on. It is not accurate enough for a surgeon to rely on, and it has never seen an
  operation outside those 17 videos.
- **Endoscopy tool tracking.** It outlines the tool correctly about two times in
  three. Good enough to show where the tool is on a screen; not good enough to let
  a robot decide where to move.
- **Dental X-rays.** It outlines teeth in a panoramic X-ray at about 64% overlap
  with the human annotation. A working demo of the dental track; not usable for
  implant planning.
- **Reinforcement learning.** In simulation the arm moves toward a target better
  than random but rarely reaches it. Nothing here transfers to a real instrument.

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

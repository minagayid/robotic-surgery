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

The weights are published in a private Hugging Face repository,
`minagayid/robotic-surgery-cholec-unet-int8`, with the licence and attribution in
the model card. Private because the training data is CC BY-NC-SA 4.0 and nothing
about publication has been decided:

```bash
hf download minagayid/robotic-surgery-cholec-unet-int8 cholec_int8.json --local-dir offline/weights
```

`offline/verify.py` checks the hash before use. That check has been run against
the published weights in a clean Kaggle container: 720,215 bytes, SHA-256
matching, 36 tensors, forward pass on a synthetic frame producing a class map,
exit code 0, with every socket disabled. So the code and the artefact that ship
together have been exercised together, not only the copy inside the training run. The first attempt at this
comparison crashed, and the crash is worth recording:
PyTorch stores convolution weights as (out, in, kh, kw) while the NumPy forward
pass wants (kh, kw, in, out). With the wrong layout the arrays broadcast silently
and the model returns nonsense. The local self-test missed it because it generated
its own weights in the NumPy layout; the shipped code now transposes explicitly
and the run compares against real predictions.

## Surgical workflow: recognising which step an operation is in

Everything above answers "what is where in this frame". It does not answer "what
is the surgeon doing now", and a system that only segments tissue cannot tell a
suture from a dissection. This section is the first measured attempt at the second
question.

### Corpus

Cholec80, 80 laparoscopic cholecystectomy operations, 13 surgeons, 51.25 hours,
4,612,532 frames labelled at 25 fps, CC BY-NC-SA 4.0, downloaded from the CAMMA
project's own storage. See `docs/SURGICAL_VIDEO_CORPUS.md` for why this is the
only phase-labelled corpus in the corpus today and what the others would cost.

The seven phases and their share of the corpus: Calot triangle dissection 40.6%,
gallbladder dissection 31.7%, cleaning and coagulation 7.8%, clipping and cutting
7.6%, preparation 4.6%, gallbladder packaging 4.1%, gallbladder retraction 3.6%.

Split follows the corpus owner's own README: videos 1-32 train, 33-40 for
validation, 41-80 for test. No frame of a test video informs training or model
selection.

### Method

Frames are extracted at video keyframes, roughly one every six seconds, giving
28,797 frames. Each frame goes through a small CNN (four double-conv blocks,
32/64/128/256 channels, global average pool, 1,668,583 parameters in total) and the
resulting 192-dimensional vector feeds a two-layer causal GRU over a 16-frame
window, so the model sees the recent history of the operation and not only the
current frame. Loss is class-weighted cross-entropy, normalised to mean 1 and
capped at 20, because clipping and cutting is 7.6% of the data and an unweighted
model simply never predicts it. Training used mixed precision, batch capped at 128
frames per forward pass, 25 epochs, 29 minutes on one T4.

### Results

All numbers on the 40 held-out test operations, 15,686 frames.

| Model | Frame accuracy | Macro F1 | Segmental F1 @10/25/50 | Edit distance |
|---|---|---|---|---|
| Majority phase | 0.3519 | 0.0744 | 0.2545 / 0.2545 / 0.2545 | 0.1458 |
| CNN, no temporal model | 0.5277 | 0.4535 | 0.0960 / 0.0960 / 0.0964 | 0.0516 |
| CNN + causal GRU | 0.6210 | 0.5548 | 0.3412 / 0.3466 / 0.3503 | 0.2272 |

Per-phase F1 for the workflow model: Calot triangle dissection 0.695, gallbladder
dissection 0.683, gallbladder retraction 0.635, preparation 0.626, cleaning and
coagulation 0.548, gallbladder packaging 0.407, clipping and cutting 0.290.

### What these numbers actually say

The comparison that matters is rows two and three, because they share an encoder
and differ only in whether the model has memory. Memory is worth 9.3 points of
frame accuracy and 10.1 points of macro F1. The stronger evidence is edit
distance, which scores the predicted sequence of steps against the real order:
0.0516 without memory against 0.2272 with it. Without memory the model labels
individual frames plausibly but jumps between phases, so its step sequence is
almost worthless; the segmental F1 collapse from 0.35 to 0.096 says the same thing
from a different angle. With memory it recovers about a fifth of the correct
order. That is the first evidence in this repository that anything learns the
order of a procedure rather than the appearance of a frame.

It is also weak. Read the caveats as part of the result:

- The best validation score landed on the last of 25 epochs, so the model was
  still improving. This is undertrained, not converged.
- Clipping and cutting, the precise step, is the weakest class at F1 0.290. It is
  7.6% of the corpus. Class weighting stops the model ignoring it; it cannot
  invent more of it.
- Segmental F1 of 0.35 means roughly a third of predicted step segments line up
  with a real one.
- Keyframe sampling is about one frame every six seconds. Denser sampling is the
  obvious next lever and is being measured separately.

### What this is not

This is workflow awareness. It tells a system which step of a cholecystectomy is
in progress. It is not a control signal and it is not a step toward driving an
instrument by itself: it carries no joint state, no force, no tissue response, no
uncertainty calibration and no closed-loop safety layer, and it has never been
evaluated against a clinical endpoint. Nothing here changes the distance described
below.

### The two hard phases, and every attempt to separate them

Calot triangle dissection and gallbladder dissection are 72 per cent of the
corpus and most of the model's error. `docs/PHASE_SEPARATION.md` records the five
levers tested against that pair, the number each produced, the confusion
structure behind them, and the reason 0.62 plus or minus 0.04 remains the only
figure quoted.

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

## What would have to be true for this to be usable in an operating theatre

Written plainly, because the distance is the honest part of the story.

**Perception accuracy.** A segmentation model used to inform a surgeon needs to be
right in the high nineties, not a fifth of the way there. Reaching that needs
annotated frames in the tens of thousands per procedure, from several hospitals,
several surgeons and different camera and light setups, with inter-annotator
agreement measured so the ceiling is known. It needs temporal consistency across
frames rather than independent per-frame guesses, and calibrated uncertainty so
the model can say "I do not know" instead of inventing a boundary.

**Data this repository does not have.** Seventeen videos of one operation from one
training corpus is a demo corpus. Theatre use needs multi-site, multi-device,
multi-population video under proper consent and ethics approval, plus the
procedure-specific data the program actually intends to support. It also needs
the modalities that are missing here entirely: robot joint state, instrument
kinematics, force and torque, and tissue response. JIGSAWS is the only public set
with real da Vinci kinematics and it is behind an academic-use declaration, which
is why the RL half currently trains on a planar toy arm instead.

**A robot.** Nothing in this repository drives hardware. Between this model and an
instrument there has to be a deterministic motion layer with hard limits, an
independent safety controller that can stop the arm without asking the learned
component, verified calibration, instrument identity and life-cycle checks, and a
takeover path a human can use in under a second. The learned model must sit
outside the servo loop: it may propose, it may not command.

**Evidence.** Bench and phantom work with a pre-registered protocol, then
cadaver/ex-vivo, then human factors, then an ethics- and regulator-approved
clinical investigation. Every one of those stages produces evidence that this
model would fail today, because it has never been evaluated against a clinical
endpoint, only against pixel overlap on held-out videos.

**Regulatory and quality.** A quality management system, design controls, software
life-cycle processes, a device-specific risk file, and clinical evaluation under
the applicable medical device rules. None of that exists here and none of it is a
documentation exercise: it changes how the software is built.

**Rough scale.** A research program credible enough to reach a first-in-human
study is a multi-year effort with a clinical partner, a safety engineering team
and a data pipeline that runs continuously; a marketed device is a further step
beyond that. These are planning estimates, not legal advice, and they are the
reason this document calls the current state a measured baseline rather than a
prototype.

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

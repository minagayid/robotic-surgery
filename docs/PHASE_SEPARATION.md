# Calot triangle dissection against gallbladder dissection

Updated 2026-12-21. This page records every measured attempt to separate the two
most abundant phases of a cholecystectomy, the number each attempt produced, and
the reason the repository still quotes 0.62 plus or minus 0.04 rather than a
better figure. Failed attempts are listed with their numbers instead of dropped,
so a reader can see both what the workflow model does and what it cannot do, and
can check the claim that nothing better is being withheld.

Related pages: `docs/LEARNING_REAL.md` for the full training record,
`docs/SURGICAL_VIDEO_CORPUS.md` for the corpus and its licences.

## The number that stands

The model is a small CNN encoder feeding a causal GRU, and it is asked to assign
each frame of a laparoscopic cholecystectomy video one of the seven surgical
phases. The figure below is its frame-level accuracy on 15,686 held-out frames
from 40 operations it never saw. It is a phase classification result and not a
clinical claim: it says nothing about patient outcome, and it is not a control
signal.

Test operations, videos 41-80, never seen in training or model selection:

| Measure | Value |
|---|---|
| Frame accuracy, pooled over 15,686 test frames | 0.6210 |
| Per-operation mean, 40 operations | 0.6298, SD 0.1422, 95 per cent interval plus or minus 0.0441 |
| Worst operation / best operation | 0.3368 / 0.8825 |
| Majority-phase baseline | 0.3519 pooled, 0.3419 per operation |
| Macro F1 | 0.5548 |
| Segmental F1 at 10/25/50 | 0.3412 / 0.3466 / 0.3503 |
| Edit distance | 0.2272 |

It is quoted as 0.62 plus or minus 0.04, not as 0.6210, because the spread across
operations is the fact that constrains every claim on this page. The model works
on some operations and fails outright on others, and a mean alone does not
describe what it will do on a given operation.

Split follows the corpus owner's own README: videos 1-32 train, 33-40 validation,
41-80 test. No frame of a test video informs training or model selection.

## What it gets wrong

From the failure analysis of 5,945 test errors, 2026-12-17:

- The top four confusion pairs cover 4,562 errors, 77 per cent of the error mass.
- 46.4 per cent of errors are between phases one step apart in the procedure
  order, 39.6 per cent two steps apart, 14.0 per cent three or more. So 86 per
  cent of all errors sit within two steps.
- The single largest pair is Calot triangle dissection predicted as gallbladder
  dissection, 1,172 frames. Next is gallbladder dissection predicted as
  gallbladder packaging, 727 frames.
- 77.5 per cent of all errors sit inside one block of four phases: Calot triangle
  dissection, clipping and cutting, gallbladder dissection, gallbladder packaging.
- The 13 operations scoring below 0.55 are 71.7 per cent the two dissection
  phases. The 13 above 0.70 are 64.9 per cent those two and carry more of the
  visually distinct phases, cleaning and coagulation 11.3 against 6.6 per cent,
  gallbladder retraction 7.5 against 5.4.

Rank correlations against per-operation accuracy are all indistinguishable from
zero: operation length +0.051, frames sampled +0.015, clipping and cutting share
+0.034, distinct phases present +0.088. The failure is not corpus thinness,
operation length or sampling rate. It is that the two most abundant phases,
1,870,651 and 1,460,825 frames of the corpus, 40.6 and 31.7 per cent, look the
same to this model.

## The five levers

Each row names what was changed, what the held-out test set said, and the verdict.
The first four were run before 2026-12-21; the fifth is the probe of that date.

### 1. Temporal context: window 16 to 64

Budget held equal at roughly one million frame-passes, 956,928 against the
baseline's 1,008,000. Seven epochs, batch 2, gradient accumulation 16.

| Measure | Window 16 (baseline) | Window 64 |
|---|---|---|
| Frame accuracy | 0.6210 | 0.5531 |
| Macro F1 | 0.5548 | 0.4942 |
| Per-operation mean | 0.6298 | 0.5729 |
| Segmental F1@50 | 0.3503 | 0.4124 |
| Edit distance | 0.2272 | 0.2846 |
| Calot predicted as gallbladder, frames | 1,172 | 1,561 |
| Errors within two steps | 86.0% | 88.4% |

Verdict: failed, and it fails on its own mechanism check rather than only on the
headline. Segmental F1 and edit distance improved while frame accuracy fell and
the target confusion grew by a third: the model learned to be smoother, which
flatters segment-level metrics without resolving which phase is which.

Confound kept in the record: matching total frame-passes gives the long window
fewer independent samples and fewer gradient updates for the same compute, and
its loss was still falling steeply at the last epoch, 1.55 to 0.76 across seven
epochs against 1.59 to 0.56 across 25 in the baseline. Part of the frame-accuracy
loss is plausibly under-convergence. That does not rescue the mechanism check,
but it means this run does not cleanly isolate context.

### 2. Resolution: 160 to 224 pixels

Per-operation mean 0.5504 against the baseline's 0.6298.

Verdict: unmeasured rather than refuted. The run held optimiser steps fixed while
halving frames per step, so it saw 524,000 frame-passes against the baseline's
1,008,000, and its loss was still falling at the last epoch. It lost, but it lost
under a handicap that the next run would have to remove before the result means
anything about resolution.

### 3. Position: a 4x4 spatial grid instead of global average pooling

The hypothesis: after four pooling blocks the encoder averages the whole feature
map into one 192-number vector, so every arrangement of instruments and anatomy
collapses before the GRU sees it. Calot and gallbladder dissection use the same
two instruments in the same field of view on the same organ, so what differs is
where the tip is working, which is a relational fact about layout, and global
average pooling deletes exactly that. The change kept a 4x4 grid, sixteen cells
into the same 192-dimensional embedding, with the same encoder, GRU and head, 160
pixels, window 16, 25 epochs, 7,875 steps, 1,730 seconds.

| Measure | Baseline | 4x4 grid |
|---|---|---|
| Per-operation mean | 0.6298, SD 0.1422 | 0.5824, SD 0.1188, interval plus or minus 0.0368 |
| Frame accuracy, pooled | 0.6210 | 0.5603 |
| Calot predicted as gallbladder, frames | 1,194 | 1,250 |
| Gallbladder predicted as packaging, frames | 772 | 445 |

Verdict: failed. 4.7 points worse on the per-operation mean and outside its
interval. The specific confusion the experiment existed to reduce got slightly
worse while overall accuracy fell.

A number was refused here and the refusal is part of the result: the final epoch
scored 0.6410 on test, above the baseline, but taking it means choosing the epoch
after seeing the test score. The validation set is eight operations with an
interval of about plus or minus 0.10 and it picked epoch 11 at 0.6231. The
validation-selected row is the one reported.

### 4. Instrument presence

Not a run, and labelled as reasoning rather than measurement. Both dissection
phases use the same two instruments, a grasper and the L-hook electrocautery, in
the same field of view on the same organ. The segmentation model that would
supply presence scores mIoU 0.2209, with L-hook IoU 0.322, gallbladder 0.221 and
grasper 0.203, so presence is both shared between the phases and poorly measured
at the pixel level. A feature that takes the same value in both classes cannot
separate them, so no accuracy run was spent on it.

### 5. Instrument localisation: where the tip is, relative to the anatomy

This is the lever the previous four failures pointed at, so it was measured
directly. The pipeline:

- Class names were read from the CholecSeg8k mask files by rendering them over
  frames, not from the paper's figure or from any published colour table. The
  paper's class ids do not match the mask ids, and the one public RGB table is
  wrong. Confirmed by rendering: id 31 is the instrument, 21 liver, 50 outside the
  scope circle, 255 the frame border ring, and 12 fat, which also matches the
  dataset's own Table I as this repository's training script encodes it
  (`training/train_kaggle.py`, `WATERSHED_TO_CLASS`). One disagreement is recorded
  rather than resolved: rendering suggests 23 is the gallbladder and Table I says
  22 is the gallbladder and 23 is connective tissue. The probe below used id 23 as
  the gallbladder, so read its "gallbladder" feature as "the large pale organ
  region at the operative site", which is what the feature measured. The direction
  of the result does not depend on which of the two ids it is, because both are
  anatomy and neither is the instrument.
- A pixel classifier was trained on 240 CholecSeg8k frames with instrument as id
  31, then applied to five Cholec80 videos (01, 12, 13, 20, 29) re-extracted at a
  true one frame per second, 7,603 frames, phase labels from the corpus owner's
  own timestamp files.
- Per frame the features were the tip position, the tip's distance to the
  gallbladder and to the liver, the nearest gallbladder pixel, and the areas of
  instrument, gallbladder and liver.
- Test: leave-one-video-out over the five videos, phase pairs Calot dissection
  against gallbladder dissection, 2,403 and 2,627 frames.
- Null: phase labels permuted within each video, 100 draws.

| Feature set | Pooled AUC |
|---|---|
| All features | 0.690 |
| Anatomy area alone (gallbladder, liver) | 0.644 |
| Tip-to-anatomy distances alone | 0.561 |
| Tip position alone | 0.366 |
| Instrument size alone | 0.397 |
| Null, label permutation | 0.486, SD 0.021, 95th percentile 0.520 |

The 0.690 sits above the null, so something in the feature set does separate the
phases across unseen videos. The breakdown says what: anatomy appearance carries
it, 0.644 of the 0.690, and the tip adds about 0.05. Tip position on its own is
worse than chance.

Then the detector check, which is what the number is worth: on four unseen
CholecSeg8k videos (43, 48, 52, 55) the pixel classifier scores mean IoU 0.045,
median 0.029, recall 0.31, precision 0.05. It finds instrument-like pixels but
floods them with false positives, so the tip is not reliably located. The 0.690
is therefore a measurement of the detector as much as of the hypothesis. A weak
detector cannot prove that a good one would fail, and this page does not claim
it does.

One number was refused here too. Inside a single video the tip geometry reached
AUC 0.819 against 0.776 for position alone, but the two phases are consecutive in
time in that video, so time alone separates them and the figure is a leak rather
than a result.

## The one change that did raise accuracy, and what it left alone

A transition prior with Viterbi decoding, fitted on training videos only, weight
chosen on validation, test untouched:

| Measure | Argmax | With strict prior |
|---|---|---|
| Frame accuracy | 0.6300 | 0.6878 |
| Macro F1 | 0.5089 | 0.4851 |
| Segmental F1@50 | 0.1787 | 0.4690 |
| Edit distance | 0.7713 | 0.2412 |
| Per-operation mean | 0.6300 | 0.6878, interval plus or minus 0.1545 |

The argmax column is the same model in both variants, so its macro F1, segmental
F1 and edit distance are taken from the 2026-12-17 decoder run rather than
recomputed by the strict one.

Read the baseline carefully: 0.6300 is the per-video mean over 18,286 frames
across videos 33-80, and it agrees with the baseline's per-operation mean of
0.6298 to 0.0002. The 0.6210 elsewhere on this page is the pooled frame figure
over 15,686 frames. The rows compare like with like; the two baselines are not
interchangeable across pages.

The confusion the project exists to fix did not move. Calot predicted as
gallbladder was 1,194 frames before the strict prior and 1,194 after it. The gain
is in where the boundaries fall, not in telling the two dissection phases apart,
which is why 0.6878 is not the headline. Quoting it as the model's accuracy would
hide the one thing the project is about.

## Why a better number is not being claimed

- The ceiling is phase discriminability at this feature level. Corpus size,
  operation length and sampling rate are ruled out by rank correlations under
  0.09, and the two phases are 72 per cent of the corpus, so more of the same
  video cannot help.
- Four of the five levers moved nothing, moved the wrong thing, or were not
  cleanly measured. The fifth, localisation, showed a signal that the feature
  breakdown attributes to anatomy appearance rather than the tip, with a detector
  at held-out IoU 0.045.
- The one lever that raised accuracy, decoding, is a gain on boundaries that left
  the target confusion at exactly the same frame count.
- The spread across operations, plus or minus 0.0441 with a worst operation at
  0.3368, means an improved mean would still not describe behaviour on a given
  operation.
- A better instrument detector might make the tip worth measuring. That is a
  different cost, a GPU day and a real segmentation model, and it was not spent.
  Nothing on this page says it would fail. It says this attempt does not
  establish it either way.

## What would change the answer

Not started, listed so the next attempt starts from the evidence rather than from
optimism:

1. A detector with held-out IoU above roughly 0.5 on unseen videos, then the same
   video-grouped probe with its null. The current 0.045 is the blocker.
2. A model that uses the anatomy boundary explicitly rather than pooled
   appearance, since anatomy appearance is where the only cross-video signal was
   found.
3. Labels at a finer step level than the seven phases, so that the boundary
   between dissection of the Calot triangle and dissection of the gallbladder is
   defined by the step rather than by elapsed time.

## How to check this page

- Failure analysis and per-operation records: `opstats_test40.json` and the
  analysis script in the phase artifacts archived with the project.
- The five levers, with run logs: the Kaggle kernels `cholec80-phase-keyframe`,
  `cholec80-phase-spatial-grid-encoder`, `surgical-posteriors-and-prior-decoder-cpu`.
- The localisation probe: per-frame feature tables, the grouped test and null, and
  the detector IoU check were produced on 2026-12-21 from the public Cholec80 and
  CholecSeg8k downloads described in `docs/SURGICAL_VIDEO_CORPUS.md`. The probe is
  reproducible from those two public corpora alone, with no credential and no paid
  compute.
- Handoff and earlier reasoning: `docs/handoff-2026-12-17.md` in
  `minagayid/atlas-train`.

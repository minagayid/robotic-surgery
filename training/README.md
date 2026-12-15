# Real training on public surgical and dental data

This directory holds the first real training run for the learning half of the
project. The previous pipeline was mock-only: adapters that read no files, a
"pretrainer" that measured a statistic and never optimised, no checkpoint and no
metric. This one reads real annotated frames from public datasets, trains on a
GPU, evaluates on held-out data against explicit baselines, and exports a
quantised model that runs offline with NumPy alone.

`train_kaggle.py` is the exact script that ran. It is written to run inside a
Kaggle notebook with the datasets attached read-only under `/kaggle/input` and
with no network access at runtime.

## Datasets

Attach these Kaggle datasets to the notebook. Nothing is downloaded at runtime.

| Dataset | Kaggle path | Size | Licence (as published on the dataset page) | What it is |
|---|---|---|---|---|
| CholecSeg8k | `newslab/cholecseg8k` | 3.0 GB | CC BY-NC-SA 4.0 | 8,080 laparoscopic cholecystectomy frames from 17 Cholec80 videos, pixel-level masks over 13 classes |
| Kvasir-Instrument | `debeshjha1/kvasirinstrument` | 206 MB | data files (c) original authors | 590 annotated GI-endoscopy frames with tool segmentation masks and bounding boxes |
| Teeth segmentation on dental radiographs | `humansintheloop/teeth-segmentation-on-dental-x-ray-images` | 5.3 GB | CC0 1.0 | 598 panoramic dental radiographs with per-tooth polygon masks |

CholecSeg8k and Kvasir-Instrument are non-commercial or author-held: this work is
research use. CholecSeg8k's share-alike term travels with any derived model or
publication that redistributes the data itself; check the licence before any
commercial use.

## What it trains

1. **Laparoscopic scene segmentation** — 13 classes (background, abdominal wall,
   liver, GI tract, fat, connective tissue, blood, loose areolar tissue,
   gallbladder, instrument, cystic duct, cystic artery, clip).
   Split by video, never by frame: test videos 43 and 55, validation 37 and 52,
   everything else trains. Frames are sampled evenly per video, so no video
   dominates.
2. **Instrument segmentation in GI endoscopy** — binary tool/background on
   Kvasir-Instrument, split 470/60/60 train/val/test.
3. **Teeth segmentation** — binary tooth/background on panoramic radiographs,
   split 80/10/10.
4. **Reinforcement learning** — PPO on a planar two-link reaching task with joint
   limits and a 60-step horizon, scored against a random policy. This is a
   kinematic control task, not a surgical task: there is no tissue, no force, no
   contact model and no clinical endpoint. It exists because a scored environment
   is the only honest place to put reinforcement learning here.

All three segmentation models use the same small U-Net (~0.5M parameters, no
normalisation layers, nearest-neighbour upsampling). That architecture is chosen
so the exported int8 weights can be reimplemented in NumPy without a framework.

## Baselines

Every segmentation result is reported next to a majority-class baseline computed
on the same held-out data, plus a uniform (1/K) pixel-accuracy reference. A model
that cannot beat "predict the most common class everywhere" has learned nothing
worth reporting.

## Running it

```bash
# in a Kaggle notebook with the three datasets attached and a GPU T4 accelerator
python training/train_kaggle.py
```

The script prints a JSON summary between `SUMMARY_JSON_BEGIN` / `SUMMARY_JSON_END`,
the quantised weights between `INT8_JSON_BEGIN` / `INT8_JSON_END`, and two held-out
frames with the model's predictions between `SAMPLE_JSON_BEGIN` / `SAMPLE_JSON_END`.
Those three blocks are what the offline package is built from.

## What this is not

A model trained on a few thousand frames for a few minutes on a free GPU is a
working reference and a measured baseline. It is not a clinical model, it has not
been externally validated, and it does not drive anything. The safety half of the
repository (deterministic gates, spatial evidence, hash-chained journal) is
separate and unaffected by these results.

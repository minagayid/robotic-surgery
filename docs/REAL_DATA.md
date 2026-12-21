# What runs on real, openly licensed data, and what does not

Updated 2026-12-21. Every number on this page came from reading real data through the real
adapter, with the licence of that data printed at the end of the run. Nothing here is a fixture.

## The data

| Corpus | Licence | Where it came from | Used for |
|---|---|---|---|
| CholecSeg8k | CC BY-NC-SA 4.0 | `kaggle.com/datasets/newslab/cholecseg8k` | segmentation training and evaluation |
| Cholec80 | CC BY-NC-SA 4.0 | CAMMA's own storage, `s3.unistra.fr/camma_public/datasets/cholec80` | phase recognition training and evaluation |

Both were obtained from their publishers. No other dataset is used, and nothing was fetched from a
mirror that could not be checked against the publisher.

## The published artefact

The published model is the **int8 segmentation model**, not the phase classifier:

- `huggingface.co/minagayid/robotic-surgery-cholec-unet-int8`, `cholec_int8.json`, 720,215 bytes,
  downloads anonymously;
- `offline/verify.py` reports sha256 `6505d517...`, 36 tensors, matching the training run;
- the forward pass is plain NumPy, so it runs with no torch, no GPU and no network at inference.

The phase classifier is a different artefact. It lives as the output of a Kaggle kernel
(`cholec80-phase-keyframe`), it is not republished as a downloadable checkpoint, and **it was not
re-run for this page**. The phase numbers on `docs/PHASE_SEPARATION.md` come from the training run
that produced them, and that page says so.

## Segmentation on real held-out frames

Read directly from the CholecSeg8k archive, held-out videos 43, 52 and 55, 118 frames, the int8
NumPy forward pass at 320 px:

| Class | IoU |
|---|---|
| background | 0.6185 |
| gallbladder | 0.2748 |
| fat | 0.2280 |
| liver | 0.2078 |
| grasper | 0.1842 |
| abdominal wall | 0.1704 |
| l-hook electrocautery | 0.1373 |
| gi tract | 0.0595 |
| connective tissue, blood, cystic duct, hepatic vein, liver ligament | absent from these frames |

Two conventions, both stated because the difference between them is larger than the difference
between runs:

- mIoU over all 13 classes, absent ones counted as zero: **0.1447**;
- mIoU over the 8 classes actually present: **0.2351**.

The published figure from the training run is 0.2209. Over the present classes the offline int8
path at 320 px lands at 0.2351, in the same range. **A reader comparing any two of these numbers
must know whether absent classes are in the denominator**, or the comparison is meaningless.

The same run at 160 px, the resolution the offline path defaults to, over 48 frames: 0.1423 over 13
classes. Resolution and sample both move the number, which is why the protocol travels with it.

## The reproducibility gap, stated on its own line

**A figure that only the run which produced it can reproduce is not a result anyone else can use.**
The segmentation mIoU of 0.2209 and the phase accuracy of 0.6210 are both in that position today:
the float weights behind them were never published, so the figures are recorded training output and
not reproducible results. Publishing a float checkpoint beside the int8 one closes the gap for the
segmentation model, and the same has to happen for the phase classifier before its number can be
called reproducible.

## What was not done here

- **The float model cannot be re-run, because its weights were never published.** The only
  artefact is `cholec_int8.json`; the Hugging Face repository holds that file and nothing else, and
  the repository carries no `.pt`, `.pth`, `.ckpt` or `.safetensors` checkpoint. So 0.2209 is a
  recorded training figure that nobody outside that run can reproduce, and the honest status of the
  float comparison is "not available", not "not attempted".
- Torch is not installed in the environment that produced these numbers and the box has about
  660 MB of free memory, which is not enough for a CPU torch import alongside the rest of the work.
  Even with torch, dequantising the int8 weights into a float model would measure quantisation loss,
  not reproduce the training model, and it should not be reported as the float number.
- The phase classifier was not re-run at all, for the same reason plus the checkpoint being a
  kernel output rather than a downloadable file.
- One disagreement in the CholecSeg8k palette is recorded rather than resolved in
  `docs/PHASE_SEPARATION.md`: the dataset's download ships no class list, so the ids are read from
  the dataset's published table as this repository encodes it, and rendering disagrees with it on
  one id.

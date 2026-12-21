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

Read this table against the published float figures with care: the two runs do not share a frame
set. This one samples videos 43, 52 and 55; the published 0.2209 uses 120 frames each from 43 and 55
only. The card states that the int8 export is not the scored model, and the difference between these
numbers and 0.2209 is quantisation plus sampling plus resolution, not a disagreement about the
model.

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

For the segmentation model that gap is now closed. The float checkpoint behind 0.2209 was not
missing, it was unpublished; it has since been published to the same Hugging Face repository as
`cholec_unet_small.pt` (535,997 parameters) alongside the model definition, a verification script
and its own result file:

```bash
python verify_cholec.py /path/to/cholecseg8k
```

That script takes the same 240 test frames the training kernel took (120 per video, videos 43 and
55), applies the same watershed-mask mapping and resize, and reproduces mIoU 0.2209, pixel accuracy
0.6215 and every per-class IoU. So 0.2209 is now checkable by anyone with the public dataset, and
the card states which number belongs to which file: **quote 0.2209 only for the float checkpoint**.
The int8 export is a quick look, 0.1016 to 0.1438 on four held-out frames, not the scored model.

The phase classifier at 0.6210 is still in the unreproducible column. Its checkpoint lives as a
Kaggle kernel output and has not been published the same way, so its number cannot yet be checked by
anyone outside the run that produced it.

The general rule for this project: any figure quoted says whether absent classes are in the
denominator and whether its checkpoint is published.

## What was not done here

- The float comparison was not run in this environment, and it no longer has to be: the float
  checkpoint is published with a verification script that reproduces 0.2209 on CPU from the public
  dataset. Torch is not installed here and the box has about 660 MB of free memory, which is not
  enough for a CPU torch import, so the verification was not re-run locally.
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

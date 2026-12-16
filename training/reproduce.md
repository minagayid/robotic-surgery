# Reproducing the run

## On Kaggle (what actually produced the numbers)

1. Create a notebook and attach these three datasets as inputs:
   `newslab/cholecseg8k`, `debeshjha1/kvasirinstrument`,
   `humansintheloop/teeth-segmentation-on-dental-x-ray-images`.
2. Set the accelerator to GPU T4 x2. The run takes about 9 minutes; CPU works but
   is roughly 20x slower.
3. Paste `train_kaggle.py` into a single code cell and run it.

The script prints four `RES` lines (one per task), a `PARITY` line (torch versus
NumPy on held-out frames, with the weight hash), and three marked blocks:
`SUMMARY_JSON`, `INT8_JSON` and `SAMPLE_JSON`. The int8 block is the exported
model; save it as `cholec_int8.json`.

Determinism: seeds are fixed, but CUDA kernels are not bit-exact, so expect
mIoU to move by about 0.01 between runs. An earlier run of the same
configuration scored 0.1736 on the laparoscopic test split against 0.1608 here.

## Locally (no GPU, no data)

```bash
cd offline
python test_offline_model.py   # conv vs naive reference, quantisation error, network guard
python verify.py               # only after the weights file is in place
```

## Publishing the weights

The training run writes `cholec_int8.json` as an output file. To put it somewhere
a person can fetch without a Kaggle account, the notebook
`robotic-surgery-publish-weights` (Kaggle, CPU only) attaches this notebook's
version 9 output as an input and uploads the file to a private Hugging Face repo
with `hf auth login` using the device-code flow - no token is written into the
notebook or into any transcript. The repo is
`minagayid/robotic-surgery-cholec-unet-int8`.

## Checking the offline package

`robotic-surgery-publish-weights` attaches the training notebook's output and
uploads the weights. `notebook0961e3e996` (`offline-verify-end-to-end-v2`) writes
`offline/surgical_seg_int8.py` and `offline/verify.py` into a fresh container,
copies the weights into `weights/`, and runs `verify.py`: hash check, tensor
count, a forward pass on a synthetic frame with sockets disabled, exit code 0.
That is the end-to-end check behind the claim that the package works offline.

## Phase recognition (Cholec80 workflow)

Runs as one Kaggle session, because a kernel output of 184,498 JPEGs is not
committed by Kaggle: the frames have to be built and consumed in the same run.

1. Create a Kaggle notebook, attach dataset `thuvu04/cholec80` (CC BY-NC-SA 4.0,
   the canonical release; the publisher's own copy is
   `https://s3.unistra.fr/camma_public/datasets/cholec80/cholec80.zip`).
2. Set accelerator GPU T4, internet off.
3. Paste `train_phase_recognition.py`. The `MODE` constant selects sampling:
   `"keyframe"` (about one frame every six seconds, 28,797 frames, 66 minutes on a
   T4) or `"dense"` (one frame per second, 184,498 frames, about 2.2 hours of
   decoding then training).
4. The run prints `RES` lines for the majority baseline, the CNN without temporal
   context, and the CNN+GRU, plus `BEST_VAL` and `EPOCH` lines, and writes
   `results.json`.

Split is fixed in the script to videos 1-32 train, 33-40 validation, 41-80 test,
following the Cholec80 README's own protocol. Do not change it to a random frame
split: frames from one operation are highly correlated and a frame split inflates
every number.

Two failures worth not repeating. A batch of 512 frames of 160x160 through four
conv blocks exhausts a 15 GB T4; the script caps frames per forward pass at 128
and accumulates gradients. And a constant-prediction baseline has no encoder, so
`predict_video` short-circuits on `hasattr(model, "enc")`.

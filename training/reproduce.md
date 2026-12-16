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

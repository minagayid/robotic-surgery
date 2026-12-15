# Offline surgical segmentation

A quantised version of the laparoscopic scene model, with an inference path that
needs nothing but NumPy. No torch, no GPU, no network calls at runtime: the
weights are a JSON file that ships with the code and the forward pass is plain
array arithmetic.

This exists because the point of the program is a system that works in an
air-gapped operating room. A model that needs a pip install and a download at
start-up is not that.

## What is here

| File | What it is |
|---|---|
| `surgical_seg_int8.py` | Model, int8 weight loader, NumPy forward pass, CLI |
| `weights/` | Where the trained weights go (see below) |
| `test_offline_model.py` | Self-checks: conv against a naive reference, pool/upsample round trip, quantisation error, and a network guard that fails if the model tries to open a socket |

## Getting the weights

The training run exports `cholec_int8.json` as a notebook output file. Download
it from the Kaggle version's Output tab and put it at
`weights/cholec_unet_small_int8.json`.

The run prints the SHA-256 and byte size of that exact JSON (the `PARITY` line).
The values measured on the run of record are:

    720,217 bytes
    sha256 d790660e3a0712b895e2e7cf1c5bd6259519ef20fc11abd0f43f13cf68d3a95b

`python verify.py` checks a downloaded file against them and then runs the NumPy
forward pass with every socket disabled, so a truncated or swapped file is caught
before it is used.

## Running it

```bash
python surgical_seg_int8.py predict --image frame.png --out mask.png --json
python surgical_seg_int8.py classes
```

Output is the class mask (0-12) plus the fraction of the frame each class covers.

## What the quantised model is

Per-tensor int8 weights with a float32 scale, float32 biases, argmax over 13
class logits at 160x160. The training run measures the difference between the
trained torch model and this NumPy implementation on held-out frames and prints
it as `PARITY`; the number is recorded in `docs/LEARNING_REAL.md`.

## What it is not

It is a research artefact. It labels a still frame; it does not track across
time, does not know where the instrument is in 3D, has no notion of tissue state,
and has no path to actuation. Nothing here has been validated for clinical use,
and the licence of the training data (CC BY-NC-SA 4.0) is non-commercial.

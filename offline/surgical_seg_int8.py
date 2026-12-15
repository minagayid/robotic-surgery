"""Offline int8 inference for the surgical scene segmentation model.

Pure NumPy. No torch, no network, no file downloads: the only input is the
weights JSON that ships next to this file.

The model is the UNetSmall trained on CholecSeg8k (13 classes). Every layer is
a 3x3 or 1x1 convolution, a ReLU, a 2x2 max pool or a nearest-neighbour upsample,
which is what makes a dependency-free reimplementation possible.

Usage:
    python -m surgical_seg_int8 predict --image frame.png --out mask.png
    python -m surgical_seg_int8 predict --image frame.png --json

Weights are per-tensor int8 with a float32 scale, biases float32.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys

import numpy as np

CLASS_NAMES = ['background', 'abdominal_wall', 'liver', 'gi_tract', 'fat',
               'connective_tissue', 'blood', 'loose_areolar', 'gallbladder',
               'instrument', 'cystic_duct', 'cystic_artery', 'clip']

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_WEIGHTS = os.path.join(HERE, 'weights', 'cholec_unet_small_int8.json')


def _decode(entry):
    """Decode one exported tensor.

    Conv weights are exported in PyTorch layout (out, in, kh, kw) and transposed
    here to the (kh, kw, in, out) layout the NumPy forward pass uses. Getting this
    wrong is silent: shapes broadcast and the model returns nonsense, so the
    shipped verify step compares against reference predictions.
    """
    if 'q' in entry:
        raw = np.frombuffer(base64.b64decode(entry['q']), dtype=np.int8)
        w = raw.astype(np.float32).reshape(entry['shape']) * np.float32(entry['scale'])
    else:
        raw = np.frombuffer(base64.b64decode(entry['f']), dtype=np.float32)
        w = raw.reshape(entry['shape'])
    if w.ndim == 4:
        w = np.transpose(w, (2, 3, 1, 0))
    return w


def load_weights(path=DEFAULT_WEIGHTS):
    with open(path) as fh:
        blob = json.load(fh)
    return {k: _decode(v) for k, v in blob.items()}


def conv2d(x, w, b, pad=1):
    """3x3/1x1 convolution, stride 1, 'same' padding for odd kernels."""
    if pad:
        x = np.pad(x, ((0, 0), (pad, pad), (pad, pad), (0, 0)))
    kh, kw, cin, cout = w.shape
    win = np.lib.stride_tricks.sliding_window_view(x, (kh, kw), axis=(1, 2))
    # win: (N, H, W, C, kh, kw) -> (N, H, W, kh, kw, C)
    win = np.transpose(win, (0, 1, 2, 4, 5, 3))
    out = win.reshape(-1, kh * kw * cin) @ w.reshape(kh * kw * cin, cout)
    out = out.reshape(x.shape[0], x.shape[1] - kh + 1, x.shape[2] - kw + 1, cout)
    return out + b


def relu(x):
    return np.maximum(x, 0.0, out=x)


def maxpool2(x):
    n, h, w, c = x.shape
    h2, w2 = h // 2, w // 2
    x = x[:, :h2 * 2, :w2 * 2, :]
    return x.reshape(n, h2, 2, w2, 2, c).max(axis=(2, 4))


def upsample2(x):
    return np.repeat(np.repeat(x, 2, axis=1), 2, axis=2)


def conv_block(x, wts, name):
    x = relu(conv2d(x, wts[name + '.c1.weight'], wts[name + '.c1.bias']))
    return relu(conv2d(x, wts[name + '.c2.weight'], wts[name + '.c2.bias']))


def forward(x, wts):
    """x: float32 (N, H, W, 3) in [0,1]. Returns (N, H, W) int class ids."""
    e1 = conv_block(x, wts, 'e1')
    e2 = conv_block(maxpool2(e1), wts, 'e2')
    e3 = conv_block(maxpool2(e2), wts, 'e3')
    b = conv_block(maxpool2(e3), wts, 'b')
    c3 = conv_block(np.concatenate([upsample2(conv2d(b, wts['d3.weight'], wts['d3.bias'])), e3], axis=3), wts, 'c3')
    c2 = conv_block(np.concatenate([upsample2(conv2d(c3, wts['d2.weight'], wts['d2.bias'])), e2], axis=3), wts, 'c2')
    c1 = conv_block(np.concatenate([upsample2(conv2d(c2, wts['d1.weight'], wts['d1.bias'])), e1], axis=3), wts, 'c1')
    logits = conv2d(c1, wts['head.weight'], wts['head.bias'], pad=0)
    return logits.argmax(axis=3)


def load_image(path, size=160):
    from PIL import Image
    img = Image.open(path).convert('RGB').resize((size, size), Image.BILINEAR)
    return np.asarray(img, dtype=np.float32)[None] / 255.0


def class_histogram(mask):
    ids, counts = np.unique(mask, return_counts=True)
    total = mask.size
    return {CLASS_NAMES[int(i)]: round(float(c) / total, 4) for i, c in zip(ids, counts)}


def main(argv=None):
    ap = argparse.ArgumentParser(prog='surgical_seg_int8')
    ap.add_argument('command', choices=['predict', 'classes'])
    ap.add_argument('--image')
    ap.add_argument('--out')
    ap.add_argument('--weights', default=DEFAULT_WEIGHTS)
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args(argv)

    if args.command == 'classes':
        print(json.dumps(CLASS_NAMES))
        return 0

    wts = load_weights(args.weights)
    x = load_image(args.image)
    mask = forward(x, wts)[0]
    result = {'image': args.image, 'size': list(mask.shape), 'class_fractions': class_histogram(mask),
              'weights': os.path.basename(args.weights)}
    if args.out:
        from PIL import Image
        Image.fromarray(mask.astype(np.uint8)).save(args.out)
        result['mask_path'] = args.out
    print(json.dumps(result, indent=2) if args.json else result)
    return 0


if __name__ == '__main__':
    sys.exit(main())

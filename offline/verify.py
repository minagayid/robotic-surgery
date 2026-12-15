"""Verify a downloaded weights file before using it.

Checks the SHA-256 against the value the training run printed, then runs the
NumPy forward pass on a deterministic synthetic frame with all sockets disabled,
so a truncated, swapped or network-dependent artefact fails here instead of in
an operating room.

    python verify.py [--weights weights/cholec_unet_small_int8.json]
"""
import argparse
import hashlib
import json
import os
import socket
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import surgical_seg_int8 as m

EXPECTED_SHA256 = 'd790660e3a0712b895e2e7cf1c5bd6259519ef20fc11abd0f43f13cf68d3a95b'
EXPECTED_BYTES = 720217
EXPECTED_LAYERS = 36


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--weights', default=os.path.join(HERE, 'weights', 'cholec_unet_small_int8.json'))
    ap.add_argument('--skip-hash', action='store_true',
                    help='only for a model you retrained yourself; records the hash instead of checking it')
    args = ap.parse_args()

    if not os.path.exists(args.weights):
        print('missing weights file:', args.weights)
        print('download cholec_int8.json from the Kaggle version Output tab and save it there')
        return 2

    raw = open(args.weights, 'rb').read()
    sha = hashlib.sha256(raw).hexdigest()
    print('bytes  ', len(raw), '(expected %d)' % EXPECTED_BYTES)
    print('sha256 ', sha)
    if args.skip_hash:
        print('hash check skipped')
    else:
        ok_bytes = len(raw) == EXPECTED_BYTES
        ok_sha = sha == EXPECTED_SHA256
        print('matches the training run:', ok_sha and ok_bytes)
        if not (ok_sha and ok_bytes):
            print('this file is not the artefact the parity number was measured on')
            return 1

    blob = json.loads(raw)
    print('tensors', len(blob), '(expected %d)' % EXPECTED_LAYERS)
    wts = {k: m._decode(v) for k, v in blob.items()}

    def deny(*a, **k):
        raise AssertionError('the model tried to open a network connection')
    socket.socket = deny
    socket.create_connection = deny

    rng = np.random.RandomState(0)
    x = rng.rand(1, 160, 160, 3).astype(np.float32)
    mask = m.forward(x, wts)
    ids, counts = np.unique(mask, return_counts=True)
    print('synthetic frame -> classes present:', [int(i) for i in ids][:13],
          'dominant fraction', round(float(counts.max()) / mask.size, 3))
    print('verify: OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())

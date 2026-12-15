"""Self-checks for the offline int8 model: no network, and the NumPy conv stack
agrees with a naive reference implementation on random weights."""
import base64
import json
import socket
import sys
import os

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import surgical_seg_int8 as m


def fake_weights(base=4, nclass=13):
    # torch layout: (out_channels, in_channels, kh, kw)
    shapes = {
        'e1.c1.weight': (base, 3, 3, 3), 'e1.c2.weight': (base, base, 3, 3),
        'e2.c1.weight': (base * 2, base, 3, 3), 'e2.c2.weight': (base * 2, base * 2, 3, 3),
        'e3.c1.weight': (base * 4, base * 2, 3, 3), 'e3.c2.weight': (base * 4, base * 4, 3, 3),
        'b.c1.weight': (base * 8, base * 4, 3, 3), 'b.c2.weight': (base * 8, base * 8, 3, 3),
        'd3.weight': (base * 4, base * 8, 3, 3), 'c3.c1.weight': (base * 4, base * 8, 3, 3),
        'c3.c2.weight': (base * 4, base * 4, 3, 3),
        'd2.weight': (base * 2, base * 4, 3, 3), 'c2.c1.weight': (base * 2, base * 4, 3, 3),
        'c2.c2.weight': (base * 2, base * 2, 3, 3),
        'd1.weight': (base, base * 2, 3, 3), 'c1.c1.weight': (base, base * 2, 3, 3),
        'c1.c2.weight': (base, base, 3, 3),
        'head.weight': (nclass, base, 1, 1),
    }
    out = {}
    rng = np.random.RandomState(0)
    for name, shp in shapes.items():
        w = rng.randn(*shp).astype(np.float32) * 0.3
        out[name] = w
        out[name.replace('.weight', '.bias')] = rng.randn(shp[0]).astype(np.float32) * 0.1
    return out


def export(wts):
    blob = {}
    for name, a in wts.items():
        if a.ndim == 4:
            s = float(np.abs(a).max() / 127.0) or 1e-8
            q = np.clip(np.round(a / s), -127, 127).astype(np.int8)
            blob[name] = {'shape': list(a.shape), 'scale': s,
                          'q': base64.b64encode(q.tobytes()).decode()}
        else:
            blob[name] = {'shape': list(a.shape),
                          'f': base64.b64encode(a.astype(np.float32).tobytes()).decode()}
    return blob


def naive_conv(x, w, b, pad=1):
    if pad:
        x = np.pad(x, ((0, 0), (pad, pad), (pad, pad), (0, 0)))
    n, h, wd, c = x.shape
    kh, kw, cin, cout = w.shape
    out = np.zeros((n, h - kh + 1, wd - kw + 1, cout), np.float32)
    for i in range(h - kh + 1):
        for j in range(wd - kw + 1):
            patch = x[:, i:i + kh, j:j + kw, :]
            out[:, i, j, :] = np.tensordot(patch, w, axes=([1, 2, 3], [0, 1, 2])) + b
    return out


def test_no_network():
    def deny(*a, **k):
        raise AssertionError('offline model attempted a network connection')
    socket.socket = deny
    socket.create_connection = deny
    wts = m.load_weights(os.path.join(os.path.dirname(m.__file__), 'weights', 'cholec_unet_small_int8.json')) \
        if os.path.exists(os.path.join(os.path.dirname(m.__file__), 'weights', 'cholec_unet_small_int8.json')) else None
    if wts is None:
        print('no shipped weights yet; network guard installed only')
        return
    x = np.random.RandomState(1).rand(1, 160, 160, 3).astype(np.float32)
    m.forward(x, wts)


def test_conv_matches_naive():
    rng = np.random.RandomState(2)
    x = rng.rand(1, 7, 7, 3).astype(np.float32)
    w = rng.randn(3, 3, 3, 5).astype(np.float32)
    b = rng.randn(5).astype(np.float32)
    a = m.conv2d(x, w, b)
    c = naive_conv(x, w, b)
    assert a.shape == c.shape, (a.shape, c.shape)
    assert np.allclose(a, c, atol=1e-4), np.abs(a - c).max()


def test_forward_shapes_and_quantisation():
    wts = fake_weights()
    blob = export(wts)
    decoded = {k: m._decode(v) for k, v in blob.items()}
    x = np.random.RandomState(3).rand(2, 32, 32, 3).astype(np.float32)
    mask = m.forward(x, decoded)
    assert mask.shape == (2, 32, 32), mask.shape
    assert mask.min() >= 0 and mask.max() <= 12
    # quantisation must stay close to the float weights
    def _torch_to_np(a):
        return np.transpose(a, (2, 3, 1, 0)) if a.ndim == 4 else a
    err = max(float(np.abs(decoded[k] - _torch_to_np(wts[k])).max()) for k in wts)
    print('max int8 quantisation error', round(err, 5))
    assert err < 0.02


def test_upsample_pool_roundtrip():
    x = np.arange(16, dtype=np.float32).reshape(1, 4, 4, 1)
    assert m.upsample2(x).shape == (1, 8, 8, 1)
    assert m.maxpool2(m.upsample2(x)).shape == (1, 4, 4, 1)
    assert np.array_equal(m.maxpool2(m.upsample2(x)), x)


if __name__ == '__main__':
    test_conv_matches_naive()
    test_upsample_pool_roundtrip()
    test_forward_shapes_and_quantisation()
    test_no_network()
    print('offline model self-checks passed')

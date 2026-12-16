"""Robotic surgery: real training run on public surgical and dental data.

Runs inside a Kaggle notebook with the datasets mounted read-only under
/kaggle/input. No network access is used. Prints a JSON summary at the end.
"""
import os, glob, json, time, math, base64
import numpy as np
from PIL import Image
import torch, torch.nn as nn, torch.nn.functional as F

SEED = 0
np.random.seed(SEED); torch.manual_seed(SEED)
DEV = 'cuda' if torch.cuda.is_available() else 'cpu'
OUT = {'device': DEV, 'torch': torch.__version__,
       'gpu': torch.cuda.get_device_name(0) if DEV == 'cuda' else 'cpu',
       'gpu_count': torch.cuda.device_count() if DEV == 'cuda' else 0, 'tasks': {}}
print('DEVICE', DEV, OUT['gpu'], 'count', OUT['gpu_count'], flush=True)


class ConvBlock(nn.Module):
    def __init__(self, cin, cout):
        super().__init__()
        self.c1 = nn.Conv2d(cin, cout, 3, padding=1)
        self.c2 = nn.Conv2d(cout, cout, 3, padding=1)

    def forward(self, x):
        return F.relu(self.c2(F.relu(self.c1(x))))


class UNetSmall(nn.Module):
    """U-Net with nearest-neighbour upsampling, no normalisation layers.

    Deliberately plain: every layer is a 3x3/1x1 convolution or a nearest
    upsample, so the exported int8 weights run in plain NumPy with no torch.
    """

    def __init__(self, cin=3, nclass=13, base=16):
        super().__init__()
        self.e1 = ConvBlock(cin, base)
        self.e2 = ConvBlock(base, base * 2)
        self.e3 = ConvBlock(base * 2, base * 4)
        self.b = ConvBlock(base * 4, base * 8)
        self.d3 = nn.Conv2d(base * 8, base * 4, 3, padding=1)
        self.c3 = ConvBlock(base * 8, base * 4)
        self.d2 = nn.Conv2d(base * 4, base * 2, 3, padding=1)
        self.c2 = ConvBlock(base * 4, base * 2)
        self.d1 = nn.Conv2d(base * 2, base, 3, padding=1)
        self.c1 = ConvBlock(base * 2, base)
        self.head = nn.Conv2d(base, nclass, 1)

    def forward(self, x):
        e1 = self.e1(x)
        e2 = self.e2(F.max_pool2d(e1, 2))
        e3 = self.e3(F.max_pool2d(e2, 2))
        b = self.b(F.max_pool2d(e3, 2))
        c3 = self.c3(torch.cat([F.interpolate(self.d3(b), scale_factor=2, mode='nearest'), e3], 1))
        c2 = self.c2(torch.cat([F.interpolate(self.d2(c3), scale_factor=2, mode='nearest'), e2], 1))
        c1 = self.c1(torch.cat([F.interpolate(self.d1(c2), scale_factor=2, mode='nearest'), e1], 1))
        return self.head(c1)


def nparams(m):
    return int(sum(p.numel() for p in m.parameters()))


@torch.no_grad()
def predict(model, X_t, bs=16):
    model.eval()
    outs = []
    for i in range(0, X_t.shape[0], bs):
        outs.append(model(X_t[i:i + bs]).argmax(1).cpu().numpy())
    return np.concatenate(outs, 0)


def evaluate(model, X_t, Y, nclass):
    P = predict(model, X_t)
    ious = []
    for c in range(nclass):
        gt = (Y == c); pr = (P == c)
        u = np.logical_or(gt, pr).sum()
        ious.append(float(np.logical_and(gt, pr).sum() / u) if (gt.sum() > 0 and u > 0) else None)
    valid = [i for i in ious if i is not None]
    return {'miou': round(float(np.mean(valid)), 4) if valid else 0.0,
            'px_acc': round(float((P == Y).mean()), 4),
            'per_class_iou': {str(c): (round(ious[c], 4) if ious[c] is not None else None) for c in range(nclass)}}


def class_weights(Y, nclass, cap=20.0):
    """Inverse-frequency weights, normalised to mean 1 and capped.

    Surgical masks are dominated by background and a few large organs; without
    this the network converges to "predict background everywhere" and scores a
    high pixel accuracy while segmenting nothing.
    """
    freq = np.bincount(Y.ravel(), minlength=nclass).astype(np.float64)
    freq = np.maximum(freq, 1.0) / freq.sum()
    w = 1.0 / (freq + 1e-8)
    w = np.minimum(w, cap)
    w = w / w.mean()
    return torch.tensor(w, dtype=torch.float32, device=DEV)


def train_seg(Xtr, Ytr, Xva, Yva, nclass, epochs, lr=2e-3, bs=16, tag='seg'):
    """Train with cross-entropy, inverse-frequency class weights and a cosine
    learning-rate decay. Batches are built from the uint8 arrays on demand so a
    few thousand 160x160 frames fit comfortably on one T4."""
    model = UNetSmall(3, nclass).to(DEV)
    opt = torch.optim.Adam(model.parameters(), lr=lr)
    cw = class_weights(Ytr, nclass)
    print(tag, 'class_weights', [round(float(v), 2) for v in cw.cpu().numpy()], flush=True)
    Xva_t = torch.from_numpy(Xva).permute(0, 3, 1, 2).float().div(255).to(DEV)
    n = Xtr.shape[0]
    # Class-balanced frame sampling: a frame's weight is the mean inverse frequency
    # of the classes it contains, so frames with rare structures (cystic duct, GI
    # tract, blood) are drawn far more often than plain uniform shuffling would.
    freq = np.bincount(Ytr.ravel(), minlength=nclass).astype(np.float64)
    freq = np.maximum(freq, 1.0) / max(freq.sum(), 1.0)
    inv = 1.0 / (freq + 1e-8)
    present = np.zeros((n, nclass), np.float32)
    for i in range(n):
        present[i] = np.bincount(Ytr[i].ravel(), minlength=nclass) > 0
    fw = (present * inv[None, :]).sum(1) / np.maximum(present.sum(1), 1.0)
    fw = np.clip(fw, 0, np.percentile(fw, 99))
    p_frame = fw / fw.sum()
    rng = np.random.RandomState(SEED)
    hist = []
    for ep in range(epochs):
        model.train()
        for g in opt.param_groups:
            g['lr'] = lr * 0.5 * (1.0 + math.cos(math.pi * ep / max(epochs, 1)))
        tot, nb = 0.0, 0
        for i in range(0, n, bs):
            idx = rng.choice(n, size=min(bs, n - i), replace=True, p=p_frame)
            xb = torch.from_numpy(Xtr[idx]).permute(0, 3, 1, 2).float().div(255).to(DEV)
            yb = torch.from_numpy(Ytr[idx]).long().to(DEV)
            opt.zero_grad()
            loss = F.cross_entropy(model(xb), yb, weight=cw)
            loss.backward()
            opt.step()
            tot += float(loss); nb += 1
        va = evaluate(model, Xva_t, Yva, nclass)
        hist.append({'epoch': ep + 1, 'train_loss': round(tot / max(nb, 1), 4),
                     'val_miou': va['miou'], 'val_px_acc': va['px_acc']})
        print(tag, hist[-1], flush=True)
    return model, hist

# ---------------------------------------------------------------- CholecSeg8k
# The *_endo_mask.png (watershed) mask stores one class id per pixel, repeated on
# all three channels. The ids are the hex digit pairs from the dataset's own
# description ("Table I: class names and the RGB hexcode in the watershed masks"),
# written as decimal numbers: class 1 is #111111 -> 11, class 2 is #212121 -> 21,
# and so on. 50 (#505050) is the black background.
WATERSHED_TO_CLASS = {0: 0, 50: 0, 11: 1, 21: 2, 13: 3, 12: 4, 31: 5, 23: 6,
                      24: 7, 25: 8, 32: 9, 22: 10, 33: 11, 41: 12}
CLASS_NAMES = ['background', 'abdominal_wall', 'liver', 'gi_tract', 'fat',
               'grasper', 'connective_tissue', 'blood', 'cystic_duct',
               'l_hook_electrocautery', 'gallbladder', 'hepatic_vein',
               'liver_ligament']


def _read_pair(args):
    """Read one frame and its watershed mask at the target size."""
    import cv2
    p, mp, size = args
    img = cv2.imread(p, cv2.IMREAD_COLOR)
    if img is None:
        return None, None, {}
    img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    img = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
    m = cv2.imread(mp, cv2.IMREAD_UNCHANGED)
    if m is None:
        return None, None, {}
    if m.ndim == 3:
        m = m[:, :, 0]
    m = cv2.resize(m, (size, size), interpolation=cv2.INTER_NEAREST)
    lab = np.zeros(m.shape, np.uint8)
    known = np.zeros(m.shape, bool)
    for v, cid in WATERSHED_TO_CLASS.items():
        sel = (m == v)
        lab[sel] = cid
        known |= sel
    unk = ~known
    unknown_values = {}
    if unk.any():
        for v in np.unique(m[unk]):
            unknown_values[int(v)] = int((m[unk] == v).sum())
    return img, lab, {'unknown': int(unk.sum()), 'px': int(lab.size), 'values': unknown_values}


def cholec(size=320, per_video_train=460, per_video_eval=120, epochs=60, workers=8):
    from concurrent.futures import ThreadPoolExecutor
    root = '/kaggle/input/datasets/newslab/cholecseg8k'
    vids = sorted([d for d in os.listdir(root) if d.startswith('video')])
    idx = {v: sorted(glob.glob(f'{root}/{v}/*/*_endo.png')) for v in vids}
    test_v, val_v = ['video43', 'video55'], ['video37', 'video52']
    train_v = [v for v in vids if v not in test_v + val_v]
    stats = {'unknown': 0, 'px': 0, 'values': {}}

    def load(vs, k):
        jobs = []
        for v in vs:
            fr = idx[v]
            if not fr:
                continue
            for i in np.linspace(0, len(fr) - 1, min(k, len(fr))).astype(int):
                p = fr[i]
                mp = p.replace('_endo.png', '_endo_mask.png')
                if os.path.exists(mp):
                    jobs.append((p, mp, size))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            out = list(ex.map(_read_pair, jobs))
        X = [o[0] for o in out if o[0] is not None]
        Y = [o[1] for o in out if o[1] is not None]
        for o in out:
            if o[0] is None:
                continue
            stats['unknown'] += o[2]['unknown']
            stats['px'] += o[2]['px']
            for k2, v2 in o[2]['values'].items():
                stats['values'][k2] = stats['values'].get(k2, 0) + v2
        return np.stack(X), np.stack(Y)

    t0 = time.time()
    Xtr, Ytr = load(train_v, per_video_train)
    Xva, Yva = load(val_v, per_video_eval)
    Xte, Yte = load(test_v, per_video_eval)
    frac = {CLASS_NAMES[c]: round(float((Ytr == c).mean()), 5) for c in range(13)}
    res = {'source': 'CholecSeg8k (newslab/cholecseg8k), CC BY-NC-SA 4.0',
           'videos_total': len(vids), 'videos_train': train_v, 'videos_val': val_v, 'videos_test': test_v,
           'frames_available': int(sum(len(v) for v in idx.values())),
           'frames_train': int(Xtr.shape[0]), 'frames_val': int(Xva.shape[0]), 'frames_test': int(Xte.shape[0]),
           'resolution': size, 'nclass': 13, 'class_names': CLASS_NAMES,
           'unmapped_pixel_fraction': round(stats['unknown'] / max(stats['px'], 1), 6),
           'unmapped_values_seen': {str(k): v for k, v in sorted(stats['values'].items())[:12]},
           'class_pixel_fraction_train': frac,
           'classes_present_in_train': [c for c in range(13) if frac[CLASS_NAMES[c]] > 0],
           'load_seconds': round(time.time() - t0, 1)}
    print('cholec', Xtr.shape, Xva.shape, Xte.shape, 'unmapped', res['unmapped_pixel_fraction'],
          'present', res['classes_present_in_train'], 'load_s', res['load_seconds'], flush=True)
    if res['unmapped_pixel_fraction'] > 0.01:
        raise RuntimeError('mask decoding looks wrong: %.3f of pixels unmapped, values %s'
                           % (res['unmapped_pixel_fraction'], res['unmapped_values_seen']))
    if len(res['classes_present_in_train']) < 5:
        raise RuntimeError('mask decoding looks wrong: only %s classes present' % res['classes_present_in_train'])
    model, hist = train_seg(Xtr, Ytr, Xva, Yva, 13, epochs=epochs, tag='cholec')
    Xte_t = torch.from_numpy(Xte).permute(0, 3, 1, 2).float().div(255).to(DEV)
    ev = evaluate(model, Xte_t, Yte, 13)
    maj = int(np.bincount(Ytr.ravel(), minlength=13).argmax())
    res.update({'epochs': hist, 'params': nparams(model), 'test': ev,
                'baseline_majority_class': CLASS_NAMES[maj],
                'baseline_majority_px_acc': round(float((Yte == maj).mean()), 4),
                'baseline_uniform_px_acc': round(1.0 / 13, 4),
                'train_seconds': round(time.time() - t0, 1)})
    return model, res, (Xte, Yte)

# ---------------------------------------------------------------- Kvasir-Instrument
def kvasir(size=160, epochs=12):
    root = '/kaggle/input/datasets/debeshjha1/kvasirinstrument/kvasir-instrument'
    imgs = sorted(glob.glob(root + '/images/images/*'))

    def load(items):
        X, Y = [], []
        for p in items:
            stem = os.path.splitext(os.path.basename(p))[0]
            mp = f'{root}/masks/masks/{stem}.png'
            if not os.path.exists(mp):
                continue
            X.append(np.array(Image.open(p).convert('RGB').resize((size, size), Image.BILINEAR)))
            m = np.array(Image.open(mp).convert('L').resize((size, size), Image.NEAREST))
            Y.append((m > 127).astype(np.uint8))
        return np.stack(X), np.stack(Y)

    rng = np.random.RandomState(SEED)
    order = rng.permutation(len(imgs))
    tr = [imgs[i] for i in order[:470]]
    va = [imgs[i] for i in order[470:530]]
    te = [imgs[i] for i in order[530:]]
    Xtr, Ytr = load(tr); Xva, Yva = load(va); Xte, Yte = load(te)
    res = {'source': 'Kvasir-Instrument (debeshjha1/kvasirinstrument), data files (c) original authors',
           'frames_train': int(Xtr.shape[0]), 'frames_val': int(Xva.shape[0]), 'frames_test': int(Xte.shape[0]),
           'resolution': size, 'nclass': 2, 'instrument_pixel_fraction_train': round(float(Ytr.mean()), 4)}
    model, hist = train_seg(Xtr, Ytr, Xva, Yva, 2, epochs=epochs, tag='kvasir')
    Xte_t = torch.from_numpy(Xte).permute(0, 3, 1, 2).float().div(255).to(DEV)
    ev = evaluate(model, Xte_t, Yte, 2)
    P = predict(model, Xte_t)
    dice = float(2 * np.logical_and(P == 1, Yte == 1).sum() /
                 max((P == 1).sum() + (Yte == 1).sum(), 1))
    res.update({'epochs': hist, 'params': nparams(model), 'test': ev,
                'test_dice_instrument': round(dice, 4),
                'baseline_majority_px_acc': round(float((Yte == 0).mean()), 4)})
    return model, res


# ---------------------------------------------------------------- dental
def _polygons_from_json(obj, acc):
    """Collect every polygon (a list of >=3 [x, y] number pairs) anywhere in a
    JSON document, so the loader does not depend on one annotation schema."""
    if isinstance(obj, dict):
        for v in obj.values():
            _polygons_from_json(v, acc)
    elif isinstance(obj, list):
        if len(obj) >= 3 and all(isinstance(p, (list, tuple)) and len(p) == 2
                                 and all(isinstance(c, (int, float)) for c in p) for p in obj):
            acc.append([(float(p[0]), float(p[1])) for p in obj])
        else:
            for v in obj:
                _polygons_from_json(v, acc)


def dental(size=160, epochs=10):
    import json as _json
    from PIL import ImageDraw
    root = '/kaggle/input/datasets/humansintheloop/teeth-segmentation-on-dental-x-ray-images'
    mask_dirs, ann_dirs, img_dirs = [], [], []
    for dirpath, dirnames, filenames in os.walk(root):
        low = os.path.basename(dirpath).lower()
        if 'mask' in low and any(f.lower().endswith('.png') for f in filenames):
            mask_dirs.append(dirpath)
        if low == 'ann' and any(f.lower().endswith('.json') for f in filenames):
            ann_dirs.append(dirpath)
        if low == 'img':
            img_dirs.append(dirpath)

    def png_foreground_fraction(d, n=25):
        files = sorted(glob.glob(d + '/*.png'))[:n]
        vals = []
        for f in files:
            a = np.array(Image.open(f).convert('L'))
            vals.append(float((a > 0).mean()))
        return (float(np.mean(vals)) if vals else -1.0), len(glob.glob(d + '/*.png'))

    diag = []
    chosen = None
    for d in mask_dirs:
        frac, cnt = png_foreground_fraction(d)
        diag.append({'dir': d, 'png_count': cnt, 'mean_foreground': round(frac, 4)})
        if 0.02 <= frac <= 0.6 and chosen is None:
            chosen = ('png', d, frac, cnt)
    label_route = 'png_mask'
    if chosen is None and ann_dirs:
        label_route = 'json_polygons'

    def load_png_pairs(d):
        imgdir = os.path.join(os.path.dirname(d), 'img')
        pairs = []
        for mp in sorted(glob.glob(d + '/*.png')):
            stem = os.path.splitext(os.path.basename(mp))[0]
            for ext in ('.jpg', '.png', '.jpeg'):
                ip = os.path.join(imgdir, stem + ext)
                if os.path.exists(ip):
                    pairs.append((ip, mp)); break
        return pairs

    def load_json_pairs(ad):
        imgdir = os.path.join(os.path.dirname(ad), 'img')
        pairs = []
        for jp in sorted(glob.glob(ad + '/*.json')):
            stem = os.path.splitext(os.path.basename(jp))[0]
            for ext in ('.jpg', '.png', '.jpeg'):
                ip = os.path.join(imgdir, stem + ext)
                if os.path.exists(ip):
                    pairs.append((ip, jp)); break
        return pairs

    if label_route == 'png_mask':
        pairs = load_png_pairs(chosen[1])
        def load_one(ip, mp):
            img = Image.open(ip).convert('RGB').resize((size, size), Image.BILINEAR)
            m = Image.open(mp).convert('L').resize((size, size), Image.NEAREST)
            return np.array(img), (np.array(m) > 0).astype(np.uint8)
    else:
        ad = sorted(ann_dirs)[0]
        pairs = load_json_pairs(ad)
        def load_one(ip, mp):
            img = Image.open(ip).convert('RGB').resize((size, size), Image.BILINEAR)
            poly = []
            _polygons_from_json(_json.load(open(mp)), poly)
            canvas = Image.new('L', (size, size), 0)
            draw = ImageDraw.Draw(canvas)
            for p in poly:
                draw.polygon(p, fill=1)
            return np.array(img), (np.array(canvas) > 0).astype(np.uint8)

    if len(pairs) < 50:
        return None, {'error': 'too few image/label pairs', 'route': label_route,
                      'pairs': len(pairs), 'mask_dirs': diag[:6]}
    rng = np.random.RandomState(SEED)
    order = rng.permutation(len(pairs))
    n = len(pairs)
    tr = [pairs[i] for i in order[:int(n * 0.8)]]
    va = [pairs[i] for i in order[int(n * 0.8):int(n * 0.9)]]
    te = [pairs[i] for i in order[int(n * 0.9):]]

    def load(sub):
        X, Y = [], []
        for ip, mp in sub:
            a, b = load_one(ip, mp)
            X.append(a); Y.append(b)
        return np.stack(X), np.stack(Y)

    Xtr, Ytr = load(tr); Xva, Yva = load(va); Xte, Yte = load(te)
    if Ytr.mean() < 0.005 or Ytr.mean() > 0.8:
        return None, {'error': 'label mask looks degenerate', 'route': label_route,
                      'foreground_fraction': round(float(Ytr.mean()), 4), 'mask_dirs': diag[:6]}
    res = {'source': 'Teeth segmentation on dental radiographs (humansintheloop), CC0 1.0',
           'label_route': label_route, 'label_source': chosen[1] if chosen else sorted(ann_dirs)[0],
           'mask_dir_candidates': diag[:6],
           'frames_train': int(Xtr.shape[0]), 'frames_val': int(Xva.shape[0]),
           'frames_test': int(Xte.shape[0]), 'resolution': size, 'nclass': 2,
           'tooth_pixel_fraction_train': round(float(Ytr.mean()), 4)}
    model, hist = train_seg(Xtr, Ytr, Xva, Yva, 2, epochs=epochs, tag='dental')
    Xte_t = torch.from_numpy(Xte).permute(0, 3, 1, 2).float().div(255).to(DEV)
    ev = evaluate(model, Xte_t, Yte, 2)
    P = predict(model, Xte_t)
    dice = float(2 * np.logical_and(P == 1, Yte == 1).sum() /
                 max((P == 1).sum() + (Yte == 1).sum(), 1))
    res.update({'params': nparams(model), 'test': ev, 'test_dice_teeth': round(dice, 4),
                'baseline_majority_px_acc': round(float((Yte == 0).mean()), 4),
                'epochs': hist})
    return model, res

# ---------------------------------------------------------------- RL: reaching sim
class ReachEnv:
    """Planar 2-link arm (link length 1, joint limits +/-2.6 rad).

    Action is a joint delta clipped to +/-0.15 rad per step. Reward is minus the
    end-effector distance to a random reachable target, plus 1.0 on reaching
    within 0.08. Horizon 60 steps. This is a kinematic reaching task, not a
    surgical task and not a physics simulation.
    """

    OBS, ACT = 10, 2

    def __init__(self, horizon=60, seed=0):
        self.horizon = horizon
        self.rng = np.random.RandomState(seed)
        self.reset()

    def ee(self):
        a, b = self.q
        return np.array([math.cos(a) + math.cos(a + b), math.sin(a) + math.sin(a + b)])

    def obs(self):
        e = self.ee()
        d = self.target - e
        return np.concatenate([np.sin(self.q), np.cos(self.q), e / 2.0, self.target / 2.0,
                               [np.linalg.norm(d) / 2.0, self.t / self.horizon]]).astype(np.float32)

    def reset(self):
        self.q = self.rng.uniform(-1.0, 1.0, 2)
        self.t = 0
        t = self.rng.uniform(-1.6, 1.6, 2)
        self.target = t / max(np.linalg.norm(t), 1e-6) * self.rng.uniform(0.5, 1.9)
        return self.obs()

    def step(self, a):
        a = np.clip(np.asarray(a, np.float32), -0.15, 0.15)
        self.q = np.clip(self.q + a, -2.6, 2.6)
        self.t += 1
        d = float(np.linalg.norm(self.target - self.ee()))
        r = -d + (1.0 if d < 0.08 else 0.0)
        return self.obs(), r, (self.t >= self.horizon or d < 0.08), d


class ActorCritic(nn.Module):
    def __init__(self, obs=ReachEnv.OBS, act=2, h=64):
        super().__init__()
        self.body = nn.Sequential(nn.Linear(obs, h), nn.Tanh(), nn.Linear(h, h), nn.Tanh())
        self.pi = nn.Linear(h, act)
        self.v = nn.Linear(h, 1)
        self.logstd = nn.Parameter(torch.zeros(act))

    def forward(self, x):
        z = self.body(x)
        return self.pi(z), self.v(z).squeeze(-1)


def train_ppo(iters=300, nenv=8, steps=128, epochs=4, gamma=0.99, lam=0.95):
    envs = [ReachEnv(seed=i) for i in range(nenv)]
    obs = np.stack([e.reset() for e in envs])
    net = ActorCritic().to(DEV)
    opt = torch.optim.Adam(net.parameters(), lr=3e-3)
    hist = []
    t0 = time.time()
    for it in range(iters):
        O, A, R, D, LP, V = [], [], [], [], [], []
        for _ in range(steps):
            ot = torch.from_numpy(obs).float().to(DEV)
            with torch.no_grad():
                mu, v = net(ot)
                std = net.logstd.exp()
                dist = torch.distributions.Normal(mu, std)
                a = dist.sample()
                lp = dist.log_prob(a).sum(-1)
            act = a.cpu().numpy()
            nobs, rew, done, _ = [], [], [], []
            for i, e in enumerate(envs):
                o2, r, d, _ = e.step(act[i])
                if d:
                    o2 = e.reset()
                nobs.append(o2); rew.append(r); done.append(float(d))
            O.append(obs); A.append(act); R.append(np.array(rew, np.float32))
            D.append(np.array(done, np.float32)); LP.append(lp.cpu().numpy()); V.append(v.cpu().numpy())
            obs = np.stack(nobs)
        O = torch.from_numpy(np.concatenate(O)).float().to(DEV)
        A = torch.from_numpy(np.concatenate(A)).float().to(DEV)
        R = torch.from_numpy(np.stack(R)).float().to(DEV)      # (steps, nenv)
        D = torch.from_numpy(np.stack(D)).float().to(DEV)      # (steps, nenv)
        LP = torch.from_numpy(np.stack(LP)).float().to(DEV)    # (steps, nenv)
        V = torch.from_numpy(np.stack(V)).float().to(DEV)      # (steps, nenv)
        adv = torch.zeros_like(R); last = torch.zeros(nenv, device=DEV)
        for t in reversed(range(steps)):
            nv = V[t + 1] if t + 1 < steps else torch.zeros(nenv, device=DEV)
            nonterm = 1.0 - D[t]
            delta = R[t] + gamma * nv * nonterm - V[t]
            last = delta + gamma * lam * nonterm * last
            adv[t] = last
        ret = (adv + V).reshape(-1)
        adv = adv.reshape(-1)
        adv = (adv - adv.mean()) / (adv.std() + 1e-8)
        for _ in range(epochs):
            mu, v = net(O)
            dist = torch.distributions.Normal(mu, net.logstd.exp())
            lp = dist.log_prob(A).sum(-1)
            ratio = torch.exp(lp - LP.reshape(-1))
            s1 = ratio * adv
            s2 = torch.clamp(ratio, 0.8, 1.2) * adv
            loss = -torch.min(s1, s2).mean() + 0.5 * F.mse_loss(v, ret) - 0.01 * dist.entropy().sum(-1).mean()
            opt.zero_grad(); loss.backward(); opt.step()
        hist.append({'iter': it + 1, 'mean_return': round(float(R.mean() * steps), 3),
                     'loss': round(float(loss), 4)})
        if (it + 1) % 10 == 0:
            print('ppo', hist[-1], flush=True)

    def rollout(policy=None, episodes=200, seed0=1000):
        succ, rets, dists = 0, [], []
        rng = np.random.RandomState(4242)
        for k in range(episodes):
            e = ReachEnv(seed=seed0 + k)
            o = e.reset(); done = False; tot = 0.0; d = None
            while not done:
                if policy is None:
                    a = rng.uniform(-0.15, 0.15, 2)   # fresh action every step
                else:
                    with torch.no_grad():
                        a = policy(torch.from_numpy(o).float().to(DEV)[None]).cpu().numpy()[0]
                o, r, done, d = e.step(a); tot += r
            succ += int(d < 0.08); rets.append(tot); dists.append(d)
        return {'success_rate': round(succ / episodes, 4), 'mean_return': round(float(np.mean(rets)), 3),
                'mean_final_distance': round(float(np.mean(dists)), 4), 'episodes': episodes}

    learned = rollout(lambda x: net(x)[0])
    rnd = rollout(None)
    return net, {'iters': iters, 'envs': nenv, 'steps_per_iter': steps, 'horizon': 60,
                 'history': hist, 'learned': learned, 'random_baseline': rnd,
                 'train_seconds': round(time.time() - t0, 1)}


# ---------------------------------------------------------------- export
def quantise(model):
    """Per-tensor int8 quantisation of every conv weight, float32 biases."""
    blobs = {}
    for name, p in model.state_dict().items():
        a = p.detach().cpu().numpy()
        if a.ndim == 4:
            s = float(np.abs(a).max() / 127.0) or 1e-8
            q = np.clip(np.round(a / s), -127, 127).astype(np.int8)
            blobs[name] = {'shape': list(a.shape), 'scale': s,
                           'q': base64.b64encode(q.tobytes()).decode()}
        else:
            blobs[name] = {'shape': list(a.shape),
                           'f': base64.b64encode(a.astype(np.float32).tobytes()).decode()}
    return blobs


def main():
    cholec_model, cholec_res, (Xte, Yte) = cholec()
    OUT['tasks']['cholecseg8k'] = cholec_res
    print('RES', json.dumps({k: v for k, v in cholec_res.items() if k != 'epochs'})[:1900], flush=True)
    json.dump(OUT, open('/kaggle/working/summary_partial.json', 'w'), indent=2)

    k_model, k_res = kvasir()
    OUT['tasks']['kvasir_instrument'] = k_res
    print('RES', json.dumps({k: v for k, v in k_res.items() if k != 'epochs'})[:1900], flush=True)
    json.dump(OUT, open('/kaggle/working/summary_partial.json', 'w'), indent=2)

    d_model, d_res = dental()
    OUT['tasks']['dental_teeth'] = d_res if d_res else {'error': 'dental task skipped'}
    print('RES', json.dumps({k: v for k, v in (OUT['tasks']['dental_teeth'] or {}).items() if k != 'epochs'})[:1900], flush=True)
    json.dump(OUT, open('/kaggle/working/summary_partial.json', 'w'), indent=2)

    net, rl_res = train_ppo()
    OUT['tasks']['rl_reaching'] = rl_res
    print('RES', json.dumps({k: v for k, v in rl_res.items() if k != 'history'})[:1900], flush=True)
    json.dump(OUT, open('/kaggle/working/summary.json', 'w'), indent=2)

    # exported artefacts for the offline package
    torch.save(cholec_model.state_dict(), '/kaggle/working/cholec_unet_small.pt')
    if d_model is not None:
        torch.save(d_model.state_dict(), '/kaggle/working/dental_unet_small.pt')
    torch.save(net.state_dict(), '/kaggle/working/reach_ppo.pt')
    q = quantise(cholec_model)
    with open('/kaggle/working/cholec_int8.json', 'w') as f:
        json.dump(q, f)
    OUT['parity'] = parity_check(cholec_model, Xte)
    json.dump(OUT, open('/kaggle/working/summary.json', 'w'), indent=2)
    print('EXPORT_SIZES', {k: len(json.dumps(v)) for k, v in q.items()} if False else len(json.dumps(q)), flush=True)
    print('SUMMARY_JSON_BEGIN', flush=True)
    print(json.dumps(OUT), flush=True)
    print('SUMMARY_JSON_END', flush=True)
    print('INT8_JSON_BEGIN', flush=True)
    print(json.dumps(q), flush=True)
    print('INT8_JSON_END', flush=True)


# ---------------------------------------------------------------- parity check
# The offline package ships a NumPy reimplementation of this exact network. This
# block runs both implementations on held-out frames inside the run, so the
# claim "the offline model reproduces the trained model" is measured, not assumed.
def numpy_conv(x, w, b, pad=1):
    if pad:
        x = np.pad(x, ((0, 0), (pad, pad), (pad, pad), (0, 0)))
    kh, kw, cin, cout = w.shape
    win = np.lib.stride_tricks.sliding_window_view(x, (kh, kw), axis=(1, 2))
    win = np.transpose(win, (0, 1, 2, 4, 5, 3))
    out = win.reshape(-1, kh * kw * cin) @ w.reshape(kh * kw * cin, cout)
    return out.reshape(x.shape[0], x.shape[1] - kh + 1, x.shape[2] - kw + 1, cout) + b


def numpy_forward(x, wts):
    def cb(t, name):
        t = np.maximum(numpy_conv(t, wts[name + '.c1.weight'], wts[name + '.c1.bias']), 0.0)
        return np.maximum(numpy_conv(t, wts[name + '.c2.weight'], wts[name + '.c2.bias']), 0.0)

    def pool(t):
        n, h, w, c = t.shape
        h2, w2 = h // 2, w // 2
        return t[:, :h2 * 2, :w2 * 2, :].reshape(n, h2, 2, w2, 2, c).max(axis=(2, 4))

    def up(t):
        return np.repeat(np.repeat(t, 2, axis=1), 2, axis=2)

    e1 = cb(x, 'e1'); e2 = cb(pool(e1), 'e2'); e3 = cb(pool(e2), 'e3'); b = cb(pool(e3), 'b')
    c3 = cb(np.concatenate([up(numpy_conv(b, wts['d3.weight'], wts['d3.bias'])), e3], 3), 'c3')
    c2 = cb(np.concatenate([up(numpy_conv(c3, wts['d2.weight'], wts['d2.bias'])), e2], 3), 'c2')
    c1 = cb(np.concatenate([up(numpy_conv(c2, wts['d1.weight'], wts['d1.bias'])), e1], 3), 'c1')
    return numpy_conv(c1, wts['head.weight'], wts['head.bias'], pad=0).argmax(3)


def parity_check(model, Xte, n=4):
    import hashlib
    q = quantise(model)
    blob = json.dumps(q)
    wts = {k: _decode_np(v) for k, v in q.items()}
    # The network is fully convolutional, so parity is measured at 160x160 to keep
    # the NumPy forward pass inside a few hundred MB of RAM.
    Xp = np.stack([np.array(Image.fromarray(f).resize((160, 160), Image.BILINEAR)) for f in Xte[:n]])
    x = Xp.astype(np.float32) / 255.0
    t_pred = predict(model, torch.from_numpy(Xp).permute(0, 3, 1, 2).float().div(255).to(DEV))
    n_pred = numpy_forward(x, wts)
    per_frame = []
    for i in range(n):
        same = float((t_pred[i] == n_pred[i]).mean())
        inter = np.logical_and(t_pred[i] == n_pred[i], True).sum()
        per_frame.append(round(same, 5))
    out = {'frames_checked': n,
           'identical_pixel_fraction_per_frame': per_frame,
           'mean_identical_fraction': round(float(np.mean(per_frame)), 5),
           'weights_sha256': hashlib.sha256(blob.encode()).hexdigest(),
           'weights_json_bytes': len(blob),
           'layers': len(q),
           'scale_range': [round(min(v['scale'] for v in q.values() if 'scale' in v), 6),
                           round(max(v['scale'] for v in q.values() if 'scale' in v), 6)],
           'torch_device': DEV}
    print('PARITY', json.dumps(out), flush=True)
    return out


def _decode_np(entry):
    """Decode one exported tensor. Conv weights are stored in PyTorch layout
    (out, in, kh, kw) and are transposed here to the (kh, kw, in, out) layout the
    NumPy forward pass uses."""
    if 'q' in entry:
        raw = np.frombuffer(base64.b64decode(entry['q']), dtype=np.int8)
        w = raw.astype(np.float32).reshape(entry['shape']) * np.float32(entry['scale'])
    else:
        raw = np.frombuffer(base64.b64decode(entry['f']), dtype=np.float32)
        w = raw.reshape(entry['shape'])
    if w.ndim == 4:
        w = np.transpose(w, (2, 3, 1, 0))
    return w


if __name__ == '__main__':
    main()

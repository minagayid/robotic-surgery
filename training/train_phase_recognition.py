"""Cholec80 phase recognition: extract frames and train, in one Kaggle run.

The two-stage version failed because a kernel output of 184,498 JPEGs is not
committed by Kaggle, so the frames must be built and consumed inside one session.

MODE = "keyframe": one frame per video keyframe, about every 8 s. Fast (minutes).
MODE = "dense":    one frame per second. Slow (about 2.2 h on 4 cores).

Model: small CNN per frame -> causal GRU over the window -> per-frame phase.
Splits follow the corpus owner's protocol: videos 1-32 train, 33-40 validation,
41-80 test.
"""
import collections
import io
import json
import math
import os
import random
import subprocess
import sys
import time
import zipfile
from multiprocessing import Pool

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from PIL import Image
from torch.utils.data import Dataset, DataLoader

MODE = os.environ.get("PHASE_MODE", "keyframe")
SIZE = 160
JPEG_Q = 4
SEED = 0
random.seed(SEED)
np.random.seed(SEED)
torch.manual_seed(SEED)
DEV = "cuda" if torch.cuda.is_available() else "cpu"
WORK = "/kaggle/working"
FRAMES = os.path.join(WORK, "frames")

if MODE == "keyframe":
    T, STRIDE, EPOCHS = 16, 4, 25
else:
    T, STRIDE, EPOCHS = 32, 16, 16
# A 15 GB T4 cannot hold 512 frames of 160x160 through four conv blocks at once,
# which is what the first attempt tried and died on. Cap frames per forward pass
# and accumulate gradients to keep the effective batch.
BATCH = max(1, 128 // T)
GRAD_ACC = max(1, 32 // BATCH)
LR = 3e-4

TRAIN_VIDS = ["video%02d" % i for i in range(1, 33)]
VAL_VIDS = ["video%02d" % i for i in range(33, 41)]
TEST_VIDS = ["video%02d" % i for i in range(41, 81)]

print("DEVICE", DEV, torch.cuda.get_device_name(0) if DEV == "cuda" else "",
      "torch", torch.__version__, "MODE", MODE, flush=True)


# ----------------------------------------------------------------- extraction
def find_data_dir():
    for base in ("/kaggle/input/datasets", "/kaggle/input"):
        if not os.path.isdir(base):
            continue
        for dp, dn, fn in os.walk(base):
            if sum(1 for f in fn if f.endswith(".mp4")) > 5:
                return dp
    raise SystemExit("no video directory found")


def hms_to_sec(s):
    p = s.strip().split(":")
    if len(p) != 3:
        return None
    try:
        return int(p[0]) * 3600 + int(p[1]) * 60 + float(p[2])
    except ValueError:
        return None


def parse_annotation(path):
    rows = []
    with open(path, errors="replace") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("Frame"):
                continue
            parts = line.replace("\t", " ").split(None, 1)
            if len(parts) < 2:
                continue
            t = hms_to_sec(parts[0])
            if t is None:
                continue
            rows.append((t, parts[1].strip()))
    rows.sort(key=lambda r: r[0])
    return rows


def label_at(rows, t):
    lo, hi = 0, len(rows) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if rows[mid][0] <= t:
            lo = mid
        else:
            hi = mid - 1
    return rows[lo][1]


def extract_one(job):
    vid, src, dst = job
    os.makedirs(dst, exist_ok=True)
    t0 = time.time()
    stamps = []
    if MODE == "keyframe":
        p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-skip_frame", "nokey", "-show_entries", "frame=pts_time",
                            "-of", "csv=p=0", src], capture_output=True, text=True)
        for line in p.stdout.strip().split("\n"):
            line = line.strip().rstrip(",")
            if not line:
                continue
            try:
                stamps.append(float(line))
            except ValueError:
                pass
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-skip_frame", "nokey", "-i", src,
               "-vsync", "0", "-vf", "scale=%d:%d" % (SIZE, SIZE), "-q:v", str(JPEG_Q),
               os.path.join(dst, "%06d.jpg")]
    else:
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-i", src,
               "-vf", "fps=1,scale=%d:%d" % (SIZE, SIZE), "-q:v", str(JPEG_Q),
               os.path.join(dst, "%06d.jpg")]
    subprocess.run(cmd, capture_output=True, text=True)
    n = len(os.listdir(dst))
    if MODE != "keyframe":
        stamps = [float(i) for i in range(n)]
    if len(stamps) != n:
        stamps = [float(i) for i in range(n)]
    return {"video": vid, "n": n, "seconds": round(time.time() - t0, 1), "stamps": stamps}


def build_corpus():
    data = find_data_dir()
    print("DATA_DIR", data, flush=True)
    vids = sorted(f[:-4] for f in os.listdir(data) if f.endswith(".mp4"))
    ann, phases = {}, set()
    for v in vids:
        for cand in (v + "-timestamp.txt", v + "-phase.txt", v + ".txt"):
            p = os.path.join(data, cand)
            if os.path.isfile(p):
                rows = parse_annotation(p)
                if rows:
                    ann[v] = rows
                    phases.update(r[1] for r in rows)
                break
    phase_index = {p: i for i, p in enumerate(sorted(phases))}
    print("VIDEOS", len(vids), "WITH_ANN", len(ann), "PHASES", json.dumps(phase_index),
          flush=True)
    os.makedirs(FRAMES, exist_ok=True)
    jobs = [(v, os.path.join(data, v + ".mp4"), os.path.join(FRAMES, v))
            for v in sorted(ann)]
    t0 = time.time()
    res = []
    with Pool(4) as pool:
        for i, r in enumerate(pool.imap_unordered(extract_one, jobs), 1):
            res.append(r)
            if i % 10 == 0 or i == len(jobs):
                print("EXTRACT %d/%d elapsed %.0fs frames %d"
                      % (i, len(jobs), time.time() - t0,
                         sum(x["n"] for x in res)), flush=True)
    print("EXTRACT_SECONDS", round(time.time() - t0, 1), flush=True)

    corpus = {"size": SIZE, "mode": MODE, "phase_index": phase_index, "videos": {}}
    for r in res:
        v = r["video"]
        labs = [phase_index[label_at(ann[v], t)] for t in r["stamps"]]
        corpus["videos"][v] = {"n_frames": r["n"], "labels": labs,
                               "duration_s": round(ann[v][-1][0], 1) if ann[v] else 0}
    tot = sum(v["n_frames"] for v in corpus["videos"].values())
    c = collections.Counter()
    for v in corpus["videos"].values():
        c.update(v["labels"])
    inv = {i: p for p, i in phase_index.items()}
    print("TOTAL_FRAMES", tot, "VIDEOS", len(corpus["videos"]), flush=True)
    print("HOURS_VIDEO", round(sum(v["duration_s"] for v in corpus["videos"].values()) / 3600, 2),
          flush=True)
    print("LABEL_COUNTS", json.dumps({inv[k]: n for k, n in sorted(c.items())}), flush=True)
    zero = [v for v in corpus["videos"] if corpus["videos"][v]["n_frames"] < T + 1]
    print("VIDEOS_TOO_SHORT", zero, flush=True)
    return corpus, inv


CORPUS, INV = build_corpus()
NCLS = len(CORPUS["phase_index"])
VIDS = CORPUS["videos"]


# ---------------------------------------------------------------------- data
def load_frame(vid, i):
    return Image.open(os.path.join(FRAMES, vid, "%06d.jpg" % i)).convert("RGB")


class WindowDS(Dataset):
    def __init__(self, group, train):
        self.items = []
        self.train = train
        for v in group:
            n = VIDS[v]["n_frames"]
            if n < T:
                continue
            for s in range(0, n - T + 1, STRIDE if train else T):
                self.items.append((v, s))

    def __len__(self):
        return len(self.items)

    def __getitem__(self, k):
        v, s = self.items[k]
        imgs = []
        for i in range(s, s + T):
            im = load_frame(v, i + 1)
            if self.train:
                if random.random() < 0.5:
                    im = im.transpose(Image.FLIP_LEFT_RIGHT)
                if random.random() < 0.3:
                    w, h = im.size
                    sc = random.uniform(0.85, 1.0)
                    nw, nh = int(w * sc), int(h * sc)
                    x = random.randint(0, w - nw)
                    y = random.randint(0, h - nh)
                    im = im.crop((x, y, x + nw, y + nh)).resize((SIZE, SIZE))
            a = np.asarray(im, dtype=np.float32) / 255.0
            imgs.append(a.transpose(2, 0, 1))
        return (torch.from_numpy(np.stack(imgs)),
                torch.tensor(VIDS[v]["labels"][s:s + T], dtype=torch.long))


# --------------------------------------------------------------------- model
class Encoder(nn.Module):
    def __init__(self, width=32, feat=192):
        super().__init__()
        def block(cin, cout):
            return nn.Sequential(
                nn.Conv2d(cin, cout, 3, padding=1, bias=False),
                nn.BatchNorm2d(cout), nn.ReLU(inplace=True),
                nn.Conv2d(cout, cout, 3, padding=1, bias=False),
                nn.BatchNorm2d(cout), nn.ReLU(inplace=True),
                nn.MaxPool2d(2))
        self.b1, self.b2 = block(3, width), block(width, width * 2)
        self.b3, self.b4 = block(width * 2, width * 4), block(width * 4, width * 8)
        self.out = nn.Linear(width * 8, feat)

    def forward(self, x):
        b, t = x.shape[:2]
        z = self.b4(self.b3(self.b2(self.b1(x.reshape(b * t, *x.shape[2:])))))
        z = F.adaptive_avg_pool2d(z, 1).flatten(1)
        return self.out(z).reshape(b, t, -1)


class PhaseNet(nn.Module):
    def __init__(self, ncls, feat=192, hidden=192, temporal=True):
        super().__init__()
        self.enc = Encoder(feat=feat)
        self.temporal = temporal
        if temporal:
            self.gru = nn.GRU(feat, hidden, num_layers=2, batch_first=True)
            self.head = nn.Linear(hidden, ncls)
        else:
            self.head = nn.Linear(feat, ncls)

    def forward(self, x):
        f = self.enc(x)
        if self.temporal:
            f, _ = self.gru(f)
        return self.head(f)


# ------------------------------------------------------------------- metrics
def edit_score(gt, pr):
    def squash(s):
        o = []
        for x in s:
            if not o or o[-1] != x:
                o.append(x)
        return o
    a, b = squash(gt), squash(pr)
    if not a:
        return 1.0
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1,
                         prev[j - 1] + (0 if a[i - 1] == b[j - 1] else 1))
        prev = cur
    return 1.0 - prev[len(b)] / max(len(a), len(b))


def seg_f1(gt, pr, k):
    def segs(s):
        o, st = [], 0
        for i in range(1, len(s) + 1):
            if i == len(s) or s[i] != s[st]:
                o.append((s[st], st, i - 1))
                st = i
        return o
    g, p = segs(gt), segs(pr)
    if not g:
        return 0.0
    hit, used = 0, set()
    for lab, gs, ge in g:
        for idx, (plab, ps, pe) in enumerate(p):
            if idx in used or plab != lab:
                continue
            if not (ge < ps - k or pe < gs - k):
                used.add(idx)
                hit += 1
                break
    prec, rec = hit / max(len(p), 1), hit / max(len(g), 1)
    return 0.0 if prec + rec == 0 else 2 * prec * rec / (prec + rec)


def predict_video(model, vid):
    n = VIDS[vid]["n_frames"]
    if not hasattr(model, "enc"):
        # constant-prediction baseline
        return [int(model.k)] * n
    model.eval()
    preds, h = [], None
    with torch.no_grad():
        for s in range(0, n, 64):
            e = min(s + 64, n)
            imgs = []
            for i in range(s, e):
                a = np.asarray(load_frame(vid, i + 1), dtype=np.float32) / 255.0
                imgs.append(a.transpose(2, 0, 1))
            x = torch.from_numpy(np.stack(imgs)).unsqueeze(0).to(DEV)
            with torch.amp.autocast("cuda"):
                f = model.enc(x)
                if getattr(model, "temporal", False):
                    o, h = model.gru(f, h)
                    logits = model.head(o)
                else:
                    logits = model.head(f)
            preds.extend(logits[0].argmax(-1).cpu().tolist())
    return preds


def evaluate(model, group, tag):
    gt_all, pr_all, per_video = [], [], []
    for v in group:
        gt = VIDS[v]["labels"]
        pr = predict_video(model, v)
        gt_all.extend(gt)
        pr_all.extend(pr)
        per_video.append((v, gt, pr))
    gt, pr = np.array(gt_all), np.array(pr_all)
    f1s, ious = [], []
    for k in range(NCLS):
        tp = int(((pr == k) & (gt == k)).sum())
        fp = int(((pr == k) & (gt != k)).sum())
        fn = int(((pr != k) & (gt == k)).sum())
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1s.append(0.0 if prec + rec == 0 else 2 * prec * rec / (prec + rec))
        ious.append(tp / (tp + fp + fn) if tp + fp + fn else float("nan"))
    res = {"tag": tag, "videos": len(group), "frames": int(gt.size),
           "frame_acc": round(float((gt == pr).mean()), 4),
           "macro_f1": round(float(np.mean(f1s)), 4),
           "per_phase_f1": {INV[k]: round(f1s[k], 4) for k in range(NCLS)},
           "per_phase_iou": {INV[k]: (None if math.isnan(ious[k]) else round(ious[k], 4))
                             for k in range(NCLS)}}
    for k in (10, 25, 50):
        res["seg_f1_%d" % k] = round(float(np.mean([seg_f1(g, p, k) for _, g, p in per_video])), 4)
    res["edit"] = round(float(np.mean([edit_score(g, p) for _, g, p in per_video])), 4)
    print("RES", json.dumps(res), flush=True)
    return res


def class_weights(group, cap=20.0):
    c = collections.Counter()
    for v in group:
        c.update(VIDS[v]["labels"])
    tot = sum(c.values())
    w = torch.tensor([tot / (NCLS * max(c.get(k, 1), 1)) for k in range(NCLS)])
    w = w / w.mean()
    return w.clamp(max=cap).to(DEV)


def main():
    tr_v = [v for v in TRAIN_VIDS if v in VIDS]
    va_v = [v for v in VAL_VIDS if v in VIDS]
    te_v = [v for v in TEST_VIDS if v in VIDS]
    tr = WindowDS(tr_v, True)
    print("SPLIT train %d val %d test %d windows %d"
          % (len(tr_v), len(va_v), len(te_v), len(tr)), flush=True)
    dl_tr = DataLoader(tr, batch_size=BATCH, shuffle=True, num_workers=3,
                       drop_last=True, persistent_workers=True)

    results = {}

    c = collections.Counter()
    for v in tr_v:
        c.update(VIDS[v]["labels"])
    maj = c.most_common(1)[0][0]
    print("MAJORITY", INV[maj], c.most_common(), flush=True)

    class Maj(nn.Module):
        def __init__(self):
            super().__init__()
            self.k = maj

        def forward(self, x):
            b, t = x.shape[:2]
            o = torch.zeros(b, t, NCLS, device=x.device)
            o[..., self.k] = 1.0
            return o

    results["majority"] = evaluate(Maj(), te_v, "majority")

    model = PhaseNet(NCLS, temporal=True).to(DEV)
    print("PARAMS", sum(p.numel() for p in model.parameters()), flush=True)
    w = class_weights(tr_v)
    opt = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=EPOCHS)
    scaler = torch.amp.GradScaler("cuda")
    print("BATCH", BATCH, "GRAD_ACC", GRAD_ACC, flush=True)
    best, best_ep = -1.0, 0
    t0 = time.time()
    for ep in range(EPOCHS):
        model.train()
        tot, nb = 0.0, 0
        opt.zero_grad(set_to_none=True)
        for i, (x, y) in enumerate(dl_tr):
            x, y = x.to(DEV, non_blocking=True), y.to(DEV, non_blocking=True)
            with torch.amp.autocast("cuda"):
                loss = F.cross_entropy(model(x).reshape(-1, NCLS), y.reshape(-1), weight=w)
            scaler.scale(loss / GRAD_ACC).backward()
            if (i + 1) % GRAD_ACC == 0:
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
                scaler.step(opt)
                scaler.update()
                opt.zero_grad(set_to_none=True)
            tot += float(loss.detach())
            nb += 1
        sched.step()
        model.eval()
        corr = totn = 0
        with torch.no_grad():
            for v in va_v:
                gt = VIDS[v]["labels"]
                pr = predict_video(model, v)
                corr += sum(int(a == b) for a, b in zip(gt, pr))
                totn += len(gt)
        vacc = corr / max(totn, 1)
        print("EPOCH %d loss %.4f val_acc %.4f elapsed %.0fs"
              % (ep + 1, tot / max(nb, 1), vacc, time.time() - t0), flush=True)
        if vacc > best:
            best, best_ep = vacc, ep + 1
            torch.save(model.state_dict(), os.path.join(WORK, "phase_net.pt"))
    print("BEST_VAL", round(best, 4), "EPOCH", best_ep,
          "TRAIN_SECONDS", round(time.time() - t0, 1), flush=True)

    model.load_state_dict(torch.load(os.path.join(WORK, "phase_net.pt")))
    results["temporal"] = evaluate(model, te_v, "temporal")

    nt = PhaseNet(NCLS, temporal=False).to(DEV)
    opt = torch.optim.AdamW(nt.parameters(), lr=LR, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=EPOCHS)
    scaler = torch.amp.GradScaler("cuda")
    t0 = time.time()
    for ep in range(EPOCHS):
        nt.train()
        tot, nb = 0.0, 0
        opt.zero_grad(set_to_none=True)
        for i, (x, y) in enumerate(dl_tr):
            x, y = x.to(DEV, non_blocking=True), y.to(DEV, non_blocking=True)
            with torch.amp.autocast("cuda"):
                loss = F.cross_entropy(nt(x).reshape(-1, NCLS), y.reshape(-1), weight=w)
            scaler.scale(loss / GRAD_ACC).backward()
            if (i + 1) % GRAD_ACC == 0:
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(nt.parameters(), 5.0)
                scaler.step(opt)
                scaler.update()
                opt.zero_grad(set_to_none=True)
            tot += float(loss.detach())
            nb += 1
        sched.step()
        if (ep + 1) % 5 == 0:
            print("NOTEMPORAL epoch %d loss %.4f elapsed %.0fs"
                  % (ep + 1, tot / max(nb, 1), time.time() - t0), flush=True)
    results["no_temporal"] = evaluate(nt, te_v, "no_temporal")

    out = {"mode": MODE, "results": results,
           "params": sum(p.numel() for p in model.parameters()),
           "phases": INV, "T": T, "stride": STRIDE, "epochs": EPOCHS,
           "train_videos": len(tr_v), "val_videos": len(va_v), "test_videos": len(te_v),
           "total_frames": sum(v["n_frames"] for v in VIDS.values()),
           "hours_video": round(sum(v["duration_s"] for v in VIDS.values()) / 3600, 2),
           "best_val_acc": round(best, 4), "best_epoch": best_ep}
    json.dump(out, open(os.path.join(WORK, "results.json"), "w"), indent=2)
    print("RESULTS_JSON", json.dumps(out)[:2000], flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()

"""Stage 1: Cholec80 -> 1 fps frame corpus with per-frame phase labels.

Input : /kaggle/input/datasets/thuvu04/cholec80/{videoXX.mp4, videoXX-timestamp.txt}
        annotation rows are "<HH:MM:SS.ss>\t<PhaseName>" at 25 fps.
Output: /kaggle/working/frames/videoXX/%06d.jpg  (frame i sits at t = i-1 s)
        /kaggle/working/corpus.json              labels + phase vocabulary
        /kaggle/working/extract_log.json         timings and counts
"""
import collections
import json
import os
import subprocess
import time
from multiprocessing import Pool

FPS = 1
SIZE = 160
JPEG_Q = 4
OUT = "/kaggle/working"
FRAMES = os.path.join(OUT, "frames")


def find_data_dir():
    for base in ("/kaggle/input/datasets", "/kaggle/input"):
        if not os.path.isdir(base):
            continue
        for dp, dn, fn in os.walk(base):
            if sum(1 for f in fn if f.endswith(".mp4")) > 5:
                return dp
    raise SystemExit("no video directory found")


def hms_to_sec(s):
    parts = s.strip().split(":")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        return None


def parse_annotation(path):
    """-> list of (t_seconds, phase_name), ascending."""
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


def labels_at(rows, nframes):
    """Phase id for each extracted frame i (1-based) at t = i-1 seconds."""
    labels = []
    j = 0
    for i in range(nframes):
        t = float(i)
        while j + 1 < len(rows) and rows[j + 1][0] <= t:
            j += 1
        labels.append(rows[j][1])
    return labels


def extract_one(job):
    vid, src, dst = job
    os.makedirs(dst, exist_ok=True)
    t0 = time.time()
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-i", src,
           "-vf", "fps=%d,scale=%d:%d" % (FPS, SIZE, SIZE),
           "-q:v", str(JPEG_Q), os.path.join(dst, "%06d.jpg")]
    p = subprocess.run(cmd, capture_output=True, text=True)
    n = len(os.listdir(dst))
    return {"video": vid, "frames": n, "seconds": round(time.time() - t0, 1),
            "rc": p.returncode, "err": p.stderr[-300:]}


def main():
    data = find_data_dir()
    print("DATA_DIR", data, flush=True)
    vids = sorted(f[:-4] for f in os.listdir(data) if f.endswith(".mp4"))
    print("VIDEOS", len(vids), flush=True)

    ann = {}
    phase_names = set()
    for v in vids:
        for cand in (v + "-timestamp.txt", v + ".txt"):
            p = os.path.join(data, cand)
            if os.path.isfile(p):
                rows = parse_annotation(p)
                if rows:
                    ann[v] = rows
                    phase_names.update(r[1] for r in rows)
                break
    print("VIDEOS_WITH_ANNOTATION", len(ann), flush=True)
    phase_index = {p: i for i, p in enumerate(sorted(phase_names))}
    print("PHASES", json.dumps(phase_index), flush=True)
    print("N_PHASES", len(phase_index), flush=True)

    os.makedirs(FRAMES, exist_ok=True)
    jobs = [(v, os.path.join(data, v + ".mp4"), os.path.join(FRAMES, v))
            for v in sorted(ann)]
    t0 = time.time()
    log = []
    with Pool(4) as pool:
        for i, r in enumerate(pool.imap_unordered(extract_one, jobs), 1):
            log.append(r)
            el = time.time() - t0
            print("PROGRESS %d/%d elapsed %.0fs frames_total %d last %s %ss" % (
                i, len(jobs), el, sum(x["frames"] for x in log),
                r["video"], r["seconds"]), flush=True)

    corpus = {"fps": FPS, "size": SIZE, "phase_index": phase_index, "videos": {}}
    for v in sorted(ann):
        d = os.path.join(FRAMES, v)
        n = len(os.listdir(d)) if os.path.isdir(d) else 0
        labs = labels_at(ann[v], n)
        corpus["videos"][v] = {
            "n_frames": n,
            "labels": [phase_index[x] for x in labs],
            "duration_s": round(ann[v][-1][0], 1) if ann[v] else 0,
        }
    with open(os.path.join(OUT, "corpus.json"), "w") as f:
        json.dump(corpus, f)
    with open(os.path.join(OUT, "extract_log.json"), "w") as f:
        json.dump({"log": log, "phases": phase_index,
                   "total_seconds": round(time.time() - t0, 1)}, f)

    tot = sum(v["n_frames"] for v in corpus["videos"].values())
    c = collections.Counter()
    for v in corpus["videos"].values():
        c.update(v["labels"])
    inv = {i: p for p, i in phase_index.items()}
    print("TOTAL_FRAMES", tot, "VIDEOS", len(corpus["videos"]), flush=True)
    print("LABEL_COUNTS", json.dumps({inv[k]: n for k, n in sorted(c.items())}),
          flush=True)
    print("HOURS_VIDEO", round(sum(v["duration_s"] for v in corpus["videos"].values()) / 3600, 1),
          flush=True)
    print("FRAMES_SIZE", subprocess.run(["du", "-sh", FRAMES], capture_output=True,
                                        text=True).stdout.strip(), flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()

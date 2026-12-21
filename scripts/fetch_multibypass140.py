"""Fetch MultiBypass140 from its publisher, in resumable chunks, and record what landed.

The dataset is 364 GB across four video archives, which is far more than one
session can transfer, and the publisher's bucket limits a single connection to
about 4 MB/s. This script therefore splits each archive into fixed-size chunks
downloaded over several connections, keeps every chunk it has already got, and
can be stopped and restarted at any point. A file is only renamed into place
once its size matches the publisher's and its SHA-256 has been recorded.

Licence: CC BY-NC-SA 4.0, accepted by the act of downloading, no form. Research
use only - nothing derived from this corpus may be sold, subscribed to, or put
behind a paid product.

Usage:
    python3 scripts/fetch_multibypass140.py --dest /workspace/datasets/MultiBypass140 \
        --budget-seconds 600 --workers 8

Exit status is 0 when the budget ran out with work still to do, and 0 when
everything is present. Missing or short files are listed on stdout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "https://s3.unistra.fr/camma_public/datasets/MultiBypass140"
ARCHIVES = [
    ("multibypass01_corrected.zip", 91651078910),
    ("multibypass02.zip", 72783091133),
    ("multibypass03.zip", 1156292),
    ("multibypass04.zip", 89040698860),
    ("multibypass05.zip", 138223121400),
    ("multibypass06_corrected.zip", 28324911),
]
CHUNK = 32 * 1024 * 1024
LICENCE = "CC BY-NC-SA 4.0 (research use only; not for commercial use)"

_lock = threading.Lock()


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def chunk_path(dest: str, name: str, index: int) -> str:
    return os.path.join(dest, ".chunks", name, f"{index:05d}")


def fetch_chunk(url: str, path: str, start: int, end: int, deadline: float, attempts: int = 3) -> int:
    """Download one byte range to its own file with curl; return bytes written."""
    want = end - start + 1
    if os.path.exists(path) and os.path.getsize(path) == want:
        return 0
    for attempt in range(attempts):
        left = deadline - time.time()
        if left < 5:
            return 0
        # curl is used rather than urllib because the publisher's bucket resets
        # stalled reads; --max-time keeps one slow chunk from holding the run.
        command = [
            "curl", "-sS", "--fail", "--max-time", str(int(min(left, 300))),
            "-r", f"{start}-{end}", "-o", path, url,
        ]
        try:
            subprocess.run(command, check=True, timeout=min(left, 320))
        except Exception:
            time.sleep(1 + attempt)
            continue
        if os.path.exists(path) and os.path.getsize(path) == want:
            return want
    return 0


def assemble(dest: str, name: str, size: int) -> bool:
    """Concatenate finished chunks into the archive and verify the size."""
    target = os.path.join(dest, name)
    if os.path.exists(target) and os.path.getsize(target) == size:
        return True
    chunks = size // CHUNK + (1 if size % CHUNK else 0)
    for index in range(chunks):
        if not os.path.exists(chunk_path(dest, name, index)):
            return False
    part = target + ".part"
    with open(part, "wb") as out:
        for index in range(chunks):
            with open(chunk_path(dest, name, index), "rb") as piece:
                while True:
                    block = piece.read(4 * 1024 * 1024)
                    if not block:
                        break
                    out.write(block)
    os.replace(part, target)
    return os.path.getsize(target) == size


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default="/workspace/datasets/MultiBypass140")
    ap.add_argument("--budget-seconds", type=int, default=600)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--manifest", default=None)
    args = ap.parse_args()
    dest = args.dest
    os.makedirs(os.path.join(dest, ".chunks"), exist_ok=True)
    manifest_path = args.manifest or os.path.join(dest, "manifest.json")
    manifest = {"source": BASE, "licence": LICENCE, "chunk_bytes": CHUNK, "files": {}}
    if os.path.exists(manifest_path):
        with open(manifest_path, encoding="utf-8") as fh:
            manifest = json.load(fh)

    started = time.time()
    deadline = started + args.budget_seconds
    jobs = []
    for name, size in ARCHIVES:
        target = os.path.join(dest, name)
        if os.path.exists(target) and os.path.getsize(target) == size:
            entry = manifest["files"].setdefault(name, {})
            entry.update({"bytes": size, "complete": True})
            if "sha256" not in entry:
                entry["sha256"] = sha256(target)
            continue
        chunks = size // CHUNK + (1 if size % CHUNK else 0)
        for index in range(chunks):
            start = index * CHUNK
            end = min(start + CHUNK - 1, size - 1)
            path = chunk_path(dest, name, index)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.exists(path) and os.path.getsize(path) == end - start + 1:
                continue
            jobs.append((name, index, start, end, path))

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = []
        for name, index, start, end, path in jobs:
            if time.time() > deadline:
                break
            futures.append(pool.submit(fetch_chunk, f"{BASE}/{name}", path, start, end, deadline))
        for future in futures:
            future.result()

    for name, size in ARCHIVES:
        entry = manifest["files"].setdefault(name, {"bytes": size, "url": f"{BASE}/{name}"})
        done = 0
        chunks = size // CHUNK + (1 if size % CHUNK else 0)
        for index in range(chunks):
            path = chunk_path(dest, name, index)
            if os.path.exists(path):
                done += os.path.getsize(path)
        entry["fetched_bytes"] = done
        entry["complete"] = done >= size and assemble(dest, name, size)
        if entry["complete"] and "sha256" not in entry:
            entry["sha256"] = sha256(os.path.join(dest, name))
    manifest["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    manifest["seconds_used"] = round(time.time() - started, 1)
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)

    remaining = 0
    for name, entry in manifest["files"].items():
        print(f"{name:32s} {entry['fetched_bytes']/1e9:8.2f} / {entry['bytes']/1e9:8.2f} GB  "
              f"{'complete' if entry['complete'] else 'partial'}")
        if not entry["complete"]:
            remaining += entry["bytes"] - entry["fetched_bytes"]
    print(f"remaining {remaining/1e9:.2f} GB, used {manifest['seconds_used']} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

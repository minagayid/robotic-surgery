"""Discover and load the procedure packs shipped with the system."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from .model import ProcedurePack, load_pack

PACK_DIR = Path(__file__).parent / "packs"


def pack_paths() -> list[Path]:
    return sorted(PACK_DIR.glob("*.json"))


@lru_cache(maxsize=256)
def _summary(path: Path, fingerprint: tuple[int, ...]) -> dict[str, Any]:
    """Cache directory metadata only. Loading a pack always reads the source."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "procedure_id": data["procedure_id"],
        "name": data["name"],
        "specialty": data["specialty"],
        "species": data.get("species", "human"),
        "phases": len(data["phases"]),
        "steps": sum(len(phase["steps"]) for phase in data["phases"]),
        "autonomy_ceiling": data.get("autonomy_ceiling", "S2"),
        "file": path.name,
    }


def available_procedures(
    *, specialty: str | None = None, species: str | None = None
) -> list[dict[str, Any]]:
    """List metadata in filename order, optionally filtering by exact category."""
    out: list[dict[str, Any]] = []
    for path in pack_paths():
        stat = path.stat()
        stamp = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        row = _summary(path, stamp)
        if specialty is not None and row["specialty"] != specialty:
            continue
        if species is not None and row["species"] != species:
            continue
        out.append(row.copy())
    return out


def load_procedure(procedure_id: str) -> ProcedurePack:
    for path in pack_paths():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("procedure_id") == procedure_id:
            return load_pack(data)
    raise KeyError(f"unknown procedure: {procedure_id}")

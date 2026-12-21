"""Journal boundary for the surgical layer.

The existing :class:`robotic_surgery.events.EventJournal` writes a hash-chained
JSONL file. The engine only needs ``append``; the protocol here keeps the engine
testable with an in-memory journal and lets the console stream the same records.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from ..events import EventJournal


class JournalWriter(Protocol):
    def append(self, payload: dict[str, Any]) -> object:  # pragma: no cover - protocol
        ...

    def verify(self) -> bool:  # pragma: no cover - protocol
        ...


class FileJournal:
    """Thin adapter over the hash-chained journal with a case identifier."""

    def __init__(self, path: str | Path, case_id: str) -> None:
        self.case_id = case_id
        self._journal = EventJournal(path)

    @property
    def path(self) -> Path:
        return self._journal.path

    def append(self, payload: dict[str, Any]) -> str:
        return self._journal.append({"case_id": self.case_id, **payload})

    def verify(self) -> bool:
        return self._journal.verify()

    def replay(self) -> list[dict[str, Any]]:
        return self._journal.replay()


class MemoryJournal:
    """Deterministic in-memory journal for tests and dry runs."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def append(self, payload: dict[str, Any]) -> int:
        self.records.append(dict(payload))
        return len(self.records)

    def verify(self) -> bool:
        return True

    def replay(self) -> list[dict[str, Any]]:
        return list(self.records)

    def types(self) -> list[str]:
        return [str(record.get("type", "")) for record in self.records]

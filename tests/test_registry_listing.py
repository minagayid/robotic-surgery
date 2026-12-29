"""Metadata-only regression tests. No devices or model execution."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from robotic_surgery.surgical.procedure import registry


class CatalogTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        directory = patch.object(registry, "PACK_DIR", self.root)
        directory.start()
        self.addCleanup(directory.stop)
        self.addCleanup(registry._summary.cache_clear)
        self.write("b", "second")
        self.write("a", "first", species="example")

    def write(self, key, category, **fields):
        data = dict(procedure_id=key, name=key, specialty=category, phases=[], **fields)
        (self.root / f"{key}.json").write_text(json.dumps(data), encoding="utf-8")

    def test_order_and_filters(self):
        rows = registry.available_procedures()
        self.assertEqual([r["file"] for r in rows], ["a.json", "b.json"])
        self.assertEqual(registry.available_procedures(species="human"), rows[1:])
        self.assertEqual(registry.available_procedures(specialty="first"), rows[:1])
        self.assertFalse(registry.available_procedures(specialty="first", species="human"))

    def test_repeated_calls(self):
        registry.available_procedures()[0]["name"] = "mutated"
        with patch.object(Path, "read_text", side_effect=AssertionError("reread")):
            self.assertEqual(registry.available_procedures()[0]["name"], "a")

    def test_directory_changes(self):
        registry.available_procedures()
        self.write("b", "renamed")
        (self.root / "a.json").unlink()
        self.write("c", "new")
        self.assertEqual([r["specialty"] for r in registry.available_procedures()],
                         ["renamed", "new"])

    def test_invalid_replacement(self):
        registry.available_procedures()
        (self.root / "a.json").write_text("{", encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            registry.available_procedures()

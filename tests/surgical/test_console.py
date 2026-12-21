"""Console HTTP API."""

from __future__ import annotations

import json
import threading
import time
import unittest
import urllib.request

from robotic_surgery.surgical.console import ConsoleServer


class ConsoleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = ConsoleServer(port=8871)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        for _ in range(40):
            try:
                urllib.request.urlopen("http://127.0.0.1:8871/api/state", timeout=0.5)
                break
            except Exception:
                time.sleep(0.05)

    def tearDown(self) -> None:
        self.server.shutdown()

    def test_page_and_state(self) -> None:
        page = urllib.request.urlopen("http://127.0.0.1:8871/", timeout=2).read().decode("utf-8")
        self.assertIn("Robotic surgery console", page)
        self.assertIn("/api/state", page)
        state = json.loads(urllib.request.urlopen("http://127.0.0.1:8871/api/state", timeout=2).read())
        self.assertIn("procedures", state)
        self.assertEqual(len(state["procedures"]), 8)

    def test_run_and_estop(self) -> None:
        request = urllib.request.Request(
            "http://127.0.0.1:8871/api/run",
            data=json.dumps({"procedure_id": "dental_implant"}).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        started = json.loads(urllib.request.urlopen(request, timeout=5).read())
        self.assertTrue(started["started"])
        time.sleep(1.0)
        state = json.loads(urllib.request.urlopen("http://127.0.0.1:8871/api/state", timeout=2).read())
        self.assertEqual(state["procedure"], "dental_implant")
        self.assertTrue(state["path"])
        estop = urllib.request.Request("http://127.0.0.1:8871/api/estop", data=b"", method="POST")
        self.assertEqual(urllib.request.urlopen(estop, timeout=2).status, 200)

    def test_unknown_route(self) -> None:
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen("http://127.0.0.1:8871/nope", timeout=2)


if __name__ == "__main__":
    unittest.main()

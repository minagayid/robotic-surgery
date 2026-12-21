"""PNG rendering of the case scene."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from robotic_surgery.surgical.render import Canvas, render_case, render_path
from robotic_surgery.surgical.session import SurgicalSession


class CanvasTests(unittest.TestCase):
    def test_png_header_and_dimensions(self) -> None:
        canvas = Canvas(32, 16)
        canvas.rect(0, 0, 8, 8, (255, 0, 0))
        data = canvas.png()
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        width, height = struct.unpack(">II", data[16:24])
        self.assertEqual((width, height), (32, 16))

    def test_clipping_keeps_drawing_inside_the_panel(self) -> None:
        canvas = Canvas(20, 20)
        canvas.line(-10, 5, 40, 5, (255, 255, 255), 1, clip=(5, 0, 15, 20))
        lit = sum(1 for index in range(0, len(canvas.pixels), 3) if canvas.pixels[index] == 255 and canvas.pixels[index + 1] == 255)
        self.assertEqual(lit, 10)


class CaseRenderTests(unittest.TestCase):
    def test_case_scene_renders(self) -> None:
        session = SurgicalSession.start("dental_implant", memory_journal=True)
        session.run()
        with tempfile.TemporaryDirectory() as directory:
            path = render_case(session, Path(directory) / "case.png", width=320, height=220)
            data = path.read_bytes()
            self.assertTrue(data.startswith(b"\x89PNG"))
            self.assertGreater(len(data), 1000)

    def test_bare_path_renders(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = render_path([(0.0, 0.0), (0.01, 0.01), (0.02, 0.0)], Path(directory) / "path.png")
            self.assertTrue(path.read_bytes().startswith(b"\x89PNG"))


if __name__ == "__main__":
    unittest.main()

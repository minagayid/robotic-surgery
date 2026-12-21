"""Wire protocol and the serial backend over a loopback link."""

from __future__ import annotations

import unittest

from robotic_surgery.surgical.hal import (
    FrameCodec,
    LoopbackLink,
    SerialBackend,
    crc16_ccitt,
)
from robotic_surgery.surgical.supervisor import CommandDecision


class CodecTests(unittest.TestCase):
    def test_crc_known_vector(self) -> None:
        self.assertEqual(crc16_ccitt(b"123456789"), 0x29B1)

    def test_command_round_trip(self) -> None:
        codec = FrameCodec()
        joints = (0.1, -0.2, 0.21, 0.3, -0.4, 0.5, 0.6)
        raw = codec.encode_command(1, joints, 0.02, 6.0)
        decoded = codec.decode_command(codec.decode(raw))
        self.assertEqual(len(decoded[0]), 7)
        for a, b in zip(decoded[0], joints):
            self.assertAlmostEqual(a, b, places=9)
        self.assertAlmostEqual(decoded[1], 0.02, places=9)

    def test_corrupted_frame_is_rejected(self) -> None:
        codec = FrameCodec()
        raw = bytearray(codec.encode_command(1, (0.0,) * 7, 0.01, 1.0))
        raw[-3] ^= 0xFF
        with self.assertRaises(ValueError):
            codec.decode(bytes(raw))

    def test_replayed_frame_is_rejected(self) -> None:
        codec = FrameCodec()
        raw = codec.encode_command(1, (0.0,) * 7, 0.01, 1.0)
        codec.decode(raw)
        with self.assertRaises(ValueError):
            codec.decode(raw)

    def test_bad_magic_is_rejected(self) -> None:
        codec = FrameCodec()
        with self.assertRaises(ValueError):
            codec.decode(b"\x00\x00" + b"\x00" * 20)


class SerialBackendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.link = LoopbackLink()
        self.backend = SerialBackend(self.link)
        self.backend.connect()

    def test_command_is_transmitted_and_echoed(self) -> None:
        decision = CommandDecision("approved", (), 1, 0, (0.0, 0.0, 0.2, 0.0, 0.0, 0.0, 0.6), (0.2, 0.0, 0.0))
        record = self.backend.send(decision, duration_s=0.01)
        self.assertEqual(record.status, "transmitted")
        self.assertEqual(len(record.joints), 7)

    def test_rejected_command_is_never_transmitted(self) -> None:
        decision = CommandDecision("rejected", ("nope",), 1, 0, (0.0,) * 7, None)
        with self.assertRaises(ValueError):
            self.backend.send(decision, duration_s=0.01)
        self.assertEqual(self.link.pending(), 0)

    def test_estop_and_reset_frames(self) -> None:
        self.backend.emergency_stop()
        self.assertTrue(self.backend.reset("surgeon-1"))
        self.assertGreater(self.link.pending(), 0)
        self.assertFalse(self.backend.reset(""))


if __name__ == "__main__":
    unittest.main()

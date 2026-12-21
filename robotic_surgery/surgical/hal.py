"""Hardware abstraction and the wire protocol for a real patient-side arm.

Three pieces:

* :class:`RobotBackend` - the interface the runtime talks to.
* :class:`SimBackend` - the simulated patient side, used by every test and demo.
* :class:`FrameCodec` and :class:`SerialBackend` - a framed, CRC-protected
  protocol with sequence numbers, so a real controller can be driven by the same
  command path. The codec is verified against a loopback link in the tests. The
  serial backend has never been run against real hardware; see
  ``docs/system/HARDWARE.md`` for what must be established before it is.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Protocol, Sequence

from .linalg import Vec3
from .patient import ExecutionRecord, SimulatedPatientSide
from .supervisor import CommandDecision, SystemState

MAGIC = b"\xaa\x55"
TYPE_COMMAND = 0x01
TYPE_STATE = 0x02
TYPE_ESTOP = 0x03
TYPE_RESET = 0x04


def crc16_ccitt(data: bytes, polynomial: int = 0x1021, initial: int = 0xFFFF) -> int:
    crc = initial
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ polynomial) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


@dataclass(frozen=True)
class Frame:
    frame_type: int
    sequence: int
    payload: bytes

    def encode(self) -> bytes:
        body = struct.pack(">BHI", self.frame_type, self.sequence & 0xFFFF, len(self.payload)) + self.payload
        return MAGIC + body + struct.pack(">H", crc16_ccitt(body))


class FrameCodec:
    """Encodes and decodes the wire frames; rejects corrupt or replayed frames."""

    def __init__(self) -> None:
        self._last_sequence: dict[int, int] = {}

    def encode_command(self, sequence: int, joints: Sequence[float], duration_s: float, force_limit_n: float) -> bytes:
        if len(joints) != 7:
            raise ValueError("command frames carry seven joints")
        payload = struct.pack(">7ddd", *[float(value) for value in joints], float(duration_s), float(force_limit_n))
        return Frame(TYPE_COMMAND, sequence, payload).encode()

    def encode_estop(self, sequence: int) -> bytes:
        return Frame(TYPE_ESTOP, sequence, b"").encode()

    def encode_reset(self, sequence: int, operator_id: str) -> bytes:
        return Frame(TYPE_RESET, sequence, operator_id.encode("utf-8")[:64]).encode()

    def decode(self, raw: bytes) -> Frame:
        if len(raw) < 9 or raw[:2] != MAGIC:
            raise ValueError("bad frame magic")
        frame_type, sequence, length = struct.unpack(">BHI", raw[2:9])
        end = 9 + length
        if len(raw) != end + 2:
            raise ValueError("frame length mismatch")
        body = raw[2:end]
        (stored_crc,) = struct.unpack(">H", raw[end:])
        if crc16_ccitt(body) != stored_crc:
            raise ValueError("frame CRC mismatch")
        if sequence <= self._last_sequence.get(frame_type, -1):
            raise ValueError("replayed or out-of-order frame")
        self._last_sequence[frame_type] = sequence
        return Frame(frame_type, sequence, raw[9:end])

    @staticmethod
    def decode_command(frame: Frame) -> tuple[tuple[float, ...], float, float]:
        if frame.frame_type != TYPE_COMMAND:
            raise ValueError("not a command frame")
        if len(frame.payload) != 9 * 8:
            raise ValueError("malformed command payload")
        values = struct.unpack(">7ddd", frame.payload)
        return tuple(values[:7]), float(values[7]), float(values[8])


class RobotBackend(Protocol):
    def connect(self) -> None: ...  # pragma: no cover - protocol

    def close(self) -> None: ...  # pragma: no cover - protocol

    def state(self) -> SystemState: ...  # pragma: no cover - protocol

    def send(self, decision: CommandDecision, *, duration_s: float, energy_w: float = 0.0, rpm: float = 0.0) -> ExecutionRecord: ...  # pragma: no cover - protocol

    def emergency_stop(self) -> None: ...  # pragma: no cover - protocol

    def reset(self, operator_id: str) -> bool: ...  # pragma: no cover - protocol


@dataclass
class SimBackend:
    """Backend adapter over the simulated patient side."""

    patient: SimulatedPatientSide
    connected: bool = False

    def connect(self) -> None:
        self.connected = True

    def close(self) -> None:
        self.connected = False

    def state(self) -> SystemState:
        if not self.connected:
            raise RuntimeError("backend is not connected")
        return self.patient.state()

    def send(self, decision: CommandDecision, *, duration_s: float, energy_w: float = 0.0, rpm: float = 0.0) -> ExecutionRecord:
        if not self.connected:
            raise RuntimeError("backend is not connected")
        return self.patient.execute(decision, duration_s=duration_s, energy_w=energy_w, rpm=rpm)

    def emergency_stop(self) -> None:
        self.patient.trigger_estop()

    def reset(self, operator_id: str) -> bool:
        if not operator_id:
            return False
        self.patient.clear_estop()
        return True


class LoopbackLink:
    """In-memory byte link used to test the codec and the serial backend."""

    def __init__(self) -> None:
        self.buffer = bytearray()

    def write(self, data: bytes) -> int:
        self.buffer.extend(data)
        return len(data)

    def read(self, size: int) -> bytes:
        chunk = bytes(self.buffer[:size])
        del self.buffer[:size]
        return chunk

    def pending(self) -> int:
        return len(self.buffer)


@dataclass
class SerialBackend:
    """Framed serial backend. Loopback-verified; not hardware-verified."""

    link: object
    codec: FrameCodec = field(default_factory=FrameCodec)
    sequence: int = 0
    connected: bool = False

    def connect(self) -> None:
        self.connected = True

    def close(self) -> None:
        self.connected = False

    def _next_sequence(self) -> int:
        self.sequence += 1
        return self.sequence

    def send(self, decision: CommandDecision, *, duration_s: float, energy_w: float = 0.0, rpm: float = 0.0) -> ExecutionRecord:
        if not self.connected:
            raise RuntimeError("serial backend is not connected")
        if not decision.allowed:
            raise ValueError("refusing to transmit a rejected command")
        raw = self.codec.encode_command(self._next_sequence(), decision.effective_joints, duration_s, 0.0)
        self.link.write(raw)  # type: ignore[attr-defined]
        echoed = self.link.read(len(raw))  # type: ignore[attr-defined]
        frame = self.codec.decode(echoed)
        joints, _, _ = self.codec.decode_command(frame)
        tip = decision.effective_tip or (0.0, 0.0, 0.0)
        return ExecutionRecord(decision.sequence, joints, tip, 0.0, energy_w * duration_s, rpm, "transmitted")

    def emergency_stop(self) -> None:
        self.link.write(self.codec.encode_estop(self._next_sequence()))  # type: ignore[attr-defined]

    def reset(self, operator_id: str) -> bool:
        if not operator_id:
            return False
        self.link.write(self.codec.encode_reset(self._next_sequence(), operator_id))  # type: ignore[attr-defined]
        return True


def tip_distance(a: Vec3, b: Vec3) -> float:
    return math_dist(a, b)


def math_dist(a: Vec3, b: Vec3) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5

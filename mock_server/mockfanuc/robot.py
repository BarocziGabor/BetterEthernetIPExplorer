"""Tiny model of the TP handshake program running on the controller."""
import logging
import struct
from collections.abc import Sequence
from typing import Any

from .cip import clamp16
from .constants import CMD_FMT, SCALES, STATUS_FMT

log = logging.getLogger("mockfanuc")

CMD_FIELDS = ("seq", "X", "Y", "Z", "W", "P", "R", "flags")
STATUS_FIELDS = ("ack_seq", "status", "X", "Y", "Z", "W", "P", "R")
STATUS_NAMES = {0: "done", 1: "busy", 2: "rejected", 3: "aborted"}
_SCALE = (1, 10, 10, 10, 100, 100, 100, 1)     # counts per unit, per field of CMD_FMT
_STATUS_SCALE = (1, 1, 10, 10, 10, 100, 100, 100)


def pose_str(v: Sequence[float]) -> str:
    """'X=.. Y=.. Z=.. W=.. P=.. R=..' for the first six values of `v`."""
    return f"X={v[0]:.1f} Y={v[1]:.1f} Z={v[2]:.1f} W={v[3]:.2f} P={v[4]:.2f} R={v[5]:.2f}"


def decode_cmd(raw: bytes | bytearray) -> list[float] | None:
    """Command block (O->T) as a list of field values, or None if it is not 16 bytes."""
    if len(raw) < 16:
        return None
    return [v / k if k != 1 else v for v, k in zip(struct.unpack(CMD_FMT, bytes(raw[:16])), _SCALE)]


def decode_status(raw: bytes | bytearray) -> list[float] | None:
    """Status block (T->O) as a list of field values, or None if it is not 16 bytes."""
    if len(raw) < 16:
        return None
    return [v / k if k != 1 else v for v, k in zip(struct.unpack(STATUS_FMT, bytes(raw[:16])), _STATUS_SCALE)]


def diff_fields(names: Sequence[str], old: Sequence[float], new: Sequence[float]) -> str:
    """'name old->new' for every field that differs, joined by ', '."""
    out = []
    for n, a, b in zip(names, old, new):
        if a != b:
            if n == "status":
                a, b = STATUS_NAMES.get(int(a), a), STATUS_NAMES.get(int(b), b)
            out.append(f"{n} {a}->{b}")
    return ", ".join(out)


class Robot:
    """Tiny model of the TP handshake program running on the controller."""
    HOME = (250.0, 0.0, 200.0, 180.0, 0.0, 0.0)
    ROT_SPEED = 90.0                              # deg/s
    DONE, BUSY, REJECTED, ABORTED = 0, 1, 2, 3

    def __init__(self, speed: float, xy_limit: float, z_min: float, z_max: float) -> None:
        self.speed, self.xy, self.zmin, self.zmax = speed, xy_limit, z_min, z_max
        self.pose: list[float] = list(self.HOME)
        self.acked, self.status, self.synced = 0, self.DONE, False
        self.move: dict[str, Any] | None = None

    def on_connect(self) -> None:
        self.synced = False

    def validate(self, t: Sequence[float]) -> str | None:
        """Reason why the target is not acceptable, or None if it is."""
        x, y, z, w, p, r = t
        if abs(x) > self.xy or abs(y) > self.xy:
            return f"X/Y outside +-{self.xy:g} mm"
        if not self.zmin <= z <= self.zmax:
            return f"Z outside {self.zmin:g}..{self.zmax:g} mm"
        if max(abs(w), abs(p), abs(r)) > 180:
            return "angle outside +-180 deg"
        if abs(p) > 89:
            return "P near +-90 deg (wrist singularity)"
        return None

    def abort(self, why: str) -> None:
        if self.move:
            self.acked, self.status = self.move["seq"], self.ABORTED
            log.warning(f"motion aborted ({why}) at X={self.pose[0]:.1f} Y={self.pose[1]:.1f} Z={self.pose[2]:.1f}")
            self.move = None

    def step(self, cmd: bytes, run: bool, t: float) -> None:
        """One simulation tick with the current command block; `t` is a monotonic time in seconds."""
        seq, *raw, _flags = struct.unpack(CMD_FMT, cmd)
        target = [v / k for v, k in zip(raw, SCALES)]
        if not run:
            self.abort("scanner is in IDLE mode")
            return
        if not self.synced:
            self.acked, self.synced = seq, True
            log.info(f"baseline seq={seq} adopted, change seq to trigger a move")
            return
        if self.move:
            m = self.move
            frac = min(1.0, (t - m["t0"]) / m["dur"])
            self.pose = [a + (b - a) * frac for a, b in zip(m["from"], m["to"])]
            if seq != m["seq"]:
                log.warning(f"seq {seq} ignored, still moving to seq {m['seq']}")
            if frac >= 1.0:
                self.acked, self.status, self.move = m["seq"], self.DONE, None
                log.info(f"move seq={self.acked} done")
            return
        if seq == self.acked:
            return
        why = self.validate(target)
        if why:
            self.acked, self.status = seq, self.REJECTED
            log.warning(f"seq={seq} rejected: {why}")
            return
        dist = sum((a - b) ** 2 for a, b in zip(target[:3], self.pose[:3])) ** 0.5
        turn = max(abs(a - b) for a, b in zip(target[3:], self.pose[3:]))
        dur = max(dist / self.speed, turn / self.ROT_SPEED, 0.05)
        self.move = {"seq": seq, "t0": t, "dur": dur, "from": list(self.pose), "to": target}
        self.status = self.BUSY
        log.info(f"seq={seq} move to {pose_str(target)} ({dur:.2f} s)")

    def status_block(self) -> bytes:
        vals = [clamp16(v * k) for v, k in zip(self.pose, SCALES)]
        return struct.pack(STATUS_FMT, self.acked, self.status, *vals)

"""Walks a device's CIP object model with read-only requests: classes -> instances -> attributes."""
from __future__ import annotations

import struct
from dataclasses import dataclass

from .cipdata import ABSENT_STATUSES, DEFAULT_CLASS_PROBE, NOT_THERE_STATUSES, class_name, status_name
from .client import Address, CipClient, ReadResult


@dataclass
class AttributeInfo:
    attribute: int | None           # None = Get_Attributes_All
    status: int
    size: int
    unverified: bool = False        # safe mode: listed from the range, never read

    def as_dict(self) -> dict:
        return {"attribute": self.attribute, "status": self.status, "status_text": status_name(self.status),
                "size": self.size, "unverified": self.unverified, "label": "All attributes" if self.attribute is None else f"Attribute #{self.attribute}"}


def parse_ranges(text: str) -> list[int]:
    """'1-16, 100, 0x66-0x70' -> sorted unique ints. Raises ValueError on garbage."""
    out: set[int] = set()
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        lo, _, hi = part.partition("-")
        a = int(lo, 0)
        b = int(hi, 0) if hi else a
        if b < a or b - a > 5000:
            raise ValueError(f"bad range {part!r}")
        out.update(range(a, b + 1))
    return sorted(out)


def list_classes(client: CipClient, probe: str = DEFAULT_CLASS_PROBE, safe: bool = False) -> tuple[list[dict], str]:
    """Classes the device implements. Prefers the Message Router object list, falls back to probing
    `probe` (class IDs). Safe mode never probes: it lists exactly the classes in `probe` (unverified).
    Returns (classes, how)."""
    r = client.read(Address(0x02, 1, 1))
    if r.ok and r.data and len(r.data) >= 2:
        n = struct.unpack_from("<H", r.data)[0]
        ids = list(struct.unpack_from(f"<{min(n, (len(r.data) - 2) // 2)}H", r.data, 2))
        how = "Message Router object list"
    elif safe:
        cands = parse_ranges(probe)
        if len(cands) > 32:
            raise ValueError("safe mode: the device has no object list, so set the classes range to the few classes you want, e.g. 1,2,4")
        ids = cands
        how = f"safe mode: your classes range {probe} (not probed)"
    else:
        cands = parse_ranges(probe)
        # a class exists if its class attributes (instance 0) or its first instance answer with anything but "not there"
        res = client.read_many([Address(c, i, 1) for c in cands for i in (0, 1)])
        ids = sorted({x.address.class_id for x in res if x.ok or x.status not in NOT_THERE_STATUSES})
        how = f"probe of class IDs {probe}"
    return [{"class_id": c, "name": class_name(c)} for c in sorted(set(ids))], how


SAFE_MAX = 32


def _safe_list(candidates: list[int], what: str, example: str) -> list[int]:
    if len(candidates) > SAFE_MAX:
        raise ValueError(f"safe mode lists exactly the {what} you typed without asking the device, so keep that range short "
                         f"(at most {SAFE_MAX}), e.g. {example}")
    return list(candidates)


def list_instances(client: CipClient, class_id: int, candidates: list[int], safe: bool = False) -> list[int]:
    """Instances (from `candidates`) that exist. Instance 0 (class attributes) is not included.
    Safe mode asks nothing: some devices (ROBOGUIDE) hang on a read of an instance that does not exist."""
    if safe:
        return _safe_list([c for c in candidates if c > 0], "instances", "100-102,150-152")
    res = client.read_many([Address(class_id, i, 1) for i in candidates])
    return [x.address.instance for x in res if x.ok or x.status not in NOT_THERE_STATUSES]


def list_attributes(client: CipClient, class_id: int, instance: int, candidates: list[int], safe: bool = False) -> list[AttributeInfo]:
    """Attributes (from `candidates`) the device answers for, plus Get_Attributes_All if it works.
    Safe mode asks nothing and lists the range as typed; the attribute is read when you select it."""
    if safe:
        return [AttributeInfo(a, 0, 0, unverified=True) for a in _safe_list(candidates, "attributes", "3")]
    res = client.read_many([Address(class_id, instance, a) for a in candidates]
                           + [Address(class_id, instance, None)])
    return [AttributeInfo(x.address.attribute, x.status, len(x.data or b""))
            for x in res if x.ok or (x.status not in ABSENT_STATUSES and x.address.attribute is not None)]


def result_dict(r: ReadResult) -> dict:
    return {"class_id": r.address.class_id, "instance": r.address.instance, "attribute": r.address.attribute,
            "status": r.status, "status_text": r.status_text, "ok": r.ok, "elapsed_ms": round(r.elapsed_ms, 1),
            "size": len(r.data or b""), "raw": list(r.data or b"")}

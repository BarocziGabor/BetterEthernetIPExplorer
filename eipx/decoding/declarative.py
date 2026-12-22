"""JSON-defined decoders.

{
  "name": "FANUC status assembly",
  "match": {"class": 4, "instance": 102, "attribute": 3},     # omit a key = wildcard; "all": true = Get_Attributes_All
  "byte_order": "little",                                      # or "big"
  "bit_order": "lsb",                                          # BIT fields: "lsb" = bit 0 first (default), "msb" = bit 7 first
  "fields": [
    {"name": "ack_seq", "type": "UINT"},
    {"name": "status",  "type": "UINT", "enum": {"0": "done", "1": "busy"}},
    {"name": "x",       "type": "INT", "scale": 0.1, "unit": "mm"},
    {"name": "flags",   "type": "WORD", "bits": {"0": "run", "3": "fault"}},
    {"name": "in_1",    "type": "BIT"},                          # single bits pack 8 per byte, in order (bit 0 first)
    {"name": "in_2",    "type": "BIT"},                          # ... so in_1..in_8 are byte 0, in_9..in_16 byte 1
    {"name": "mode",    "type": "USINT", "offset": 6},           # "offset": byte to read from (BIT: "2.3" = byte 2, bit 3)
    {"name": "regs",    "type": "UINT", "count": 4},          # array; "rest" = until the end of the data
    {"name": "name",    "type": "SHORT_STRING"},
    {"name": "blob",    "type": "BYTES", "count": "rest"},
    {"skip": 2},                                               # ignore 2 bytes
    {"name": "pose",    "count": 2, "fields": [ ... ]}        # nested struct, optionally repeated
  ]
}
"""
from __future__ import annotations

import json
import re
import struct
from pathlib import Path
from typing import Any

from .base import Decoded, Decoder, Field, Match
from .types import ALL_TYPES, FIXED, size_of


class DecoderSpecError(ValueError):
    pass


class _Reader:
    """Cursor over the data: a byte position plus `bit`, how many bits of the byte at `pos` are already used
    (BIT fields). Any byte-sized read first skips the rest of a partly used byte."""

    def __init__(self, data: bytes, order: str, msb_first: bool = False) -> None:
        self.data, self.pos, self.order, self.msb = data, 0, order, msb_first
        self.bit = 0
        self.hi = 0                                   # furthest byte consumed (what is "left over")

    def align(self) -> None:
        if self.bit:
            self.pos += 1
            self.bit = 0
            self.hi = max(self.hi, self.pos)

    @property
    def left(self) -> int:
        return len(self.data) - self.pos - (1 if self.bit else 0)

    def take(self, n: int) -> bytes:
        self.align()
        if n > len(self.data) - self.pos:
            raise EOFError(f"need {n} byte(s) at offset {self.pos}, only {len(self.data) - self.pos} left")
        b = self.data[self.pos:self.pos + n]
        self.pos += n
        self.hi = max(self.hi, self.pos)
        return b

    def take_bit(self) -> tuple[int, int, int]:
        """(value, byte offset, bit number counted from the least significant bit)."""
        if self.pos >= len(self.data):
            raise EOFError(f"need a bit in byte {self.pos}, only {len(self.data)} byte(s) of data")
        n = 7 - self.bit if self.msb else self.bit
        v = self.data[self.pos] >> n & 1
        off = self.pos
        self.bit += 1
        self.hi = max(self.hi, off + 1)
        if self.bit == 8:
            self.pos += 1
            self.bit = 0
        return v, off, n

    def seek(self, byte: int, bit: int = 0) -> None:
        self.pos, self.bit = byte, bit


def validate_spec(spec: dict) -> None:
    """Raise DecoderSpecError with a readable message for anything we can't run."""
    if not isinstance(spec, dict) or not spec.get("name"):
        raise DecoderSpecError("decoder needs a 'name'")
    if spec.get("byte_order", "little") not in ("little", "big"):
        raise DecoderSpecError("byte_order must be 'little' or 'big'")
    if spec.get("bit_order", "lsb") not in ("lsb", "msb"):
        raise DecoderSpecError("bit_order must be 'lsb' or 'msb'")
    _validate_fields(spec.get("fields"), spec["name"])


def parse_offset(value: Any) -> tuple[int, int] | None:
    """'offset' of a field: whole number = byte, "2.3" = byte 2 bit 3. None when absent/empty."""
    if value is None or value == "":
        return None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value, 0
    if isinstance(value, str):
        m = re.fullmatch(r"\s*(\d+)(?:\.([0-7]))?\s*", value)
        if m:
            return int(m.group(1)), int(m.group(2) or 0)
    raise DecoderSpecError(f"offset {value!r}: use a byte number like 4, or byte.bit like 2.3 (bit 0-7)")


def _validate_fields(fields: Any, where: str) -> None:
    if not isinstance(fields, list) or not fields:
        raise DecoderSpecError(f"{where}: 'fields' must be a non-empty list")
    for f in fields:
        if not isinstance(f, dict):
            raise DecoderSpecError(f"{where}: every field must be an object")
        if "skip" in f:
            if not isinstance(f["skip"], int) or f["skip"] < 0:
                raise DecoderSpecError(f"{where}: skip must be a non-negative integer")
            continue
        name = f.get("name")
        if not name:
            raise DecoderSpecError(f"{where}: field without a name: {f}")
        parse_offset(f.get("offset"))
        cnt = f.get("count", 1)
        if cnt != "rest" and (not isinstance(cnt, int) or cnt < 1):
            raise DecoderSpecError(f"{where}.{name}: count must be a positive integer or 'rest'")
        if "fields" in f:
            _validate_fields(f["fields"], f"{where}.{name}")
        elif f.get("type") not in ALL_TYPES:
            raise DecoderSpecError(f"{where}.{name}: unknown type {f.get('type')!r} (known: {', '.join(ALL_TYPES)})")


class DeclarativeDecoder(Decoder):
    def __init__(self, spec: dict, source: str = "") -> None:
        validate_spec(spec)
        self.spec, self.source = spec, source
        self.name = spec["name"]
        m = spec.get("match", {})
        self.match = Match(m.get("class"), m.get("instance"), m.get("attribute"), bool(m.get("all", False)))
        self.order = "<" if spec.get("byte_order", "little") == "little" else ">"

    @classmethod
    def from_file(cls, path: Path) -> "DeclarativeDecoder":
        try:
            return cls(json.loads(path.read_text(encoding="utf-8")), str(path))
        except json.JSONDecodeError as e:
            raise DecoderSpecError(f"{path.name}: invalid JSON: {e}") from e

    def decode(self, data: bytes) -> Decoded:
        r = _Reader(data, self.order, self.spec.get("bit_order", "lsb") == "msb")
        out: list[Field] = []
        err = ""
        try:
            self._fields(self.spec["fields"], r, out, "")
        except EOFError as e:
            err = f"data too short: {e}"
        return Decoded(self.name, out, data[r.hi:], err)

    # ---- internals ----------------------------------------------------------
    def _fields(self, specs: list[dict], r: _Reader, out: list[Field], prefix: str) -> None:
        for f in specs:
            if "skip" in f:
                r.take(f["skip"])
                continue
            off = parse_offset(f.get("offset"))
            if off:
                r.seek(*off)
            count = f.get("count", 1)
            if "fields" in f:
                n = count if isinstance(count, int) else 10**9
                items: list[Field] = []
                i = 0
                while i < n and (count != "rest" or r.left > 0):
                    grp = Field(f"[{i}]" if count != 1 else f["name"], type="struct")
                    gp = f"{prefix}{f['name']}." + (f"[{i}]." if count != 1 else "")
                    self._fields(f["fields"], r, grp.children, gp)
                    items.append(grp)
                    i += 1
                if count == 1:
                    out.append(items[0])
                else:
                    out.append(Field(f["name"], type=f"struct[{len(items)}]", children=items))
            else:
                out.append(self._leaf(f, count, r, prefix))

    def _leaf(self, f: dict, count: Any, r: _Reader, prefix: str) -> Field:
        t = f["type"]
        if t == "BIT":
            return self._bits(f, count, r, prefix)
        if t == "BYTES":
            b = r.take(r.left if count == "rest" else count)
            return Field(f["name"], b.hex(" "), "BYTES", f.get("unit", ""), b.hex(" "))
        if t in ("SHORT_STRING", "SSTRING", "STRING"):
            return self._string(f, t, r)
        if t in ("IPADDR", "MAC"):
            vals = [self._special(t, r) for _ in range(1 if count == 1 else (count if isinstance(count, int) else r.left // size_of(t)))]
            return self._pack(f, t, count, vals)
        size = size_of(t) or 1
        n = r.left // size if count == "rest" else count
        vals: list[Field] = []
        r.align()
        for i in range(n):
            off = r.pos
            raw = r.take(size)
            v: Any = struct.unpack(self.order + FIXED[t], raw)[0]
            fld = self._shape(f, t, v, raw, f"[{i}]" if count != 1 else f["name"])
            fld.path = f"{prefix}{f['name']}" + (f".[{i}]" if count != 1 else "")
            fld.offset, fld.size, fld.spec = off, size, f
            vals.append(fld)
        if count == 1:
            return vals[0]
        return Field(f["name"], type=f"{t}[{n}]", children=vals)

    def _bits(self, f: dict, count: Any, r: _Reader, prefix: str) -> Field:
        n = (r.left * 8 - r.bit if r.bit else r.left * 8) if count == "rest" else count
        vals: list[Field] = []
        for i in range(n):
            v, off, bit = r.take_bit()
            fld = Field(f"[{i}]" if count != 1 else f["name"], bool(v), "BIT", f.get("unit", ""), f"{self.data_byte(r, off)} bit {bit}")
            fld.path = f"{prefix}{f['name']}" + (f".[{i}]" if count != 1 else "")
            fld.offset, fld.size, fld.bit, fld.spec = off, 1, bit, f
            vals.append(fld)
        return vals[0] if count == 1 else Field(f["name"], type=f"BIT[{n}]", children=vals)

    @staticmethod
    def data_byte(r: _Reader, off: int) -> str:
        return f"{r.data[off]:02x}"

    def _shape(self, f: dict, t: str, v: Any, raw: bytes, name: str) -> Field:
        display: Any = v
        if t == "BOOL":
            display = bool(v)
        if "scale" in f and isinstance(v, (int, float)):
            display = round(v * f["scale"], 6)
        if "enum" in f and str(v) in f["enum"]:
            display = f"{v} ({f['enum'][str(v)]})"
        field_ = Field(name, display, t, f.get("unit", ""), raw.hex(" "))
        if "bits" in f and isinstance(v, int):
            for bit, label in sorted(f["bits"].items(), key=lambda kv: int(kv[0])):
                field_.children.append(Field(label, bool(v >> int(bit) & 1), f"bit {bit}"))
        return field_

    def _string(self, f: dict, t: str, r: _Reader) -> Field:
        if t == "STRING":
            n = struct.unpack(self.order + "H", r.take(2))[0]
        else:
            n = r.take(1)[0]
        b = r.take(n)
        return Field(f["name"], b.decode("latin-1"), t, f.get("unit", ""), b.hex(" "))

    def _special(self, t: str, r: _Reader) -> Field:
        b = r.take(size_of(t) or 0)
        text = ".".join(str(x) for x in b) if t == "IPADDR" else ":".join(f"{x:02X}" for x in b)
        return Field("", text, t, "", b.hex(" "))

    def _pack(self, f: dict, t: str, count: Any, vals: list[Field]) -> Field:
        if count == 1:
            vals[0].name = f["name"]
            return vals[0]
        for i, v in enumerate(vals):
            v.name = f"[{i}]"
        return Field(f["name"], type=f"{t}[{len(vals)}]", children=vals)

    # ---- encoding edits ---------------------------------------------------------------
    def apply_edits(self, data: bytes, edits: dict[str, str]) -> bytes:
        leaves: dict[str, Field] = {}

        def walk(fields: list[Field]) -> None:
            for fld in fields:
                if fld.path and fld.spec is not None:
                    leaves[fld.path] = fld
                walk(fld.children)

        walk(self.decode(data).fields)
        buf = bytearray(data)
        for path, text in edits.items():
            fld = leaves.get(path)
            if fld is None:
                raise ValueError(f"{path}: not an editable field of decoder {self.name!r}")
            if fld.bit >= 0:
                on = _parse_bool(text, fld.path)
                buf[fld.offset] = (buf[fld.offset] | 1 << fld.bit) if on else (buf[fld.offset] & ~(1 << fld.bit) & 0xFF)
                continue
            buf[fld.offset:fld.offset + fld.size] = self._encode_leaf(fld, text)
        return bytes(buf)

    def _encode_leaf(self, fld: Field, text: str) -> bytes:
        f, t = fld.spec or {}, fld.type
        text = str(text).strip()
        try:
            if t == "BOOL":
                v: Any = 1 if text.lower() in ("1", "true", "yes", "on") else 0 if text.lower() in ("0", "false", "no", "off") else int("x")
            elif "enum" in f and not _is_number(text):
                label = text.split("(", 1)[-1].rstrip(")").strip() if "(" in text else text
                keys = [k for k, lbl in f["enum"].items() if lbl == label]
                if not keys:
                    raise ValueError(f"unknown value {text!r} (known: {', '.join(f['enum'].values())})")
                v = int(keys[0], 0)
            else:
                text = text.split("(", 1)[0].strip() if "enum" in f else text.replace(f.get("unit", "\0"), "").strip()
                if t in ("REAL", "LREAL"):
                    v = float(text)
                elif "scale" in f:
                    v = round(float(text) / f["scale"])
                else:
                    v = int(text, 0)
            return struct.pack(self.order + FIXED[t], v)
        except struct.error as e:
            raise ValueError(f"{fld.path}: {text!r} does not fit {t} ({e})") from None
        except ValueError as e:
            raise ValueError(f"{fld.path}: {e}") from None


def _parse_bool(text: str, path: str) -> bool:
    t = str(text).strip().lower()
    if t in ("1", "true", "yes", "on"):
        return True
    if t in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{path}: {text!r} is not true/false (use 1/0, true/false, on/off)")


def _is_number(text: str) -> bool:
    try:
        float(text.split("(", 1)[0])
        return True
    except ValueError:
        return False

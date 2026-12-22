"""CIP elementary types for decoders: name -> (struct code, size). Strings handled separately."""
from __future__ import annotations

import struct

# name -> struct format char (byte order is added by the caller)
FIXED: dict[str, str] = {
    "BOOL": "B", "SINT": "b", "USINT": "B", "BYTE": "B",
    "INT": "h", "UINT": "H", "WORD": "H",
    "DINT": "i", "UDINT": "I", "DWORD": "I",
    "LINT": "q", "ULINT": "Q", "LWORD": "Q",
    "REAL": "f", "LREAL": "d",
}
STRINGS = {"SHORT_STRING", "SSTRING", "STRING", "BYTES", "IPADDR", "MAC"}
BIT = "BIT"                      # one bit, packed 8 per byte by the decoder (not a byte-sized type)
ALL_TYPES = sorted(set(FIXED) | STRINGS | {BIT})


def size_of(type_name: str) -> int | None:
    """Byte size of a fixed-size type, None for variable ones."""
    if type_name in FIXED:
        return struct.calcsize("<" + FIXED[type_name])
    return {"IPADDR": 4, "MAC": 6}.get(type_name)

"""Decoder contract. A decoder turns the raw bytes of one attribute into a tree of named values.

Two ways to make one (both end up in the same Registry):
  * declarative: a JSON file, see declarative.py
  * Python plugin: subclass `Decoder` in a .py file inside the decoders folder
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Match:
    """Where a decoder applies. None = any. Specific beats wildcard (see `specificity`)."""
    class_id: int | None = None
    instance: int | None = None
    attribute: int | None = None        # None for "any attribute"; use all_attributes for Get_Attributes_All
    all_attributes: bool = False        # decoder is for the Get_Attributes_All reply of the instance

    def is_empty(self) -> bool:
        """No criteria at all: the decoder only applies where the user assigns it (in the tree)."""
        return self.class_id is None and self.instance is None and self.attribute is None and not self.all_attributes

    def specificity(self, class_id: int, instance: int, attribute: int | None) -> int | None:
        """Higher = more specific; None = does not match."""
        if self.all_attributes != (attribute is None):
            return None
        score = 0
        for want, have in ((self.class_id, class_id), (self.instance, instance), (self.attribute, attribute)):
            if want is None:
                continue
            if want != have:
                return None
            score += 1
        return score


@dataclass
class Field:
    """One decoded value; `children` makes arrays/structs a tree like the original explorer."""
    name: str
    value: Any = None
    type: str = ""
    unit: str = ""
    raw: str = ""                       # hex of the bytes this field came from
    children: list["Field"] = field(default_factory=list)
    path: str = ""                      # unique address of an editable leaf, e.g. "pose.[1].X"
    offset: int = -1                    # where its bytes start in the attribute data (editable leaves)
    size: int = 0
    bit: int = -1                       # BIT fields: which bit of the byte at `offset` (0 = least significant)
    spec: dict | None = field(default=None, repr=False)     # field definition, used to encode edits

    def as_dict(self) -> dict:
        d: dict[str, Any] = {"name": self.name, "type": self.type}
        if self.children:
            d["children"] = [c.as_dict() for c in self.children]
        if self.value is not None or not self.children:
            d["value"] = self.value
        if self.unit:
            d["unit"] = self.unit
        if self.raw:
            d["raw"] = self.raw
        if self.path and self.spec is not None:
            d["editable"] = True
            d["path"] = self.path
            d["offset"], d["size"] = self.offset, self.size
            if self.bit >= 0:
                d["bit"] = self.bit
        return d


@dataclass
class Decoded:
    decoder: str                        # decoder name, shown in the UI
    fields: list[Field]
    leftover: bytes = b""               # bytes the decoder did not consume
    error: str = ""

    def as_dict(self) -> dict:
        return {"decoder": self.decoder, "fields": [f.as_dict() for f in self.fields],
                "leftover": self.leftover.hex(" "), "error": self.error}


class Decoder(ABC):
    name: str = "unnamed"
    match: Match = Match()
    source: str = ""                    # file the decoder came from (set by the registry)

    @abstractmethod
    def decode(self, data: bytes) -> Decoded:
        """Raise nothing for odd data: report problems in Decoded.error and decode what you can."""

    def apply_edits(self, data: bytes, edits: dict[str, str]) -> bytes:
        """New attribute bytes with the given {field path: text value} edits applied, rest untouched.
        Decoders that cannot encode raise NotImplementedError (the UI then offers raw bytes only)."""
        raise NotImplementedError(f"decoder {self.name!r} cannot encode values")

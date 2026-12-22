"""Registry: finds decoders (JSON + Python plugins) and picks the ones that fit an attribute."""
from __future__ import annotations

import importlib.util
import json
import logging
from pathlib import Path

from .base import Decoded, Decoder, Field
from .declarative import DeclarativeDecoder, DecoderSpecError

log = logging.getLogger("eipx.decoding")


class ArrayView(Decoder):
    """Generic fallback: the whole payload as an array of one elementary type (e.g. UINT[])."""

    def __init__(self, type_name: str) -> None:
        self.name = f"{type_name} array (generic)"
        self.spec = {"name": self.name, "fields": [{"name": "values", "type": type_name, "count": "rest"}]}
        self._inner = DeclarativeDecoder(self.spec)

    def decode(self, data: bytes) -> Decoded:
        d = self._inner.decode(data)
        d.decoder = self.name
        return d

    def apply_edits(self, data: bytes, edits: dict[str, str]) -> bytes:
        return self._inner.apply_edits(data, edits)


class RawView(Decoder):
    name = "Raw bytes (generic)"

    def decode(self, data: bytes) -> Decoded:
        kids = [Field(f"[{i}]", b, "USINT", "", f"{b:02x}") for i, b in enumerate(data)]
        return Decoded(self.name, [Field("RawData", type=f"USINT[{len(data)}]", children=kids)])


GENERIC: list[Decoder] = [
    ArrayView("UINT"), ArrayView("UDINT"), ArrayView("INT"), ArrayView("DINT"), ArrayView("REAL"), RawView(),
]


class Registry:
    def __init__(self, folders: list[Path]) -> None:
        self.folders = folders
        self.decoders: list[Decoder] = []
        self.errors: list[str] = []
        self.reload()

    def reload(self) -> None:
        self.decoders, self.errors = [], []
        for folder in self.folders:
            if not folder.is_dir():
                continue
            for path in sorted(folder.rglob("*.json")):
                self._load_json(path)
            for path in sorted(folder.rglob("*.py")):
                if not path.name.startswith("_"):
                    self._load_plugin(path)
        log.info("%d decoder(s) loaded, %d error(s)", len(self.decoders), len(self.errors))

    def _load_json(self, path: Path) -> None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            for spec in raw if isinstance(raw, list) else [raw]:
                self.decoders.append(DeclarativeDecoder(spec, str(path)))
        except (DecoderSpecError, json.JSONDecodeError, OSError) as e:
            self._fail(path, e)

    def _load_plugin(self, path: Path) -> None:
        try:
            spec = importlib.util.spec_from_file_location(f"eipx_plugin_{path.stem}", path)
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for d in getattr(mod, "DECODERS", []):
                d.source = str(path)
                self.decoders.append(d)
        except Exception as e:      # a broken plugin must never take the app down
            self._fail(path, e)

    def _fail(self, path: Path, exc: Exception) -> None:
        msg = f"{path.name}: {exc}"
        self.errors.append(msg)
        log.error("decoder load failed: %s", msg)

    def auto_for(self, class_id: int, instance: int, attribute: int | None) -> list[Decoder]:
        """Decoders that apply by themselves (their `match` fits), most specific first. A decoder without any
        match criteria never auto-applies: it is used only where the user assigns it in the tree."""
        scored = [(d.match.specificity(class_id, instance, attribute), d) for d in self.decoders if not d.match.is_empty()]
        return [d for s, d in sorted(((s, d) for s, d in scored if s is not None), key=lambda x: -x[0])]

    def for_attribute(self, class_id: int, instance: int, attribute: int | None) -> list[Decoder]:
        """Everything selectable for this attribute: auto matches, then every other custom decoder
        (any of them can be tried on any data), then the generic views."""
        auto = self.auto_for(class_id, instance, attribute)
        rest = [d for d in self.decoders if d not in auto and self._is_user(d)]
        return auto + rest + GENERIC

    def _is_user(self, d: Decoder) -> bool:
        """From the user's decoder folder (not the built-in standard-object decoders)."""
        try:
            return bool(d.source) and Path(d.source).resolve().is_relative_to(self.folders[-1].resolve())
        except (OSError, ValueError):
            return False

    def default_for(self, class_id: int, instance: int, attribute: int | None) -> Decoder:
        """What is shown when nothing is assigned: the best automatic match, else the UINT array view."""
        auto = self.auto_for(class_id, instance, attribute)
        return auto[0] if auto else GENERIC[0]

    def find_any(self, name: str) -> Decoder | None:
        """A decoder by name regardless of what it matches (used for explicit user assignment)."""
        return next((d for d in self.decoders + GENERIC if d.name == name), None)

    def find(self, name: str, class_id: int, instance: int, attribute: int | None) -> Decoder | None:
        return next((d for d in self.for_attribute(class_id, instance, attribute) if d.name == name), None)

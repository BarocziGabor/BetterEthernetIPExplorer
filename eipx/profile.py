"""Profile: what the user told the explorer about a device, remembered between runs.

Per device (keyed by host) it stores
  names        custom display names for the device, classes, instances and attributes
  assignments  which decoder to use for an attribute (attributes only, never a whole instance)
  ranges       the scan ranges (classes / instances / attributes) last used for that device
plus `defaults`: the ranges last used on any device, which new devices start with.

Keys are path strings:  "4"  class,  "4/102"  instance,  "4/102/3"  attribute,  "4/102/all"
Get_Attributes_All, "device" the device itself. Only attribute keys can carry a decoder.

Nothing here talks to the device, and nothing here ever raises because a saved key no longer matches
anything: lookups return None, and `entries()`/`stale` let the UI show what was not seen.
A damaged file is renamed to *.bad and the profile starts empty, instead of crashing the app.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

log = logging.getLogger("eipx.profile")


def attr_key(class_id: int, instance: int, attribute: int | None) -> str:
    return f"{class_id}/{instance}/{'all' if attribute is None else attribute}"


def _clean_ranges(raw) -> dict[str, str]:
    """Keep only well-formed {classes|instances|attributes: text} entries from a possibly damaged file."""
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if k in ("classes", "instances", "attributes") and isinstance(v, str) and v.strip()}


class Profile:
    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._data: dict = {"version": 1, "devices": {}, "defaults": {}}
        self._load()

    # ---- file -------------------------------------------------------------------
    def _load(self) -> None:
        if not self.path or not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            devices = raw["devices"]
            if not isinstance(devices, dict):
                raise ValueError("'devices' is not an object")
            self._data = {"version": 1, "defaults": _clean_ranges(raw.get("defaults")), "devices": {
                h: {"names": dict(d.get("names", {})), "assignments": dict(d.get("assignments", {})),
                    "ranges": _clean_ranges(d.get("ranges"))}
                for h, d in devices.items() if isinstance(d, dict)}}
            self._migrate()
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            bad = self.path.with_suffix(".bad")
            log.error("profile %s unusable (%s); moved to %s, starting empty", self.path, e, bad.name)
            try:
                os.replace(self.path, bad)
            except OSError:
                pass

    def _migrate(self) -> None:
        """Older files could assign a decoder to a whole instance ('c/i/*'). Decoders are per attribute now:
        class 4 (assembly) becomes attribute 3, anything else cannot be mapped and is dropped."""
        changed = False
        for host, d in self._data["devices"].items():
            a = d["assignments"]
            for k in [k for k in a if k.endswith("/*")]:
                dec = a.pop(k)
                parts = k.split("/")
                if parts[0] == "4" and len(parts) == 3:
                    a.setdefault(f"4/{parts[1]}/3", dec)
                    log.info("[%s] migrated instance-wide decoder %s -> 4/%s/3", host, k, parts[1])
                else:
                    log.warning("[%s] dropped instance-wide decoder assignment %s (%s); assign it to an attribute instead", host, k, dec)
                changed = True
        if changed:
            self._save()

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.path)                     # atomic: never a half-written profile
        except OSError as e:
            log.error("cannot save profile: %s", e)

    def _dev(self, host: str) -> dict:
        d = self._data["devices"].setdefault(host, {"names": {}, "assignments": {}, "ranges": {}})
        d.setdefault("ranges", {})
        return d

    # ---- scan ranges ---------------------------------------------------------------
    def ranges(self, host: str, builtin: dict[str, str]) -> dict[str, str]:
        """Effective ranges for `host`: its own, else the last used anywhere, else the built-in ones."""
        with self._lock:
            own = self._data["devices"].get(host, {}).get("ranges", {})
            return {k: own.get(k) or self._data.get("defaults", {}).get(k) or v for k, v in builtin.items()}

    def set_ranges(self, host: str, ranges: dict[str, str]) -> None:
        with self._lock:
            self._dev(host)["ranges"].update(ranges)
            self._data.setdefault("defaults", {}).update(ranges)
            self._save()

    # ---- names --------------------------------------------------------------------
    def name(self, host: str, k: str) -> str | None:
        with self._lock:
            return self._data["devices"].get(host, {}).get("names", {}).get(k)

    def set_name(self, host: str, k: str, text: str | None) -> None:
        with self._lock:
            names = self._dev(host)["names"]
            if text and text.strip():
                names[k] = text.strip()
            else:
                names.pop(k, None)
            self._save()

    # ---- assignments ------------------------------------------------------------------
    def assigned(self, host: str, class_id: int, instance: int, attribute: int | None) -> str | None:
        """Decoder name assigned to exactly this attribute."""
        with self._lock:
            return self._data["devices"].get(host, {}).get("assignments", {}).get(attr_key(class_id, instance, attribute))

    def set_assignment(self, host: str, k: str, decoder: str | None) -> None:
        with self._lock:
            a = self._dev(host)["assignments"]
            if decoder:
                a[k] = decoder
            else:
                a.pop(k, None)
            self._save()

    # ---- inspection ---------------------------------------------------------------------
    def names_of(self, host: str) -> dict[str, str]:
        with self._lock:
            return dict(self._data["devices"].get(host, {}).get("names", {}))

    def assignments_of(self, host: str) -> dict[str, str]:
        with self._lock:
            return dict(self._data["devices"].get(host, {}).get("assignments", {}))

    def entries(self, host: str) -> list[dict]:
        """Everything remembered for `host`, one row per key, for the profile dialog."""
        with self._lock:
            names, assign = self.names_of(host), self.assignments_of(host)
        rows = [{"key": k, "name": names.get(k), "decoder": assign.get(k)} for k in sorted(set(names) | set(assign))]
        return rows

    def usage(self, decoder: str) -> list[dict]:
        """[{host, key}] of all assignments of `decoder`, over all remembered devices."""
        with self._lock:
            return [{"host": h, "key": k} for h, d in sorted(self._data["devices"].items())
                    for k, v in sorted(d.get("assignments", {}).items()) if v == decoder]

    def rename_decoder(self, old: str, new: str) -> int:
        if not new or old == new:
            return 0
        n = 0
        with self._lock:
            for d in self._data["devices"].values():
                for k, v in d.get("assignments", {}).items():
                    if v == old:
                        d["assignments"][k] = new
                        n += 1
            if n:
                self._save()
        return n

    def remove(self, host: str, k: str) -> None:
        with self._lock:
            d = self._data["devices"].get(host)
            if d:
                d["names"].pop(k, None)
                d["assignments"].pop(k, None)
                self._save()

    def stale(self, host: str, prefix: str, found: set[str], scanned: set[str]) -> list[str]:
        """Saved keys directly below `prefix` ('' = classes, '4' = instances of class 4, '4/102' = attributes)
        that were within what we scanned (`scanned`) but were not found (`found`). Keys outside the scanned
        range are NOT reported: we simply don't know."""
        with self._lock:
            keys = set(self.names_of(host)) | set(self.assignments_of(host))
        out = []
        for k in sorted(keys):
            parts = k.split("/")
            if k == "device" or len(parts) != (prefix.count("/") + 1 if prefix else 0) + 1:
                continue
            if prefix and not k.startswith(prefix + "/"):
                continue
            last = parts[-1]
            if last in scanned and last not in found:
                out.append(k)
        return out

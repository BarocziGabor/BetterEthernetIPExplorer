"""ExplorerService: the single object the web layer talks to. No HTTP in here, so it is testable alone."""
from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from . import browser
from .cipdata import DEFAULT_CLASS_PROBE, class_name
from .client import Address, CipClient, CipError, DeviceIdentity
from .decoding import DecoderSpecError, Registry, validate_spec
from .decoding.registry import GENERIC
from .discovery import discover
from .profile import Profile, attr_key

DEFAULT_INSTANCES = "1-16,100-200"
DEFAULT_ATTRIBUTES = "1-20"
BUILTIN_RANGES = {"classes": DEFAULT_CLASS_PROBE, "instances": DEFAULT_INSTANCES, "attributes": DEFAULT_ATTRIBUTES}
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_\-]{1,60}\.json$")
_PROFILE_KEY = re.compile(r"^(device|\d{1,5}(/\d{1,5}(/(\d{1,5}|all))?)?)$")
_ATTR_KEY = re.compile(r"^\d{1,5}/\d{1,5}/(\d{1,5}|all)$")


@dataclass
class Session:
    """One connected device. Writes are enabled per device, never persisted."""
    host: str
    client: CipClient
    identity: DeviceIdentity
    writes_enabled: bool = False


class ServiceError(Exception):
    """A problem the user should see (bad input, not connected, device unreachable)."""


class LogBuffer:
    def __init__(self, size: int = 2000) -> None:
        self._items: deque[dict] = deque(maxlen=size)
        self._next = 1
        self._lock = threading.Lock()

    def add(self, level: str, message: str) -> None:
        with self._lock:
            self._items.append({"id": self._next, "time": time.strftime("%H:%M:%S"), "level": level, "message": message})
            self._next += 1

    def since(self, last_id: int) -> list[dict]:
        with self._lock:
            return [i for i in self._items if i["id"] > last_id]


class ExplorerService:
    def __init__(self, builtin_decoders: Path, user_decoders: Path, profile_path: Path | None = None, safe: bool = False) -> None:
        self.safe = safe            # safe mode: no class probing, no instance-0 / Get_Attributes_All reads, one request at a time
        self.user_decoders = user_decoders
        user_decoders.mkdir(parents=True, exist_ok=True)
        self.registry = Registry([builtin_decoders, user_decoders])
        self.profile = Profile(profile_path)
        self.log = LogBuffer()
        self.sessions: dict[str, Session] = {}
        self._lock = threading.RLock()
        self.log.add("info", f"{len(self.registry.decoders)} decoder(s) loaded")
        for e in self.registry.errors:
            self.log.add("error", f"decoder: {e}")

    # ---- connections (any number at once) ---------------------------------------------
    def _session(self, host: str) -> Session:
        s = self.sessions.get(host)
        if s is None:
            raise ServiceError(f"not connected to {host or '(no device selected)'}")
        return s

    def connect(self, host: str, port: int = 44818, timeout: float = 3.0) -> dict:
        host = host.strip()
        if not host:
            raise ServiceError("enter a host or IP address")
        with self._lock:
            if host in self.sessions:
                return self.state()
        c = CipClient(host, port, timeout, on_log=lambda lvl, msg: self.log.add(lvl, f"[{host}] {msg}"))
        c.gentle = self.safe
        try:
            c.open()
            ident = c.identity()
        except CipError as e:
            c.close()
            raise ServiceError(str(e)) from e
        with self._lock:
            self.sessions[host] = Session(host, c, ident)
        return self.state()

    def disconnect(self, host: str) -> dict:
        with self._lock:
            s = self.sessions.pop(host, None)
        if s:
            s.client.close()
        return self.state()

    def disconnect_all(self) -> None:
        for h in list(self.sessions):
            self.disconnect(h)

    def set_writes(self, host: str, enabled: bool) -> dict:
        s = self._session(host)
        s.writes_enabled = enabled
        self.log.add("warn" if enabled else "info", f"[{host}] " + ("WRITES ENABLED" if enabled else "writes disabled"))
        return self.state()

    def set_safe(self, enabled: bool) -> dict:
        self.safe = enabled
        for s in self.sessions.values():
            s.client.gentle = enabled
        self.log.add("warn" if enabled else "info", "SAFE MODE " + ("ON: nothing is probed; classes, instances and attributes are listed exactly as typed in the ranges, the device is only asked when you select an attribute" if enabled else "off"))
        return self.state()

    def state(self) -> dict:
        return {"safe": self.safe, "defaults": self.profile.ranges("", BUILTIN_RANGES),
                "devices": [{"host": s.host, "identity": s.identity.as_dict(), "writes_enabled": s.writes_enabled,
                             "name": self.profile.name(s.host, "device"),
                             "ranges": self.profile.ranges(s.host, BUILTIN_RANGES)} for s in self.sessions.values()]}

    def set_ranges(self, host: str, classes: str, instances: str, attributes: str) -> dict:
        """Validate and remember the scan ranges for a device (also becomes the default for new devices)."""
        self._session(host)
        new = {"classes": classes.strip(), "instances": instances.strip(), "attributes": attributes.strip()}
        for text in new.values():
            if not text:
                raise ServiceError("a range cannot be empty, e.g. 1-16, 100-200")
            self._ranges(text)
        self.profile.set_ranges(host, new)
        self.log.add("info", f"[{host}] scan ranges: classes {new['classes']} | instances {new['instances']} | attributes {new['attributes']}")
        return {"ranges": new}

    def find_devices(self, target: str = "255.255.255.255", timeout: float = 1.0) -> list[dict]:
        try:
            devs = discover(target, timeout, on_log=self.log.add)
        except OSError as e:
            raise ServiceError(f"discovery failed: {e}") from e
        self.log.add("info", f"{len(devs)} device(s) answered")
        return [dict(d.as_dict(), connected=d.host in self.sessions) for d in devs]

    # ---- browsing ------------------------------------------------------------------
    def classes(self, host: str, probe: str = DEFAULT_CLASS_PROBE) -> dict:
        cands = self._ranges(probe)
        classes, how = self._call(host, lambda c: browser.list_classes(c, probe, self.safe))
        self.log.add("info", f"[{host}] {len(classes)} classes via {how}")
        found = {str(c["class_id"]) for c in classes}
        for c in classes:
            c["key"] = str(c["class_id"])
            c["label"] = self.profile.name(host, c["key"])
        # stale names only when the device itself listed its classes (a probe is not proof of absence)
        stale = self.profile.stale(host, "", found, {str(x) for x in cands}) if how.startswith("Message Router") else []
        return {"classes": classes, "how": how, "stale": stale}

    def instances(self, host: str, class_id: int, ranges: str = DEFAULT_INSTANCES) -> dict:
        cands = self._ranges(ranges)
        found = self._call(host, lambda c: browser.list_instances(c, class_id, cands, self.safe))
        items = []
        for i in found:
            k = f"{class_id}/{i}"
            items.append({"instance": i, "key": k, "label": self.profile.name(host, k)})
        stale = self.profile.stale(host, str(class_id), {str(i) for i in found}, {str(i) for i in cands})
        return {"class_id": class_id, "instances": items, "stale": stale}

    def attributes(self, host: str, class_id: int, instance: int, ranges: str = DEFAULT_ATTRIBUTES) -> dict:
        cands = self._ranges(ranges)
        found = self._call(host, lambda c: browser.list_attributes(c, class_id, instance, cands, self.safe))
        out = []
        for a in found:
            d = a.as_dict()
            d["key"] = attr_key(class_id, instance, a.attribute)
            d["label_name"] = self.profile.name(host, d["key"])
            d["decoder"] = self.profile.assigned(host, class_id, instance, a.attribute)
            out.append(d)
        prefix = f"{class_id}/{instance}"
        stale = self.profile.stale(host, prefix, {str(a.attribute) for a in found if a.attribute is not None},
                                   {str(a) for a in cands})
        return {"class_id": class_id, "instance": instance, "attributes": out, "stale": stale}

    def read(self, host: str, class_id: int, instance: int, attribute: int | None, decoder: str | None = None) -> dict:
        r = self._call(host, lambda c: c.read(Address(class_id, instance, attribute)))
        out = browser.result_dict(r)
        out["class_name"] = class_name(class_id)
        avail = self.registry.for_attribute(class_id, instance, attribute)
        assigned = self.profile.assigned(host, class_id, instance, attribute)
        assigned_dec = self.registry.find_any(assigned) if assigned else None
        out["assigned"] = assigned
        out["assigned_missing"] = bool(assigned and assigned_dec is None)
        names = [d.name for d in avail]
        if assigned_dec is not None and assigned_dec.name not in names:
            avail = [assigned_dec] + avail                      # assigned decoder is always selectable
        out["decoders"] = [{"name": d.name, "custom": d in self.registry.decoders, "assigned": d.name == assigned} for d in avail]
        if r.ok and r.data is not None:
            default = assigned_dec or self.registry.default_for(class_id, instance, attribute)
            chosen = next((d for d in avail if d.name == decoder), default) if decoder else default
            out["decoded"] = chosen.decode(r.data).as_dict()
        return out

    # ---- profile: names and assignments ----------------------------------------------------
    def set_name(self, host: str, key: str, text: str | None) -> dict:
        self._check_key(key)
        self.profile.set_name(host, key, text)
        return {"key": key, "label": self.profile.name(host, key)}

    def set_assignment(self, host: str, key: str, decoder: str | None) -> dict:
        self._check_key(key, assignment=True)
        if decoder and self.registry.find_any(decoder) is None:
            raise ServiceError(f"no decoder named {decoder!r}")
        self.profile.set_assignment(host, key, decoder)
        self.log.add("info", f"[{host}] decoder for {key}: {decoder or '(automatic)'}")
        return {"key": key, "decoder": decoder}

    def decoder_usage(self, name: str) -> dict:
        """Every attribute (on every remembered device) this decoder is assigned to."""
        return {"name": name, "uses": self.profile.usage(name)}

    def rename_decoder(self, old: str, new: str) -> dict:
        """After a decoder was renamed in the editor: keep its assignments pointing at it."""
        n = self.profile.rename_decoder(old, new)
        if n:
            self.log.add("info", f"decoder renamed {old!r} -> {new!r}: {n} assignment(s) updated")
        return {"updated": n}

    def profile_entries(self, host: str) -> dict:
        known = {d.name for d in self.registry.decoders} | {d.name for d in GENERIC}
        rows = self.profile.entries(host)
        for r in rows:
            r["decoder_missing"] = bool(r["decoder"] and r["decoder"] not in known)
        return {"host": host, "entries": rows}

    def remove_profile_entry(self, host: str, key: str) -> dict:
        self.profile.remove(host, key)
        return self.profile_entries(host)

    @staticmethod
    def _check_key(key: str, assignment: bool = False) -> None:
        if assignment:
            if not _ATTR_KEY.match(key):
                raise ServiceError(f"bad key {key!r}: decoders are assigned to an attribute (class/instance/attribute)")
        elif not _PROFILE_KEY.match(key):
            raise ServiceError(f"bad key {key!r}")

    # ---- writing ---------------------------------------------------------------------------
    def plan_write(self, host: str, class_id: int, instance: int, attribute: int, decoder: str | None,
                   edits: dict[str, str]) -> dict:
        """What would be written: current bytes + edits applied via the decoder. Sends nothing."""
        self._need_writes(host)
        cur = self._call(host, lambda c: c.read(Address(class_id, instance, attribute)))
        if not cur.ok or cur.data is None:
            raise ServiceError(f"cannot read the current value first: {cur.status_text}")
        dec = self.registry.find(decoder or "", class_id, instance, attribute) or self.registry.find_any(decoder or "")
        if dec is None:
            raise ServiceError("choose a decoder to edit fields (or write raw bytes)")
        try:
            new = dec.apply_edits(cur.data, edits)
        except (ValueError, NotImplementedError) as e:
            raise ServiceError(str(e)) from e
        return {"current": cur.data.hex(" "), "new": new.hex(" "), "size": len(new)}

    def decode_bytes(self, decoder: str, data_hex: str) -> dict:
        """Decode arbitrary bytes with a named decoder (the editor keeps decoded and raw views in sync). No device I/O."""
        dec = self.registry.find_any(decoder)
        if dec is None:
            raise ServiceError(f"no decoder named {decoder!r}")
        try:
            return dec.decode(bytes.fromhex(data_hex)).as_dict()
        except ValueError:
            raise ServiceError("bytes must be hex, e.g. 01 00 ff") from None

    def encode_edits(self, decoder: str, base_hex: str, edits: dict[str, str]) -> dict:
        """base bytes + field edits -> new bytes, via the decoder. No device I/O."""
        dec = self.registry.find_any(decoder)
        if dec is None:
            raise ServiceError(f"no decoder named {decoder!r}")
        try:
            return {"data": dec.apply_edits(bytes.fromhex(base_hex), edits).hex(" ")}
        except (ValueError, NotImplementedError) as e:
            raise ServiceError(str(e)) from e

    def write(self, host: str, class_id: int, instance: int, attribute: int, data_hex: str) -> dict:
        """Set_Attribute_Single, then read back to verify. Only while writes are enabled for this device."""
        self._need_writes(host)
        try:
            data = bytes.fromhex(data_hex)
        except ValueError:
            raise ServiceError("bytes must be hex, e.g. 01 00 ff") from None
        if not 0 < len(data) <= 1024:
            raise ServiceError("1 to 1024 bytes")
        addr = Address(class_id, instance, attribute)
        w = self._call(host, lambda c: c.write(addr, data))
        out = {"status": w.status, "status_text": w.status_text, "ok": w.status == 0,
               "written": data.hex(" "), "elapsed_ms": round(w.elapsed_ms, 1)}
        if w.status == 0:
            back = self._call(host, lambda c: c.read(addr))
            out["read_back"] = back.data.hex(" ") if back.data is not None else None
            out["verified"] = back.data == data if back.data is not None else None
        return out

    def _need_writes(self, host: str) -> None:
        if not self._session(host).writes_enabled:
            raise ServiceError(f"writes are disabled for {host}: tick 'Allow writes' in the toolbar first")

    # ---- decoders ----------------------------------------------------------------------
    def decoder_list(self) -> dict:
        return {"decoders": [{"name": d.name, "source": d.source, "match": vars(d.match)} for d in self.registry.decoders],
                "generic": [d.name for d in GENERIC],
                "files": sorted(p.name for p in self.user_decoders.glob("*.json")),
                "errors": self.registry.errors}

    def reload_decoders(self) -> dict:
        self.registry.reload()
        self.log.add("info", f"decoders reloaded: {len(self.registry.decoders)} loaded, {len(self.registry.errors)} error(s)")
        return self.decoder_list()

    def preview_decoder(self, spec: dict, data_hex: str) -> dict:
        """Run a decoder definition (not yet saved) on some bytes, for the editor's live preview."""
        from .decoding import DeclarativeDecoder
        try:
            dec = DeclarativeDecoder(spec)
            data = bytes.fromhex(data_hex)
        except (DecoderSpecError, ValueError) as e:
            raise ServiceError(str(e)) from e
        return dec.decode(data).as_dict()

    def decoder_file(self, name: str) -> str:
        return self._user_file(name).read_text(encoding="utf-8")

    def save_decoder_file(self, name: str, text: str) -> dict:
        try:
            raw = json.loads(text)
            for spec in raw if isinstance(raw, list) else [raw]:
                validate_spec(spec)
        except (json.JSONDecodeError, DecoderSpecError) as e:
            raise ServiceError(f"not saved: {e}") from e
        self._user_file(name, must_exist=False).write_text(text, encoding="utf-8")
        self.log.add("info", f"decoder file {name} saved")
        return self.reload_decoders()

    def _user_file(self, name: str, must_exist: bool = True) -> Path:
        if not _SAFE_NAME.match(name):
            raise ServiceError("file name: letters, digits, _ and - only, ending in .json")
        p = self.user_decoders / name
        if must_exist and not p.is_file():
            raise ServiceError(f"no such decoder file: {name}")
        return p

    # ---- helpers --------------------------------------------------------------------------
    def _call(self, host: str, fn):
        c = self._session(host).client
        try:
            return fn(c)
        except CipError as e:
            raise ServiceError(str(e)) from e
        except ValueError as e:
            raise ServiceError(str(e)) from e

    @staticmethod
    def _ranges(text: str) -> list[int]:
        try:
            return browser.parse_ranges(text)
        except ValueError:
            raise ServiceError(f"bad range {text!r}: use whole numbers like 1-16, 100-200, 0x66") from None

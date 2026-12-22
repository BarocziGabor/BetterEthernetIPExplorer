"""CipClient: thin wrapper around cpppo's `proxy_simple`.

cpppo does the EtherNet/IP work (session, framing, parsing). This class only
  * keeps one gateway open and re-opens it after an error,
  * returns raw bytes + CIP status instead of cpppo's parsed structures,
  * serialises access (the cpppo connector is not safe for interleaved use),
  * reports every request/response to an optional callback (the UI log).

Writing is a single method (`write`, Set_Attribute_Single). The service layer decides WHEN it is
allowed; this class just does what it is told.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable

from cpppo.server.enip.get_attribute import proxy_simple

from .cipdata import status_name

log = logging.getLogger("eipx")


class CipError(Exception):
    """Transport-level failure (no connection, timeout, unparsable reply). CIP status errors are
    NOT exceptions: they come back in ReadResult.status."""


@dataclass(frozen=True)
class Address:
    class_id: int
    instance: int
    attribute: int | None = None        # None -> Get_Attributes_All

    def path(self) -> str:
        base = f"@0x{self.class_id:X}/{self.instance}"
        return base if self.attribute is None else f"{base}/{self.attribute}"

    def __str__(self) -> str:
        return self.path()


@dataclass
class ReadResult:
    address: Address
    status: int
    data: bytes | None
    elapsed_ms: float

    @property
    def ok(self) -> bool:
        return self.status in (0, 6) and self.data is not None   # 6 = partial transfer

    @property
    def status_text(self) -> str:
        return status_name(self.status)


@dataclass
class DeviceIdentity:
    host: str
    vendor_id: int
    device_type: int
    product_code: int
    revision: str
    status_word: int
    serial_number: int
    product_name: str
    state: int

    def as_dict(self) -> dict:
        return dict(self.__dict__)


LogFn = Callable[[str, str], None]      # (level, message)


class CipClient:
    def __init__(self, host: str, port: int = 44818, timeout: float = 3.0, on_log: LogFn | None = None) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self._via = proxy_simple(host, port=port, timeout=timeout)
        self._lock = threading.RLock()
        self._on_log = on_log or (lambda level, msg: None)
        self.gentle = False             # safe mode: one request at a time, with a pause, instead of a pipelined burst

    # ---- connection ----------------------------------------------------
    def open(self) -> None:
        with self._lock:
            try:
                self._via.open_gateway()
            except Exception as e:
                self._drop(e)
                raise CipError(f"cannot connect to {self.host}:{self.port}: {e}") from e
        self._on_log("info", f"session opened with {self.host}:{self.port}")

    def close(self) -> None:
        with self._lock:
            self._via.close_gateway()
        self._on_log("info", f"session closed with {self.host}")

    def _drop(self, exc: Exception) -> None:
        try:
            self._via.close_gateway(exc)
        except Exception:
            pass

    # ---- requests (all read-only) -----------------------------------------
    def identity(self) -> DeviceIdentity:
        """ListIdentity over the open session."""
        with self._lock:
            try:
                self._via.open_gateway()
                rsp, _ = self._via.list_identity_details()
                idt = rsp.enip.CIP.list_identity.CPF.item[0].identity_object
            except Exception as e:
                self._drop(e)
                raise CipError(f"ListIdentity failed: {e}") from e
        self._on_log("info", f"ListIdentity {self.host}: {idt.product_name}")
        rev = idt.product_revision if isinstance(idt.product_revision, str) else f"{idt.product_revision}"
        return DeviceIdentity(self.host, idt.vendor_id, idt.device_type, idt.product_code, str(rev),
                              idt.status_word, idt.serial_number, idt.product_name, idt.state)

    def read(self, address: Address) -> ReadResult:
        """Get_Attribute_Single (attribute set) or Get_Attributes_All (attribute None), as raw bytes."""
        return self.read_many([address])[0]

    def read_many(self, addresses: list[Address]) -> list[ReadResult]:
        """Several reads, pipelined by cpppo (one by one, with pauses, in gentle/safe mode).
        Raises CipError only for transport failures; a scan stops at the first one."""
        if not (self.gentle and len(addresses) > 1):
            return self._read_batch(addresses)
        out: list[ReadResult] = []
        t0 = time.perf_counter()
        for a in addresses:
            out += self._read_batch([a], quiet=True)
            time.sleep(0.03)
        self._log_reads(out, t0)
        return out

    def _log_reads(self, out: list[ReadResult], t0: float) -> None:
        if len(out) > 8:         # scans log one summary line instead
            hits = sum(1 for r in out if r.ok)
            self._on_log("info", f"scan {out[0].address} .. {out[-1].address}: {len(out)} reads, "
                                 f"{hits} readable ({(time.perf_counter() - t0) * 1000:.0f} ms)")
        else:
            for r in out:
                self._on_log("info" if r.ok else "debug",
                             f"read {r.address}: {r.status_text} {len(r.data) if r.data is not None else 0} bytes ({r.elapsed_ms:.0f} ms)")

    def _read_batch(self, addresses: list[Address], quiet: bool = False) -> list[ReadResult]:
        out: list[ReadResult] = []
        with self._lock:
            t0 = time.perf_counter()
            try:
                self._via.open_gateway()
                reqs = [(a.path(), "USINT") for a in addresses]       # USINT = no interpretation, raw bytes
                for a, (val, (sts, _)) in zip(addresses, self._via.read_details(reqs)):
                    ms = (time.perf_counter() - t0) * 1000
                    data = bytes(val) if sts in (0, 6) and val not in (None, True) else None
                    res = ReadResult(a, sts or 0, data, ms)
                    out.append(res)
                if not quiet:
                    self._log_reads(out, t0)
            except Exception as e:
                self._drop(e)
                self._on_log("error", f"transport error: {e}")
                raise CipError(str(e)) from e
        return out

    def write(self, address: Address, data: bytes) -> ReadResult:
        """Set_Attribute_Single with raw bytes. The result carries only the status (data is None)."""
        if address.attribute is None:
            raise ValueError("Set_Attribute_Single needs an attribute number")
        if not data:
            raise ValueError("nothing to write")
        with self._lock:
            t0 = time.perf_counter()
            try:
                self._via.open_gateway()
                req = [(f"{address.path()} = (USINT){','.join(str(b) for b in data)}", "USINT")]
                (_, (sts, _)), = self._via.read_details(req)
            except Exception as e:
                self._drop(e)
                self._on_log("error", f"transport error: {e}")
                raise CipError(str(e)) from e
        res = ReadResult(address, sts or 0, None, (time.perf_counter() - t0) * 1000)
        self._on_log("warn" if res.status == 0 else "error",
                     f"WRITE {address} {len(data)} bytes [{data.hex(' ')}]: {res.status_text} ({res.elapsed_ms:.0f} ms)")
        return res

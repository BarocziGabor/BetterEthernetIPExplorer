"""Device discovery: UDP ListIdentity.

Why not cpppo here: its UDP client parses every datagram with one parser and gives up the whole
session on the first malformed one. Real networks have devices that answer a broadcast with junk
(seen: an 8-byte datagram from an OnRobot unit), which made discovery fail. So the (tiny)
ListIdentity request/reply is done on a plain socket and bad datagrams are skipped.

A PC with several network adapters (office LAN + robot LAN) sends a plain broadcast out of ONE adapter
only, so the request is sent from every local IPv4 address, in parallel, and the answers are merged.
"""
from __future__ import annotations

import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from .client import DeviceIdentity

LogFn = Callable[[str, str], None]
LIST_IDENTITY = struct.pack("<HHIIQI", 0x63, 0, 0, 0, 0, 0)      # 24-byte encapsulation header


def local_ipv4_addresses() -> list[str]:
    ips: set[str] = set()
    try:
        ips.update(i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
        ips.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith(("127.", "169.254.")))


def parse_list_identity(data: bytes, sender: str) -> DeviceIdentity | None:
    """Parse one ListIdentity reply datagram; None if it is not one."""
    try:
        cmd, length, _, status = struct.unpack_from("<HHII", data, 0)
        if cmd != 0x63 or status != 0 or len(data) < 24 + length:
            return None
        count = struct.unpack_from("<H", data, 24)[0]
        pos = 26
        for _ in range(count):
            item_type, item_len = struct.unpack_from("<HH", data, pos)
            pos += 4
            if item_type == 0x0C:
                p = pos + 2                                              # skip encapsulation version
                addr = socket.inet_ntoa(data[p + 4:p + 8])
                vendor, devtype, code, major, minor, status_word, serial = struct.unpack_from("<HHHBBHI", data, p + 16)
                name_len = data[p + 16 + 14]
                name = data[p + 31:p + 31 + name_len].decode("latin-1")
                state = data[p + 31 + name_len]
                return DeviceIdentity(addr if addr != "0.0.0.0" else sender, vendor, devtype, code,
                                      f"{major}.{minor}", status_word, serial, name, state)
            pos += item_len
    except (struct.error, IndexError):
        pass
    return None


def _ask(src: str | None, target: str, timeout: float, port: int) -> tuple[list[DeviceIdentity], int]:
    """(devices, number of datagrams ignored) for one source adapter."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.bind((src or "", 0))
        s.sendto(LIST_IDENTITY, (target, port))
        found: list[DeviceIdentity] = []
        ignored = 0
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            s.settimeout(left)
            try:
                data, (ip, _) = s.recvfrom(4096)
            except socket.timeout:
                break
            except OSError:                     # e.g. Windows "connection reset" from an earlier ICMP
                continue
            dev = parse_list_identity(data, ip)
            if dev:
                found.append(dev)
            else:
                ignored += 1
        return found, ignored
    finally:
        s.close()


def discover(target: str = "255.255.255.255", timeout: float = 1.5, port: int = 44818,
             on_log: LogFn | None = None) -> list[DeviceIdentity]:
    """Devices answering a ListIdentity: broadcast from every adapter, or one `target` IP directly."""
    log = on_log or (lambda level, msg: None)
    sources: list[str | None] = [None]
    if target == "255.255.255.255":
        sources = list(local_ipv4_addresses()) or [None]
    log("info", f"discovery to {target} from {', '.join(s or 'default adapter' for s in sources)}")

    def run(src: str | None) -> list[DeviceIdentity]:
        try:
            devs, ignored = _ask(src, target, timeout, port)
        except OSError as e:
            log("warn", f"  {src or 'default'}: {e}")
            return []
        extra = f", {ignored} unreadable datagram(s) ignored" if ignored else ""
        log("info", f"  {src or 'default'}: {len(devs)} device(s){extra}")
        return devs

    found: dict[str, DeviceIdentity] = {}
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        for devs in pool.map(run, sources):
            for d in devs:
                found.setdefault(d.host, d)
    return sorted(found.values(), key=lambda d: tuple(int(x) for x in d.host.split(".")))

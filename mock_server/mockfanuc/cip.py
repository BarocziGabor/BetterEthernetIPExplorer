"""Small CIP / EtherNet/IP encoding helpers."""
import socket
import struct

from .constants import ST_OK

# (logical type, value): 0 class, 1 instance, 3 connection point, 4 attribute, "key" -> (vendor, devtype, product)
Segment = tuple[int | str, int | tuple[int, int, int]]


def recv_exact(sock: socket.socket, n: int) -> bytes | None:
    """Read exactly `n` bytes, or None if the peer closed the connection first."""
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))        # no packet is sent
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def parse_epath(path: bytes, padded: bool) -> list[Segment]:
    """Return [(logical_type, value)] with 0 class, 1 instance, 3 connection point, 4 attribute."""
    segs: list[Segment] = []
    i = 0
    while i < len(path):
        b = path[i]
        if b == 0x34:                           # electronic key (format 4)
            vendor, devtype, prod = struct.unpack_from("<HHH", path, i + 2)
            segs.append(("key", (vendor, devtype, prod)))
            i += 10
            continue
        if b & 0xE0 == 0x80:                    # data segment (config data)
            i += 2 + path[i + 1] * 2
            continue
        if b & 0xE0 != 0x20:
            raise ValueError(f"unsupported path segment 0x{b:02X}")
        ltype, fmt = (b >> 2) & 7, b & 3
        i += 1
        if fmt == 0:
            val = path[i]
            i += 1
        else:
            size = 2 if fmt == 1 else 4
            if padded:
                i += 1
            val = int.from_bytes(path[i:i + size], "little")
            i += size
        segs.append((ltype, val))
    return segs


def parse_cpf(data: bytes, off: int) -> list[tuple[int, bytes]]:
    """Common Packet Format items as [(type id, data)]."""
    count = struct.unpack_from("<H", data, off)[0]
    off += 2
    items: list[tuple[int, bytes]] = []
    for _ in range(count):
        t, ln = struct.unpack_from("<HH", data, off)
        off += 4
        items.append((t, data[off:off + ln]))
        off += ln
    return items


def cip_reply(service: int, status: int = ST_OK, data: bytes = b"", ext: bytes = b"") -> bytes:
    return bytes([service | 0x80, 0, status, len(ext) // 2]) + ext + data


def clamp16(v: float) -> int:
    return max(-32768, min(32767, int(round(v))))

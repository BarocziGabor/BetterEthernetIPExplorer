"""The adapter: explicit messaging, Forward_Open, cyclic I/O and the engine loop."""
import argparse
import logging
import random
import socket
import struct
import threading
import time
from dataclasses import dataclass, field

from .cip import cip_reply, local_ip, parse_cpf, parse_epath, recv_exact
from .constants import (CMD_LIST_IDENTITY, CMD_LIST_SERVICES, CMD_NOP, CMD_REGISTER, CMD_SEND_RR,
                        CMD_UNREGISTER, DEVTYPE, ENIP_PORT, EXT_APP_PATH, EXT_NOT_FOUND,
                        EXT_OWNERSHIP, EXT_PRODUCT, EXT_SIZE, EXT_T2O_TYPE, EXT_TRANSPORT,
                        EXT_VENDOR, IO_PORT, PRODUCT, PRODUCT_NAME, REV, ST_ATTR_UNSUPPORTED,
                        ST_BAD_SVC, ST_CONN_FAIL, ST_NOT_ENOUGH, ST_NOT_SETTABLE, ST_PATH_DEST,
                        ST_PATH_ERR, ST_TOO_MUCH, SVC_FWD_CLOSE, SVC_FWD_OPEN, SVC_GET_ALL,
                        SVC_GET_ATTR, SVC_SET_ATTR, SVC_UNCONN_SEND, VENDOR)
from .robot import (CMD_FIELDS, STATUS_FIELDS, Robot, decode_cmd, decode_status, diff_fields,
                    pose_str)

log = logging.getLogger("mockfanuc")

Sockt2o = tuple[int, int, int]      # (family, port, address) of the T->O sockaddr item


@dataclass
class IOConn:
    """State of the one open Class 1 I/O connection."""
    ot_id: int
    to_id: int
    serial: int
    vendor: int
    orig: int
    peer_ip: str
    peer_port: int
    period: float
    timeout: float
    ot_size: int
    to_size: int
    last_rx: float = field(default_factory=time.monotonic)
    t_open: float = field(default_factory=time.monotonic)
    next_tx: float = 0.0
    tx_seq32: int = 0
    cip_seq: int = 0
    last_cip_seq: int = 0
    rx_count: int = 0
    tx_count: int = 0
    run: bool = False


class MockFanuc:
    def __init__(self, a: argparse.Namespace) -> None:
        self.a = a
        self.lock = threading.RLock()
        self.running = True
        self.conn: IOConn | None = None
        self.out_data = bytearray(a.output_size)   # O->T, written by the scanner
        self.in_data = bytearray(a.input_size)     # T->O, read by the scanner
        self.robot = Robot(a.speed, a.xy_limit, a.z_min, a.z_max)
        self.ip = local_ip() if a.bind == "0.0.0.0" else a.bind
        self.sessions: set[int] = set()
        self.last_status: list[float] | None = None
        self.io = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)    # bound in start()

    # ---- change logging ---------------------------------------------------
    def log_out_change(self, old: bytes | bytearray, new: bytes | bytearray) -> None:
        """Log what the scanner changed in the O->T block (the 'parameters' it sends)."""
        o, n = decode_cmd(old), decode_cmd(new)
        if o and n:
            d = diff_fields(CMD_FIELDS, o, n)
            if d:
                log.info(f"O->T updated: {d}")
        else:
            idx = [i for i, (a, b) in enumerate(zip(old, new)) if a != b]
            log.info(f"O->T updated: bytes {idx} now {bytes(new).hex()}")

    def log_status_change(self, new: bytes | bytearray) -> None:
        """Log robot status/ack changes at INFO; pose-only changes (during a move) at DEBUG."""
        s = decode_status(new)
        if s is None:
            return
        old, self.last_status = self.last_status, s
        if old is None:
            log.info("T->O initial: " + ", ".join(f"{k} {v}" for k, v in zip(STATUS_FIELDS, s)))
        elif old[:2] != s[:2]:
            log.info(f"T->O updated: {diff_fields(STATUS_FIELDS[:2], old[:2], s[:2])} | pose {pose_str(s[2:])}")
        elif old != s and log.isEnabledFor(logging.DEBUG):
            log.debug(f"T->O pose: {diff_fields(STATUS_FIELDS, old, s)}")

    # ---- identity -------------------------------------------------------
    def identity_attrs(self) -> dict[int, bytes]:
        return {1: struct.pack("<H", VENDOR), 2: struct.pack("<H", DEVTYPE),
                3: struct.pack("<H", PRODUCT), 4: bytes(REV), 5: struct.pack("<H", 0),
                6: struct.pack("<I", 0x4D4F434B),
                7: bytes([len(PRODUCT_NAME)]) + PRODUCT_NAME}

    def identity_item(self) -> bytes:
        sockaddr = struct.pack(">HH4s8s", 2, ENIP_PORT, socket.inet_aton(self.ip), bytes(8))
        body = (struct.pack("<H", 1) + sockaddr
                + struct.pack("<HHHBBHIB", VENDOR, DEVTYPE, PRODUCT, REV[0], REV[1], 0,
                              0x4D4F434B, len(PRODUCT_NAME))
                + PRODUCT_NAME + bytes([3]))
        return struct.pack("<HHH", 1, 0x000C, len(body)) + body

    # ---- encapsulation --------------------------------------------------
    @staticmethod
    def encap(cmd: int, session: int, status: int, ctx: bytes, data: bytes = b"") -> bytes:
        return struct.pack("<HHII8sI", cmd, len(data), session, status, ctx, 0) + data

    def tcp_server(self) -> None:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.a.bind, ENIP_PORT))
        srv.listen(5)
        while self.running:
            c, addr = srv.accept()
            threading.Thread(target=self.client, args=(c, addr), daemon=True).start()

    def client(self, sock: socket.socket, addr: tuple[str, int]) -> None:
        log.info(f"TCP connect from {addr[0]}")
        mine: set[int] = set()
        try:
            while self.running:
                hdr = recv_exact(sock, 24)
                if hdr is None:
                    break
                cmd, ln, sess, _st, ctx, _opt = struct.unpack("<HHII8sI", hdr)
                data = recv_exact(sock, ln) if ln else b""
                if data is None:
                    break
                log.debug(f"encap cmd=0x{cmd:04X} len={ln} session=0x{sess:X}")
                if cmd == CMD_REGISTER:
                    sid = random.randint(1, 0xFFFFFFF)
                    mine.add(sid)
                    self.sessions.add(sid)
                    sock.sendall(self.encap(cmd, sid, 0, ctx, data[:4]))
                elif cmd == CMD_UNREGISTER:
                    break
                elif cmd == CMD_LIST_IDENTITY:
                    sock.sendall(self.encap(cmd, 0, 0, ctx, self.identity_item()))
                elif cmd == CMD_LIST_SERVICES:
                    item = struct.pack("<HHHH16s", 0x0100, 20, 1, 0x0020, b"Communications")
                    sock.sendall(self.encap(cmd, 0, 0, ctx, struct.pack("<H", 1) + item))
                elif cmd == CMD_SEND_RR:
                    if sess not in self.sessions:
                        sock.sendall(self.encap(cmd, sess, 0x64, ctx))   # invalid session
                        continue
                    sock.sendall(self.encap(cmd, sess, 0, ctx, self.send_rr(data, addr)))
                elif cmd != CMD_NOP:
                    sock.sendall(self.encap(cmd, sess, 0x01, ctx))        # unsupported command
        except (OSError, struct.error) as e:
            log.debug(f"client {addr[0]} closed: {e}")
        finally:
            self.sessions -= mine
            sock.close()
            log.info(f"TCP disconnect from {addr[0]}")

    def send_rr(self, data: bytes, addr: tuple[str, int]) -> bytes:
        items = parse_cpf(data, 6)
        cip = b""
        sock_t2o: Sockt2o | None = None
        for t, d in items:
            if t == 0x00B2:
                cip = d
            elif t == 0x8001 and len(d) >= 8:
                sock_t2o = struct.unpack(">HHI", d[:8])
        reply = self.handle_cip(cip, addr[0], sock_t2o)
        return (struct.pack("<IHH", 0, 0, 2) + struct.pack("<HH", 0, 0)
                + struct.pack("<HH", 0x00B2, len(reply)) + reply)

    # ---- CIP ------------------------------------------------------------
    def handle_cip(self, req: bytes, peer_ip: str, sock_t2o: Sockt2o | None) -> bytes:
        try:
            svc, psize = req[0], req[1]
            path, body = req[2:2 + psize * 2], req[2 + psize * 2:]
            if svc == SVC_UNCONN_SEND:
                size = struct.unpack_from("<H", body, 2)[0]
                return self.handle_cip(body[4:4 + size], peer_ip, sock_t2o)
            if svc == SVC_FWD_OPEN:
                return self.forward_open(body, peer_ip, sock_t2o)
            if svc == SVC_FWD_CLOSE:
                return self.forward_close(body)
            segs = parse_epath(path, padded=True)
            cls = next((v for t, v in segs if t == 0), None)
            inst = next((v for t, v in segs if t == 1), None)
            attr = next((v for t, v in segs if t == 4), None)
            return self.object_service(svc, cls, inst, attr, body)
        except (IndexError, struct.error, ValueError) as e:
            log.warning(f"bad CIP request: {e}")
            return cip_reply(req[0] if req else 0, ST_PATH_ERR)

    def object_service(self, svc: int, cls: int | None, inst: int | None, attr: int | None,
                       body: bytes) -> bytes:
        a = self.a
        if cls == 0x01 and inst == 1:
            attrs = self.identity_attrs()
            if svc == SVC_GET_ALL:
                return cip_reply(svc, data=b"".join(attrs[k] for k in sorted(attrs)))
            if svc == SVC_GET_ATTR:
                if attr in attrs:
                    return cip_reply(svc, data=attrs[attr])
                return cip_reply(svc, ST_ATTR_UNSUPPORTED)
            return cip_reply(svc, ST_BAD_SVC)
        if cls == 0x02 and inst == 1 and svc == SVC_GET_ATTR and attr == 1:
            classes = (0x01, 0x02, 0x04)                       # Message Router object list
            return cip_reply(svc, data=struct.pack(f"<H{len(classes)}H", len(classes), *classes))
        if cls == 0x04 and inst in (a.input_assembly, a.output_assembly):
            with self.lock:
                buf = self.in_data if inst == a.input_assembly else self.out_data
                if svc == SVC_GET_ATTR and attr == 3:
                    return cip_reply(svc, data=bytes(buf))
                if svc == SVC_GET_ATTR and attr == 4:
                    return cip_reply(svc, data=struct.pack("<H", len(buf)))
                if svc == SVC_SET_ATTR and attr == 3:
                    if buf is self.in_data:
                        return cip_reply(svc, ST_NOT_SETTABLE)
                    if len(body) < len(buf):
                        return cip_reply(svc, ST_NOT_ENOUGH)
                    if len(body) > len(buf):
                        return cip_reply(svc, ST_TOO_MUCH)
                    old = bytes(buf)
                    buf[:] = body
                    log.info(f"explicit write to output assembly 0x{inst:X}: {body.hex()}")
                    if old != bytes(body):
                        self.log_out_change(old, body)
                    else:
                        log.debug(f"explicit write to 0x{inst:X} changed nothing")
                    return cip_reply(svc)
                if svc in (SVC_GET_ATTR, SVC_SET_ATTR):
                    return cip_reply(svc, ST_ATTR_UNSUPPORTED)
            return cip_reply(svc, ST_BAD_SVC)
        log.warning(f"explicit request for unknown object class={hex(cls) if cls is not None else None} "
                    f"inst={inst} attr={attr} svc=0x{svc:02X}")
        return cip_reply(svc, ST_PATH_DEST)

    def fo_fail(self, ext: int, serial: int, vendor: int, orig: int, why: str) -> bytes:
        log.warning(f"Forward_Open refused: {why}")
        return cip_reply(SVC_FWD_OPEN, ST_CONN_FAIL, struct.pack("<HHIBB", serial, vendor, orig, 0, 0),
                         struct.pack("<H", ext))

    def forward_open(self, body: bytes, peer_ip: str, sock_t2o: Sockt2o | None) -> bytes:
        a = self.a
        (_pr, _tmo, _ot_req, to_id, serial, vendor, orig, mult, _r, ot_rpi, ot_par, to_rpi,
         to_par, trig, plen) = struct.unpack_from("<BBIIHHIB3sIHIHBB", body, 0)
        path = body[36:36 + plen * 2]

        def fail(ext: int, why: str) -> bytes:
            return self.fo_fail(ext, serial, vendor, orig, why)

        segs = parse_epath(path, padded=False)

        key = next((v for t, v in segs if t == "key"), (0, 0, 0))
        if key[0] and key[0] != VENDOR:
            return fail(EXT_VENDOR, f"electronic key vendor {key[0]} != {VENDOR}")
        if key[2] and key[2] != PRODUCT:
            return fail(EXT_PRODUCT, f"electronic key product code {key[2]} != {PRODUCT}")
        if trig & 0x0F != 1:
            return fail(EXT_TRANSPORT, f"transport class {trig & 15} requested, mock supports class 1")
        if (to_par >> 13) & 3 == 1:
            return fail(EXT_T2O_TYPE, "T->O is multicast, set the scanner connection type to Point-to-Point")
        if (ot_par >> 13) & 3 != 2:
            return fail(EXT_TRANSPORT, "O->T must be point-to-point")
        cps = [v for t, v in segs if t == 3]
        if len(cps) != 2 or cps != [a.output_assembly, a.input_assembly]:
            return fail(EXT_APP_PATH, f"connection points {[hex(c) for c in cps]}, "
                                      f"expected O->T 0x{a.output_assembly:X} and T->O 0x{a.input_assembly:X}")

        ot_size, to_size = (ot_par & 0x1FF) - 6, (to_par & 0x1FF) - 2   # minus seq + run/idle header
        if (ot_size, to_size) != (a.output_size, a.input_size):
            msg = (f"scanner asks O->T {ot_size} / T->O {to_size} data bytes, "
                   f"mock has {a.output_size} / {a.input_size}")
            if not a.lenient:
                return fail(EXT_SIZE, msg + " (use --lenient to accept)")
            log.warning(f"size mismatch accepted (--lenient): {msg}")

        with self.lock:
            if self.conn and self.conn.peer_ip != peer_ip:
                return fail(EXT_OWNERSHIP, f"already owned by {self.conn.peer_ip}")
            if self.conn:
                log.info(f"replacing existing connection from {peer_ip}")
                self.drop("replaced")
            dest_port = sock_t2o[1] if sock_t2o and sock_t2o[1] else IO_PORT
            ot_id = random.randint(0x10000000, 0x7FFFFFFF)
            period = max(to_rpi / 1e6, 0.005)
            timeout = max(ot_rpi / 1e6 * (4 << min(mult, 7)), 0.5)
            self.out_data = bytearray(max(ot_size, 0))
            self.in_data = bytearray(max(to_size, 0))
            self.conn = IOConn(ot_id=ot_id, to_id=to_id, serial=serial, vendor=vendor, orig=orig,
                               peer_ip=peer_ip, peer_port=dest_port, period=period, timeout=timeout,
                               ot_size=ot_size, to_size=to_size)
            self.robot.on_connect()
        log.info(f"Forward_Open OK from {peer_ip}: O->T id=0x{ot_id:X}, T->O id=0x{to_id:X} -> "
                 f"udp {peer_ip}:{dest_port}, RPI O->T {ot_rpi / 1000:.0f} ms / T->O {to_rpi / 1000:.0f} ms, "
                 f"timeout {timeout:.2f} s")
        return cip_reply(SVC_FWD_OPEN, data=struct.pack("<IIHHIIIBB", ot_id, to_id, serial, vendor,
                                                        orig, ot_rpi, to_rpi, 0, 0))

    def forward_close(self, body: bytes) -> bytes:
        _p, _t, serial, vendor, orig, _plen, _r = struct.unpack_from("<BBHHIBB", body, 0)
        with self.lock:
            c = self.conn
            if c and (c.serial, c.vendor, c.orig) == (serial, vendor, orig):
                self.drop("Forward_Close")
                return cip_reply(SVC_FWD_CLOSE, data=struct.pack("<HHIBB", serial, vendor, orig, 0, 0))
        return cip_reply(SVC_FWD_CLOSE, ST_CONN_FAIL, struct.pack("<HHIBB", serial, vendor, orig, 0, 0),
                         struct.pack("<H", EXT_NOT_FOUND))

    def drop(self, why: str) -> None:
        with self.lock:
            c = self.conn
            if c:
                log.info(f"I/O connection closed ({why}) after {time.monotonic() - c.t_open:.1f} s, "
                         f"rx {c.rx_count} / tx {c.tx_count} packets from {c.peer_ip}")
                self.robot.abort("comm lost: " + why)
                self.conn = None
                self.last_status = None

    # ---- UDP ------------------------------------------------------------
    def udp_discovery(self) -> None:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((self.a.bind, ENIP_PORT))
        except OSError as e:
            log.warning(f"UDP {ENIP_PORT} discovery disabled: {e}")
            return
        while self.running:
            data, addr = s.recvfrom(1024)
            if len(data) >= 24 and struct.unpack_from("<H", data)[0] == CMD_LIST_IDENTITY:
                ctx = data[12:20]
                s.sendto(self.encap(CMD_LIST_IDENTITY, 0, 0, ctx, self.identity_item()), addr)

    def io_receive(self) -> None:
        while self.running:
            try:
                data, addr = self.io.recvfrom(2048)
                items = dict(parse_cpf(data, 0))
                conn_id, _seq32 = struct.unpack("<II", items[0x8002])
                cip_seq = struct.unpack_from("<H", items[0x00B1])[0]
                payload = items[0x00B1][2:]
            except socket.timeout:
                continue
            except (KeyError, struct.error):
                continue
            except OSError:
                break
            with self.lock:
                c = self.conn
                if not c or conn_id != c.ot_id or addr[0] != c.peer_ip or len(payload) < 4:
                    continue
                header, raw = struct.unpack_from("<I", payload)[0], payload[4:]
                if len(raw) != len(self.out_data):
                    log.warning(f"O->T data is {len(raw)} bytes, expected {len(self.out_data)}")
                    continue
                old, run = bytes(self.out_data), bool(header & 1)
                self.out_data[:] = raw
                if c.rx_count and run != c.run:
                    log.info(f"scanner mode {'RUN' if c.run else 'IDLE'} -> {'RUN' if run else 'IDLE'}")
                c.run = run
                c.last_rx = time.monotonic()
                c.rx_count += 1
                if c.rx_count > 1 and cip_seq != (c.last_cip_seq + 1) & 0xFFFF:
                    log.warning(f"O->T CIP sequence jump {c.last_cip_seq} -> {cip_seq} "
                                f"(lost or reordered packets)")
                c.last_cip_seq = cip_seq
                if c.rx_count == 1:
                    log.info(f"first O->T packet received (run={c.run}): {bytes(raw).hex()}")
                    self.log_out_change(old, raw)
                elif old != bytes(raw):
                    self.log_out_change(old, raw)

    # ---- engine: robot model + cyclic producer ----------------------------
    def engine(self) -> None:
        next_sim = 0.0
        while self.running:
            t = time.monotonic()
            with self.lock:
                c = self.conn
                if c and t - c.last_rx > c.timeout:
                    log.warning(f"no O->T data for {c.timeout:.1f} s, connection timed out")
                    self.drop("timeout")
                    c = None
                if c:
                    if t >= next_sim:
                        next_sim = t + 0.02
                        run = c.run
                        if self.a.mode == "echo":
                            n = min(len(self.in_data), len(self.out_data))
                            self.in_data[:n] = self.out_data[:n]
                        else:
                            if c.rx_count:     # wait for the scanner's first packet
                                cmd = bytes(self.out_data[:16]).ljust(16, b"\0")
                                self.robot.step(cmd, run, t)
                            blk = self.robot.status_block()
                            n = min(len(blk), len(self.in_data))
                            self.in_data[:n] = blk[:n]
                            self.log_status_change(bytes(self.in_data))
                    if t >= c.next_tx:
                        c.next_tx = t + c.period
                        c.tx_seq32 += 1
                        c.cip_seq = (c.cip_seq + 1) & 0xFFFF
                        c.tx_count += 1
                        pkt = (struct.pack("<HHHIIHH", 2, 0x8002, 8, c.to_id, c.tx_seq32,
                                           0x00B1, 2 + len(self.in_data))
                               + struct.pack("<H", c.cip_seq) + bytes(self.in_data))
                        try:
                            self.io.sendto(pkt, (c.peer_ip, c.peer_port))
                        except OSError as e:
                            log.debug(f"udp send failed: {e}")
                elif (self.a.mode == "robot" and t >= next_sim
                      and len(self.out_data) >= 16 and len(self.in_data) >= 16):
                    # explicit messaging only: the TP program is always running and polls
                    # the output assembly, the PC writes it with Set_Attribute_Single
                    next_sim = t + 0.02
                    self.robot.step(bytes(self.out_data[:16]), True, t)
                    blk = self.robot.status_block()
                    self.in_data[:16] = blk[:16]
                    self.log_status_change(bytes(self.in_data))
            time.sleep(0.002)

    def start(self) -> None:
        a = self.a
        self.io.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.io.bind((a.bind, IO_PORT))
        self.io.settimeout(0.2)
        for fn in (self.tcp_server, self.udp_discovery, self.io_receive, self.engine):
            threading.Thread(target=fn, daemon=True).start()
        log.info(f"mock FANUC adapter on {self.ip}  TCP/UDP {ENIP_PORT}, I/O UDP {IO_PORT}  mode={a.mode}")
        log.info(f"scanner settings: input (T->O) assembly 0x{a.input_assembly:X} {a.input_size} bytes | "
                 f"output (O->T) assembly 0x{a.output_assembly:X} {a.output_size} bytes | "
                 f"point-to-point | class 1")
        log.info(f"robot home {pose_str(self.robot.HOME)}, "
                 f"limits XY +-{a.xy_limit:g} Z {a.z_min:g}..{a.z_max:g} mm")

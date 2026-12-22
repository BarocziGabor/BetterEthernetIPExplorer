#!/usr/bin/env python3
"""Mock FANUC EtherNet/IP adapter: command-line entry point."""
import argparse
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mockfanuc import MockFanuc  # noqa: E402

DESCRIPTION = """\
Mock EtherNet/IP adapter that stands in for the FANUC controller.
Pure standard library. Point your EtherNet/IP scanner (or client/fanuc_client.py) at it.
"""

EPILOG = """\
what it speaks:
  TCP 44818   RegisterSession, ListIdentity, ListServices, SendRRData (explicit CIP):
              Get/Set_Attribute_Single, Get_Attributes_All (Identity), Forward_Open,
              Forward_Close, Unconnected_Send
  UDP 44818   ListIdentity (device discovery)
  UDP 2222    Class 1 cyclic I/O, point-to-point only (multicast is refused)

assemblies (scanner's point of view, little-endian, 16 bytes each):
  output (O->T, scanner writes): seq, X, Y, Z, W, P, R, flags
  input  (T->O, scanner reads):  ack_seq, status, X, Y, Z, W, P, R
  seq is uint16, poses are int16: X/Y/Z in 0.1 mm, W/P/R in 0.01 deg
  status: 0 = done/idle, 1 = busy, 2 = rejected, 3 = aborted

modes:
  robot  simulates the TP handshake: a changed seq starts a move, the robot acks
         the seq on arrival. The first packet's seq is a baseline, so a stale
         value never triggers a move on connect.
  echo   T->O mirrors O->T, handy for checking a scanner's byte order.

examples:
  python mock_fanuc.py --run                          listen on all interfaces, defaults
  python mock_fanuc.py --bind 192.168.1.50 --speed 50
  python mock_fanuc.py --run --mode echo -v

Assembly numbers are placeholders: set them to what your scanner project uses.
Do not run this on the same PC as a scanner app: both want UDP 2222.
"""


def int_auto(s: str) -> int:
    """int() that accepts 102 as well as 0x66."""
    return int(s, 0)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mock_fanuc.py", description=DESCRIPTION, epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run", action="store_true",
                   help="start with all defaults (needed when no other option is given)")
    p.add_argument("--bind", default="0.0.0.0", metavar="IP", help="IP to listen on (default: all)")
    p.add_argument("--input-assembly", type=int_auto, default=0x66, metavar="N",
                   help="T->O instance, scanner reads (default: 0x66)")
    p.add_argument("--output-assembly", type=int_auto, default=0x98, metavar="N",
                   help="O->T instance, scanner writes (default: 0x98)")
    p.add_argument("--input-size", type=int, default=16, metavar="BYTES", help="T->O data bytes (default: 16)")
    p.add_argument("--output-size", type=int, default=16, metavar="BYTES", help="O->T data bytes (default: 16)")
    p.add_argument("--mode", choices=("robot", "echo"), default="robot", help="behaviour (default: robot)")
    p.add_argument("--speed", type=float, default=100.0, metavar="MM_S", help="simulated TCP speed (default: 100)")
    p.add_argument("--xy-limit", type=float, default=300.0, metavar="MM",
                   help="reject |X| or |Y| above this (default: 300)")
    p.add_argument("--z-min", type=float, default=0.0, metavar="MM", help="lowest accepted Z (default: 0)")
    p.add_argument("--z-max", type=float, default=400.0, metavar="MM", help="highest accepted Z (default: 400)")
    p.add_argument("--lenient", action="store_true", help="accept any connection size from the scanner")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="debug logging (also pose changes during a move, raw encapsulation)")
    p.add_argument("--log-file", metavar="PATH", help="also write the log to this file")
    return p


def main(argv: list[str] | None = None) -> int:
    p = build_parser()
    argv = sys.argv[1:] if argv is None else argv
    if not argv:                                # no parameters: show help, do not start
        p.print_help()
        return 0
    a = p.parse_args(argv)
    handlers = [logging.StreamHandler()]
    if a.log_file:
        handlers.append(logging.FileHandler(a.log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, handlers=handlers,
                        format="%(asctime)s.%(msecs)03d %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    MockFanuc(a).start()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

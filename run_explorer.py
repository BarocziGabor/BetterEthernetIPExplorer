#!/usr/bin/env python3
"""EtherNet/IP Explorer: read-only CIP object browser in your web browser (cpppo + FastAPI)."""
import argparse
import shutil
import sys
import threading
import webbrowser
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)                    # running as the PyInstaller exe
RES = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))   # bundled files: web/, built-in decoders
HERE = Path(sys.executable).resolve().parent if FROZEN else RES        # where YOUR files live: decoders/, data/
sys.path.insert(0, str(RES))

DESCRIPTION = """\
Starts a local web server and opens the explorer UI. Connect to a device (IP), browse
Class > Instance > Attribute, and view each attribute raw or through a decoder.
Reads by default; writes (Set_Attribute_Single) only after you tick Allow writes in the UI.
Custom decoders: JSON or Python files in the decoders folder (see decoders/).
"""


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog=Path(sys.argv[0]).name, description=DESCRIPTION,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8765, help="web UI port (default: 8765)")
    p.add_argument("--bind", default="127.0.0.1", help="web UI bind address (default: 127.0.0.1, local only)")
    p.add_argument("--decoders", default=str(HERE / "decoders"), metavar="DIR", help="your decoder folder")
    p.add_argument("--profile", default=str(HERE / "data" / "profile.json"), metavar="FILE",
                   help="where device names and decoder assignments are remembered")
    p.add_argument("--safe", action="store_true",
                   help="safe mode for fragile devices (e.g. a ROBOGUIDE virtual controller): nothing is probed, the tree shows exactly "
                        "the ranges you typed (keep them short) and the device is asked only when you select an attribute. Can also be switched in the UI.")
    p.add_argument("--no-browser", action="store_true", help="do not open the browser")
    a = p.parse_args(argv)

    import uvicorn
    from eipx.api import create_app
    from eipx.service import ExplorerService

    decoders = Path(a.decoders)
    if FROZEN and not decoders.exists() and (RES / "decoders").is_dir():
        shutil.copytree(RES / "decoders", decoders)          # first run of the exe: start with the example decoders
    service = ExplorerService(RES / "eipx" / "builtin_decoders", decoders, Path(a.profile), safe=a.safe)
    app = create_app(service, RES / "web")
    url = f"http://{a.bind}:{a.port}/"
    if not a.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    print(f"EtherNet/IP Explorer on {url}  (Ctrl+C to stop)")
    uvicorn.run(app, host=a.bind, port=a.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""EtherNet/IP Explorer: read-only CIP object browser in your web browser (cpppo + FastAPI)."""
import argparse
import sys
import threading
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

DESCRIPTION = """\
Starts a local web server and opens the explorer UI. Connect to a device (IP), browse
Class > Instance > Attribute, and view each attribute raw or through a decoder.
Read-only: it sends only Get_Attribute_Single / Get_Attributes_All / ListIdentity.
Custom decoders: JSON or Python files in the decoders folder (see decoders/).
"""


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="run_explorer.py", description=DESCRIPTION,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8765, help="web UI port (default: 8765)")
    p.add_argument("--bind", default="127.0.0.1", help="web UI bind address (default: 127.0.0.1, local only)")
    p.add_argument("--decoders", default=str(HERE / "decoders"), metavar="DIR", help="your decoder folder")
    p.add_argument("--profile", default=str(HERE / "data" / "profile.json"), metavar="FILE",
                   help="where device names and decoder assignments are remembered")
    p.add_argument("--no-browser", action="store_true", help="do not open the browser")
    a = p.parse_args(argv)

    import uvicorn
    from eipx.api import create_app
    from eipx.service import ExplorerService

    service = ExplorerService(HERE / "eipx" / "builtin_decoders", Path(a.decoders), Path(a.profile))
    app = create_app(service, HERE / "web")
    url = f"http://{a.bind}:{a.port}/"
    if not a.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    print(f"EtherNet/IP Explorer on {url}  (Ctrl+C to stop)")
    uvicorn.run(app, host=a.bind, port=a.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())

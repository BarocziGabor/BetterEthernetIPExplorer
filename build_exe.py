"""Build a single-file Windows exe:   python build_exe.py      ->  dist/EthernetIPExplorer.exe

Needs:  pip install -r requirements.txt -r requirements-build.txt
The exe is a console program (so --help and the log are visible) and takes the same options as run_explorer.py.
Your decoders/ and data/ live next to the exe (the example decoders are copied there on the first run).
"""
import sys
from pathlib import Path

import PyInstaller.__main__

HERE = Path(__file__).resolve().parent
SEP = ";" if sys.platform == "win32" else ":"

PyInstaller.__main__.run([
    str(HERE / "run_explorer.py"),
    "--name", "EthernetIPExplorer",
    "--onefile", "--console", "--noconfirm", "--clean",
    "--distpath", str(HERE / "dist"), "--workpath", str(HERE / "build"), "--specpath", str(HERE / "build"),
    "--add-data", f"{HERE / 'web'}{SEP}web",
    "--add-data", f"{HERE / 'eipx' / 'builtin_decoders'}{SEP}eipx/builtin_decoders",
    "--add-data", f"{HERE / 'decoders'}{SEP}decoders",
    "--collect-submodules", "uvicorn",
    "--collect-submodules", "cpppo",
    "--hidden-import", "eipx.decoding.declarative",
])

"""Makes the API source and the core package importable inside a Vercel function.

Vercel bundles only this folder, and installs workspace packages as links to the build machine,
so ``vercel_build.py`` copies ``cortexbi_core`` into ``_vendor/`` and this puts both on the path.
"""

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent

for _path in (_HERE / "_vendor", _HERE / "src"):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

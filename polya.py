#!/usr/bin/env python3
"""Compatibility entry point for python3 polya.py and checkout-local imports."""

import sys
from pathlib import Path

_SOURCE = Path(__file__).resolve().parent / "src"

if __name__ == "__main__":
    sys.path.insert(0, str(_SOURCE))
    from polya.cli.main import main

    raise SystemExit(main())
else:
    # Python started in the repository finds this file before src/polya.
    # Route submodule imports to the same package without modifying sys.path.
    __path__ = [str(_SOURCE / "polya")]

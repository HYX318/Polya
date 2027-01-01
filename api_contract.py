#!/usr/bin/env python3
"""Run Pólya from a source checkout without installing the package."""

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
    from polya.core.contracts.typescript import typescript
    from polya.core.paths import WEB

    (WEB / "contracts.d.ts").write_text(typescript(), encoding="utf-8")

"""Source-checkout paths shared by entry points, resources and versioned snapshots."""

from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parents[1]
RESOURCES = ROOT / "resources"
WEB = ROOT / "web"
STATIC = WEB / "static"


def source_files():
    """Enumerate executable Python sources without caches or local workspace data."""
    return sorted(
        path
        for path in PACKAGE.rglob("*.py")
        if path.is_file()
        and not path.is_symlink()
        and all(part.isidentifier() for part in path.relative_to(PACKAGE).with_suffix("").parts)
    )

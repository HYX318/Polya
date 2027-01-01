"""JSON persistence, deterministic fingerprints and UTC timestamps."""

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(data if isinstance(data, bytes) else encode(data).encode()).hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def store_json(path, value, *, indent=None):
    """Publish a complete JSON file atomically and sync its directory entry."""
    data = json.dumps(value, ensure_ascii=False, indent=indent).encode()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            f.write(data)
            if indent is not None:
                f.write(b"\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        raise
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_json(path, default=None):
    return read_json(path) if path.exists() else default

"""Atomic file writes: concurrent cases share `.cache/`, so a reader must never see a half-written file."""
import os
import uuid
from pathlib import Path


def write(path: Path, data: str | bytes) -> None:
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")  # unique per writer
    try:
        (tmp.write_bytes if isinstance(data, bytes) else tmp.write_text)(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

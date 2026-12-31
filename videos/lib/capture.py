"""`record()`: a screen recording around a block of a video scenario."""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ...lib.video import start_screencast


@contextmanager
def record(host: str, port: int, target_title: str, out_dir: Path, name: str, *, fps: int = 0) -> Iterator[None]:
    """Record the target whose title holds `target_title` while the block runs, then write
    `out_dir/name`. Drive the flow on another session, never on the recording one. Nothing is
    written when no frame came in. The frame rate defaults to `--video-fps`."""
    rec = start_screencast(host, port, target_title)
    try:
        yield
    finally:
        rec.save(out_dir / name, fps=fps or int(os.environ.get("DECKPROBE_VIDEO_FPS") or 10))

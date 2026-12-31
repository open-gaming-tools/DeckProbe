"""Screen recording: the target's own frames over a screencast, encoded to MP4 by a local ffmpeg.

Recording runs on its own connection and thread: `Session.call()` drops messages that do not
answer it, so frames arriving on a shared session would be lost. Raw frames go to a temporary
folder that is removed once the MP4 is written.
"""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from base64 import b64decode
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import mask
from .cdp import Session, WebSocketClosed, open_session, recv_message


class FfmpegNotFoundError(RuntimeError):
    pass


def _require_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise FfmpegNotFoundError("ffmpeg not found on PATH; recordings are encoded on this machine")
    return path


@dataclass
class Recording:
    """A screencast in progress, from `start_screencast()`. `save()` or `stop()` ends it."""

    session: Session
    frames_dir: Path
    frame_count: int = 0
    masked: List[str] = field(default_factory=list)
    _stop_event: threading.Event = field(default_factory=threading.Event)
    _thread: Optional[threading.Thread] = None
    _error: Optional[BaseException] = None

    def _run(self) -> None:
        self.session.sock.settimeout(0.5)
        while not self._stop_event.is_set():
            try:
                raw = recv_message(self.session.sock)
            except socket.timeout:
                continue
            except (OSError, WebSocketClosed) as e:
                self._error = e
                return
            self._frame(raw)

    def _frame(self, raw: bytes) -> None:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return
        if msg.get("method") == "Page.screencastFrame":
            self._keep(msg.get("params") or {})

    def _keep(self, params: Dict[str, Any]) -> None:
        if params.get("data"):
            self.frame_count += 1
            (self.frames_dir / f"frame_{self.frame_count:06d}.jpg").write_bytes(b64decode(params["data"]))
        if params.get("sessionId") is not None:
            # The ack is sent without reading its reply, which the recording loop would otherwise take.
            self.session.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]})

    def stop(self, settle_seconds: float = 1.0) -> int:
        """Stop the screencast; a frame already on its way still lands. Safe to call twice."""
        if self._thread is None:
            return self.frame_count
        time.sleep(settle_seconds)
        self._stop_event.set()
        self._thread.join(timeout=5.0)
        self._thread = None
        self._end_on_client()
        return self.frame_count

    def _end_on_client(self) -> None:
        for expression in ([mask.remove_expression()] if self.masked else []):
            _quietly(self.session.evaluate, expression)
        _quietly(self.session.call, "Page.stopScreencast", timeout=3.0)
        self.session.close()

    def save(self, out_path: Path, fps: int = 10) -> Optional[Path]:
        """Stop, encode the frames to `out_path` and remove them. None when no frame came in."""
        try:
            return encode_mp4(self.frames_dir, out_path, fps=fps) if self.stop() else None
        finally:
            shutil.rmtree(self.frames_dir, ignore_errors=True)


def _quietly(fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except (OSError, RuntimeError, TimeoutError):
        pass


def start_screencast(host: str, port: int, target_title: str, frames_dir: Optional[Path] = None, *,
                     max_width: int = 1280, max_height: int = 800, every_nth_frame: int = 1,
                     quality: int = 80) -> Recording:
    """Start streaming the frames of the target whose title holds `target_title`. Elements named
    in DECKPROBE_MASK_SELECTORS are blacked out for the whole recording."""
    frames = Path(frames_dir) if frames_dir else Path(tempfile.mkdtemp(prefix="deckprobe-frames-"))
    frames.mkdir(parents=True, exist_ok=True)
    session = open_session(host, port, target_title)
    chosen = mask.selectors()
    if chosen:
        session.evaluate(mask.add_expression(chosen))
    session.call("Page.startScreencast", {"format": "jpeg", "quality": quality, "maxWidth": max_width,
                                          "maxHeight": max_height, "everyNthFrame": every_nth_frame}, timeout=5.0)
    rec = Recording(session=session, frames_dir=frames, masked=chosen)
    rec._thread = threading.Thread(target=rec._run, daemon=True)
    rec._thread.start()
    return rec


def encode_mp4(frames_dir: Path, out_path: Path, fps: int = 10) -> Path:
    """Join `frame_NNNNNN.jpg` files into an MP4 with a local ffmpeg."""
    ffmpeg = _require_ffmpeg()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-y", "-framerate", str(fps), "-i", str(frames_dir / "frame_%06d.jpg"),
        # H.264 in yuv420p needs even dimensions, and the viewport may not have them.
        "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return out_path

"""A small test runner for flows on a live client. A test takes a `Context` and passes by
returning, fails by raising `AssertionError` and is skipped by raising `SkipTest`."""
from __future__ import annotations

import json
import subprocess
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ...screenshots.lib.cdp import Session, open_session
from ...screenshots.lib import nav, capture
from ...screenshots.lib.capture import BIGPICTURE_TITLE_SUBSTRING, QAM_TITLE_SUBSTRING
from ...lib.video import start_screencast, Recording, FfmpegNotFoundError


@dataclass
class Context:
    sjc: Session        # SharedJSContext: navigation, router, localStorage
    bp: Session         # Big Picture: the main window's DOM
    qam: Optional[Any]  # QuickAccess: the panel's DOM, opened by the suite once the panel is up
    host: str
    port: int
    out_dir: Path
    _recording: Optional[Recording] = field(default=None, repr=False)

    def eval(self, expr: str, return_by_value: bool = True, timeout: float = 8.0) -> Any:
        """Evaluate in the Big Picture window."""
        return self.bp.evaluate(expr, return_by_value=return_by_value, timeout=timeout)

    def eval_sjc(self, expr: str, return_by_value: bool = True, timeout: float = 8.0) -> Any:
        """Evaluate in SharedJSContext (Router, appStore, settings)."""
        return self.sjc.evaluate(expr, return_by_value=return_by_value, timeout=timeout)

    def eval_qam(self, expr: str, return_by_value: bool = True, timeout: float = 8.0) -> Any:
        """Evaluate in the QuickAccess target where the QAM panel renders."""
        if self.qam is None:
            return None
        return self.qam.evaluate(expr, return_by_value=return_by_value, timeout=timeout)

    def query(self, selector: str) -> Any:
        return self.eval(f"!!document.querySelector({json.dumps(selector)})")

    def text_of(self, selector: str) -> Optional[str]:
        return self.eval(
            f"(function(){{ const el = document.querySelector({json.dumps(selector)}); "
            "return el ? (el.textContent || '').trim() : null; })()"
        )

    def click(self, selector: str, settle_ms: int = 400) -> bool:
        ok = (
            self.eval(
                f"(function(){{ const el = document.querySelector({json.dumps(selector)}); "
                "if (!el) return false; el.click(); return true; })()"
            )
            is True
        )
        time.sleep(settle_ms / 1000.0)
        return ok

    def open_qam(self, settle_ms: int = 1500) -> None:
        nav.open_qam(self.sjc, settle_ms=settle_ms)

    def close_qam(self, settle_ms: int = 600) -> None:
        nav.close_qam(self.sjc, settle_ms=settle_ms)

    def navigate(self, route: str, settle_ms: int = 1500) -> None:
        nav.navigate(self.sjc, route, settle_ms=settle_ms)

    def screenshot_bp(self, name: str) -> Optional[Path]:
        return capture.capture_bigpicture(self.host, self.port, self.out_dir / name)

    def screenshot_qam(self, name: str) -> Optional[Path]:
        return capture.capture_qam(self.host, self.port, self.out_dir / name)

    def start_recording(self, target: str = "bp") -> None:
        """Record `target` ("bp" or "qam") on its own connection until `stop_recording(name)`. One
        recording at a time; a target that cannot be reached prints a warning and records nothing."""
        if self._recording is not None:
            raise RuntimeError("a recording is already in progress; call stop_recording() first")
        title = QAM_TITLE_SUBSTRING if target == "qam" else BIGPICTURE_TITLE_SUBSTRING
        try:
            self._recording = start_screencast(self.host, self.port, title)
        except (OSError, RuntimeError) as e:
            print(f"  WARN: could not start recording ({target}): {e}")

    def stop_recording(self, name: str, fps: int = 10) -> Optional[Path]:
        """Write the recording to `out_dir/name`; None, with a warning, when there is nothing to write."""
        rec, self._recording = self._recording, None
        if rec is None:
            return None
        try:
            path = rec.save(self.out_dir / name, fps=fps)
        except (FfmpegNotFoundError, OSError, subprocess.CalledProcessError) as e:
            print(f"  WARN: no video for {name}: {e}")
            return None
        print(f"  video: {path} ({rec.frame_count} frames)" if path else f"  (no frames for {name})")
        return path


@dataclass
class TestResult:
    suite: str
    name: str
    status: str  # "pass" | "fail" | "skip"
    duration_ms: int
    error: Optional[str] = None


@dataclass
class Suite:
    name: str
    tests: List[Tuple[str, Callable[[Context], None]]] = field(default_factory=list)

    def test(self, name: str):
        """Decorator: register a test function under the given name."""
        def deco(fn: Callable[[Context], None]) -> Callable[[Context], None]:
            self.tests.append((name, fn))
            return fn
        return deco


SUITES: Dict[str, Suite] = {}


def suite(name: str) -> Suite:
    """Get or create a Suite by name. Imports register tests via decorators."""
    s = SUITES.get(name)
    if s is None:
        s = Suite(name=name)
        SUITES[name] = s
    return s


class SkipTest(Exception):
    """Raise inside a test to mark it as skipped (environment not ready)."""


def _force_locale(sjc: Session, locale: str) -> None:
    """Call the project's DECKPROBE_LOCALE_HOOK, if it names one, with `locale`."""
    from ...lib import selectors

    hook = selectors.LOCALE_HOOK
    if not locale or not hook:
        return
    try:
        sjc.evaluate(f"globalThis[{json.dumps(hook)}]?.({json.dumps(locale)})")
    except (OSError, RuntimeError):
        pass


def _outcome(fn: Callable[[Context], None], ctx: Context) -> Tuple[str, Optional[str], str]:
    try:
        fn(ctx)
        return "pass", None, "PASS"
    except SkipTest as e:
        return "skip", str(e), "SKIP"
    except AssertionError as e:
        return "fail", str(e), "FAIL"
    except Exception:  # any other error fails the test and the suite goes on
        return "fail", traceback.format_exc(limit=3), "ERROR"


def _run_one_test(
    ctx: Context, suite_name: str, test_name: str, fn, record: Optional[str], video_fps: int
) -> TestResult:
    full = f"{suite_name}.{test_name}"
    if record:
        ctx.start_recording(record)
    started = time.time()
    try:
        status, error, label = _outcome(fn, ctx)
    finally:
        if record:
            ctx.stop_recording(f"{full}.mp4", fps=video_fps)
    print(f"{label} {full}" + (f" :: {error.strip().splitlines()[-1]}" if error else ""))
    return TestResult(suite_name, test_name, status, int((time.time() - started) * 1000), error)


def _selected(only: Optional[List[str]]):
    for s in SUITES.values():
        for name, fn in s.tests:
            full = f"{s.name}.{name}"
            if not only or any(full.startswith(o) or s.name == o for o in only):
                yield s.name, name, fn


def run(host: str, port: int, out_dir: Path, only: Optional[List[str]] = None,
        record: Optional[str] = None, video_fps: int = 10, locale: str = "") -> List[TestResult]:
    """Run the selected tests. With `record` ("bp" or "qam") every test is recorded to
    `out_dir/<suite>.<test>.mp4`; `locale` is set once before the first test."""
    sjc = open_session(host, port, "SharedJSContext")
    bp = open_session(host, port, "Big Picture")
    _force_locale(sjc, locale)
    ctx = Context(sjc=sjc, bp=bp, qam=None, host=host, port=port, out_dir=out_dir)
    try:
        return [_run_one_test(ctx, *test, record, video_fps) for test in _selected(only)]
    finally:
        for session in (sjc, bp, ctx.qam):
            if session is not None:
                session.close()

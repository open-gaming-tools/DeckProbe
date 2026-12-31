"""Run a snippet in the client and hand back its value.

A snippet is a JavaScript file holding one expression. It sees its arguments as `args`, and a
first line `// target: <alias>` names the target it is meant for.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import config
from .cdp import Session, list_targets, pick_target

SNIPPETS = Path(__file__).resolve().parent.parent / "snippets"
DEFAULT_TARGET = "sjc"
DEFAULT_MAX_BYTES = 1 << 20
_TARGET_LINE = re.compile(r"^//\s*target:\s*(\S+)")


class SnippetError(RuntimeError):
    """The snippet could not be found, or threw in the client."""


def folders() -> List[Path]:
    return [SNIPPETS, *config.path_list("DECKPROBE_SNIPPET_DIRS")]


def available() -> List[str]:
    names = set()
    for folder in folders():
        names.update(p.relative_to(folder).with_suffix("").as_posix() for p in folder.rglob("*.js"))
    return sorted(names)


def find(name: str) -> Path:
    """A path to a `.js` file, or a name such as `probe/smoke` looked up in the snippet folders."""
    given = Path(name)
    if given.suffix == ".js" and given.is_file():
        return given
    for folder in folders():
        candidate = folder / f"{name}.js"
        if candidate.is_file():
            return candidate
    raise SnippetError(f"no snippet named {name!r}; `run --list` shows them")


def default_target(source: str) -> str:
    match = _TARGET_LINE.match(source)
    return match.group(1) if match else DEFAULT_TARGET


def wrap(source: str, args: Dict[str, Any]) -> str:
    body = source.strip().rstrip(";")
    return f"((args) => (\n{body}\n))({json.dumps(args, ensure_ascii=False)})"


def bundled(name: str, **args: Any) -> str:
    """One of DeckProbe's own snippets, wrapped with these arguments and ready to evaluate."""
    return wrap((SNIPPETS / f"{name}.js").read_text(encoding="utf-8"), args)


def parse_args(pairs: Iterable[str]) -> Dict[str, Any]:
    """`key=value` pairs; a value that reads as JSON is taken as JSON, anything else as text."""
    args: Dict[str, Any] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise SnippetError(f"--arg takes key=value, not {pair!r}")
        args[key] = _value(value)
    return args


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def connect(target: str) -> Session:
    host, port = config.endpoint()
    targets = list_targets(host, port)
    found = pick_target(targets, target)
    if not found:
        titles = ", ".join(t.get("title", "?") for t in targets)
        raise SnippetError(f"no target matches {target!r}; open targets: {titles}")
    return Session.open(host, port, found)


def evaluate(session: Session, expression: str, max_bytes: Optional[int] = DEFAULT_MAX_BYTES,
             timeout: float = 15.0) -> Any:
    params = {"expression": expression, "returnByValue": True, "awaitPromise": True}
    reply = session.call("Runtime.evaluate", params, timeout=timeout, max_bytes=max_bytes)
    result = reply.get("result", {})
    if "exceptionDetails" in result:
        raise SnippetError(_thrown(result["exceptionDetails"]))
    return _decoded(result.get("result", {}).get("value"))


def _thrown(details: Dict[str, Any]) -> str:
    exception = details.get("exception") or {}
    return exception.get("description") or details.get("text") or "the snippet threw"


def _decoded(value: Any) -> Any:
    # Snippets that build their answer with JSON.stringify read the same as those returning objects.
    if isinstance(value, str) and value[:1] in "{[":
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            pass
    return value


def run(name: str, target: Optional[str] = None, args: Optional[Dict[str, Any]] = None,
        max_bytes: Optional[int] = DEFAULT_MAX_BYTES) -> Any:
    source = find(name).read_text(encoding="utf-8")
    session = connect(target or default_target(source))
    try:
        return evaluate(session, wrap(source, args or {}), max_bytes=max_bytes)
    finally:
        session.close()


def show(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)

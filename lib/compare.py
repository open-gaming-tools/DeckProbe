"""Compare two saved outputs of the same command, such as one read on two client builds."""
from __future__ import annotations

from typing import Any, Dict


def flatten(value: Any, prefix: str = "") -> Dict[str, Any]:
    """Every leaf of a JSON value by its path, as `a.b.0.c`."""
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):
        items = enumerate(value)
    else:
        return {prefix or ".": value}
    flat: Dict[str, Any] = {}
    for key, item in items:
        flat.update(flatten(item, f"{prefix}.{key}" if prefix else str(key)))
    return flat


def compare(before: Any, after: Any) -> Dict[str, Any]:
    old, new = flatten(before), flatten(after)
    changed = {k: {"before": old[k], "after": new[k]} for k in sorted(old.keys() & new.keys()) if old[k] != new[k]}
    return {
        "removed": {k: old[k] for k in sorted(old.keys() - new.keys())},
        "added": {k: new[k] for k in sorted(new.keys() - old.keys())},
        "changed": changed,
        "same": len(old.keys() & new.keys()) - len(changed),
    }

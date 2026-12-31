"""Mount time, longest frame gap and heap of a project's page, from a JSON config.

    {
      "name": "<your project>",
      "navigate": ["/library", "/library/home"],
      "mount_selector": ".your-card[data-foo]",
      "count_selectors": {"groups": "...", "cards": "...", "featured": "..."},
      "settings_cache_key": "your-settings-cache-v3",
      "settings_count_paths": ["groups"],
      "group_id_attribute": "data-group-id",
      "thresholds": {"mount_ms_warn": 3000, "mount_ms_fail": 6000, "frame_gap_warn": 50, "frame_gap_fail": 100}
    }

`count_selectors.shelves` and `shelf_id_attribute` are the earlier names of `groups` and
`group_id_attribute`, read until the next minor version.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import run
from .cdp import open_session
from .config import find_upwards

DEFAULT_THRESHOLDS = {"mount_ms_warn": 3000, "mount_ms_fail": 6000, "frame_gap_warn": 50, "frame_gap_fail": 100}
CONFIG_NAME = "perf-bench.config.json"
EARLIER_KEYS = {"groups": "shelves", "group_id_attribute": "shelf_id_attribute"}

_HEAP = """(() => {
  const mem = performance.memory;
  return {usedJSHeapMB: mem ? +(mem.usedJSHeapSize / 1048576).toFixed(2) : null};
})()"""


def find_config(path: Optional[str]) -> Path:
    candidates = [path, os.environ.get("DECKPROBE_PERF_BENCH_CONFIG"), os.environ.get("PERF_BENCH_CONFIG"), CONFIG_NAME,
                  find_upwards(CONFIG_NAME)]
    for candidate in filter(None, candidates):
        if Path(candidate).is_file():
            return Path(candidate)
    raise SystemExit("no perf config: pass --config, set DECKPROBE_PERF_BENCH_CONFIG or add perf_bench_config "
                     "to deckprobe.config.json")


def load_config(path: Optional[str]) -> Dict[str, Any]:
    found = find_config(path)
    config = json.loads(found.read_text(encoding="utf-8"))
    config["_source"] = str(found)
    return config


def _setting(block: Dict[str, Any], key: str, default: str = "") -> str:
    return block.get(key) or block.get(EARLIER_KEYS.get(key, "")) or default


def mount_expression(cfg: Dict[str, Any]) -> str:
    counts = cfg.get("count_selectors") or {}
    return run.bundled(
        "measure/mount",
        nav=cfg.get("navigate") or [],
        mount=cfg.get("mount_selector") or "body",
        groups=_setting(counts, "groups"),
        cards=counts.get("cards") or "",
        featured=counts.get("featured") or "",
    )


def scale_expression(cfg: Dict[str, Any]) -> str:
    counts = cfg.get("count_selectors") or {}
    values = {
        "group": _setting(counts, "groups"),
        "card": counts.get("cards") or "",
        "idAttr": _setting(cfg, "group_id_attribute", "id"),
        "key": cfg.get("settings_cache_key") or "",
        "paths": cfg.get("settings_count_paths") or [],
    }
    return f"""((a) => {{
  const els = a.group ? Array.from(document.querySelectorAll(a.group)) : [];
  const rendered = els.map((el) => ({{
    id: el.getAttribute(a.idAttr) || "?",
    cards: a.card ? el.querySelectorAll(a.card).length : 0,
    h: Math.round(el.getBoundingClientRect().height),
  }}));
  let configured = [];
  try {{
    if (a.key) {{
      const saved = JSON.parse(localStorage.getItem(a.key) || "{{}}");
      configured = a.paths.map((p) => {{
        const list = p.split(".").reduce((o, k) => (o ? o[k] : undefined), saved);
        return {{ path: p, count: Array.isArray(list) ? list.length : 0 }};
      }});
    }}
  }} catch (e) {{}}
  return {{ rendered, configured }};
}})({json.dumps(values)})"""


def _avg(values: List[float]) -> Optional[float]:
    return round(sum(values) / len(values), 1) if values else None


def _p90(values: List[float]) -> Optional[float]:
    return round(sorted(values)[int(len(values) * 0.9)], 1) if values else None


def _stats(values: List[float]) -> Dict[str, Any]:
    return {"avg": _avg(values), "p90": _p90(values), "all": values}


def _repeat(session, expression: str, runs: int) -> List[Dict[str, Any]]:
    results = []
    for i in range(runs):
        r = session.evaluate(expression, timeout=20) or {}
        print(f"[perf] {i + 1}/{runs}: mount={r.get('mountMs')}ms maxFrame={r.get('maxFrameGapMs')}ms "
              f"heap={r.get('usedJSHeapMB')}MB", flush=True)
        results.append(r)
        time.sleep(0.5)
    return results


def bench(cfg: Dict[str, Any], host: str, port: int, target: str, runs: int) -> Dict[str, Any]:
    session = open_session(host, port, target)
    try:
        baseline = session.evaluate(_HEAP, timeout=5) or {}
        scale = session.evaluate(scale_expression(cfg), timeout=10) or {}
        results = _repeat(session, mount_expression(cfg), runs)
    finally:
        session.close()
    rendered = scale.get("rendered", [])
    heaps = [r["usedJSHeapMB"] for r in results if r.get("usedJSHeapMB") is not None]
    return {
        "project": cfg.get("name", "unknown"),
        "host": host, "port": port, "target": target, "runs": runs,
        "scale": {
            "groups_rendered": len(rendered),
            "cards_rendered": sum(s.get("cards", 0) for s in rendered),
            "configured": scale.get("configured", []),
            "group_detail": rendered,
        },
        "mount_ms": _stats([r.get("mountMs", -1) for r in results]),
        "frame_gap_ms": _stats([r.get("maxFrameGapMs", 0) for r in results]),
        "heap_mb": {"baseline": baseline.get("usedJSHeapMB"), "after_avg": _avg(heaps)},
        "thresholds": {**DEFAULT_THRESHOLDS, **(cfg.get("thresholds") or {})},
    }


def grade(value: Optional[float], warn: float, fail: float) -> str:
    value = value or 0
    return "FAIL" if value > fail else "WARN" if value > warn else "OK"


def summary(data: Dict[str, Any]) -> str:
    thr, mount, frame, scale, heap = (data[k] for k in ("thresholds", "mount_ms", "frame_gap_ms", "scale", "heap_mb"))
    lines = [
        f"Perf: {data['project']}",
        f"  Scale : {scale['groups_rendered']} groups, {scale['cards_rendered']} items",
    ]
    lines += [f"  Config: {c['path']} = {c['count']}" for c in scale.get("configured", [])]
    lines.append(f"  Mount : [{grade(mount['avg'], thr['mount_ms_warn'], thr['mount_ms_fail'])}] "
                 f"avg={mount['avg']}ms p90={mount['p90']}ms (warn>{thr['mount_ms_warn']}ms)")
    lines.append(f"  Frames: [{grade(frame['avg'], thr['frame_gap_warn'], thr['frame_gap_fail'])}] "
                 f"longest gap avg={frame['avg']}ms p90={frame['p90']}ms (warn>{thr['frame_gap_warn']}ms)")
    if heap.get("baseline") is not None and heap.get("after_avg") is not None:
        lines.append(f"  Heap  : baseline={heap['baseline']}MB after={heap['after_avg']}MB")
    return "\n".join(lines)


def passed(data: Dict[str, Any]) -> bool:
    return (data["mount_ms"]["avg"] or 0) < data["thresholds"]["mount_ms_fail"]

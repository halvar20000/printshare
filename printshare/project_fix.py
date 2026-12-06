"""Repair project settings in a 3MF that OrcaSlicer's command line refuses.

Projects from Bambu Studio / MakerWorld (or other Orca versions) can carry values outside the bundled
OrcaSlicer's ranges, e.g. `raft_first_layer_expansion = -1`. The GUI clamps them silently; the CLI stops with
"Param values in 3mf/config error" (exit -18 / 238) and lists each value:

    raft_first_layer_expansion: -1 not in range [0, 3.40282e+38]

`out_of_range(log)` reads those lines, `clamp_project(src, dst, fixes)` writes a copy of the 3MF with each value
set to the nearest allowed one (project_settings.config and per-object overrides in model_settings.config);
every other byte of the archive stays as it is.
"""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

PROJECT = "Metadata/project_settings.config"
MODEL_SETTINGS = "Metadata/model_settings.config"

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_RANGE_RE = re.compile(rf"^\s*([a-z0-9_]+):\s*({_NUM})\s+not in range \[\s*({_NUM}),\s*({_NUM})\s*\]", re.M)


def out_of_range(log: str) -> dict[str, tuple[float, float]]:
    """Option → (min, max) for every value OrcaSlicer reported as out of range."""
    if "3mf/config error" not in log:
        return {}
    return {m[1]: (float(m[3]), float(m[4])) for m in _RANGE_RE.finditer(log)}


def _fmt(x: float) -> str:
    return str(int(x)) if x == int(x) else repr(x)


def _clamp(value: str, lo: float, hi: float) -> str:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return value
    if lo <= x <= hi:
        return value
    return _fmt(min(max(x, lo), hi))


def _clamp_any(value, lo: float, hi: float):
    if isinstance(value, list):
        return [_clamp_any(v, lo, hi) for v in value]
    if isinstance(value, str):
        return _clamp(value, lo, hi)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return min(max(value, lo), hi)
    return value


def clamp_project(src: Path, dst: Path, fixes: dict[str, tuple[float, float]]) -> list[str]:
    """Copy `src` to `dst` with the reported values clamped. Returns the options that changed ([] = nothing to
    do, `dst` is then not written)."""
    changed: set[str] = set()
    with zipfile.ZipFile(src) as zin:
        parts: dict[str, bytes] = {}
        for name in zin.namelist():
            key = name.lstrip("/")
            if key == PROJECT:
                try:
                    cfg = json.loads(zin.read(name))
                except ValueError:
                    continue
                for opt, (lo, hi) in fixes.items():
                    if opt in cfg:
                        new = _clamp_any(cfg[opt], lo, hi)
                        if new != cfg[opt]:
                            cfg[opt] = new
                            changed.add(opt)
                parts[name] = json.dumps(cfg, indent=4).encode()
            elif key == MODEL_SETTINGS:
                text = zin.read(name).decode("utf-8", "replace")
                for opt, (lo, hi) in fixes.items():
                    pat = re.compile(rf'(key="{re.escape(opt)}"\s+value=")([^"]*)(")')

                    def sub(m: re.Match, lo=lo, hi=hi, opt=opt) -> str:
                        new = _clamp(m[2], lo, hi)
                        if new != m[2]:
                            changed.add(opt)
                        return m[1] + new + m[3]
                    text = pat.sub(sub, text)
                parts[name] = text.encode("utf-8")
        if not changed:
            return []
        dst.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dst, "w") as zout:
            for info in zin.infolist():
                data = parts.get(info.filename)
                zout.writestr(info, data if data is not None else zin.read(info.filename))
    return sorted(changed)

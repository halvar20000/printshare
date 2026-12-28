"""Why did a Klipper print pause? (0.55.0)

Klipper only says `print_stats.state = "paused"`; the reason has to be put together (read from the COSMOS and AFC sources):
  1. sensors that pause the print by themselves and are still triggered: `gcode_button toolhead_tangle_detection`,
     `gcode_button toolhead_front_cover_detection` (COSMOS on the Centauri Carbon)
  2. Moonraker's console history, only messages from right before the pause: the sensor may be free again by now
  3. AFC's own error message while AFC is in its error state

The pause's start isn't in Klipper's status, so the time the printer was last seen printing is remembered per printer. The
answer is kept until the print goes on: pulling the filament out during a pause must not turn it into a "tangle".
"""
from __future__ import annotations

import re
from typing import Any

CODES = ("tangle", "cover", "runout", "error")
MARGIN_S = 60          # a pause takes a moment to show up in the state; the console message comes before it
MAX_TEXT = 300

_CONSOLE = (("tangle", re.compile(r"filament tangle detected", re.I)),
            ("cover", re.compile(r"front cover has fallen off", re.I)),
            ("runout", re.compile(r"\brefill filament\b|\brunout triggered\b|minimum weight threshold reached", re.I)))


def buttons(objects: list[str]) -> dict[str, str]:
    """{"tangle": "gcode_button …", "cover": …} as far as the printer has them."""
    out: dict[str, str] = {}
    for obj in objects:
        low = obj.lower()
        if low.startswith("gcode_button "):
            code = "tangle" if "tangle" in low else "cover" if "front_cover" in low else None
            if code:
                out.setdefault(code, obj)
    return out


def _clean(message: str) -> str:
    text = re.sub(r"<[^>]+>", "", message)
    text = re.sub(r"^\s*(?:!!|//)?\s*(?:echo:\s*)?", "", text)
    return re.sub(r"\s+", " ", text).strip()[:MAX_TEXT]


def _classify(message: str) -> str | None:
    return next((code for code, rx in _CONSOLE if rx.search(message)), None)


def from_console(entries: Any, since: float) -> dict[str, Any] | None:
    """The newest message that explains a pause, from Moonraker's `gcode_store` (printer's clock)."""
    for e in reversed(entries if isinstance(entries, list) else []):
        if not isinstance(e, dict) or e.get("type") != "response" or not isinstance(e.get("message"), str):
            continue
        if not isinstance(e.get("time"), (int, float)) or e["time"] < since - MARGIN_S:
            continue
        code = _classify(e["message"]) or ("error" if e["message"].lstrip().startswith("!!") else None)
        if code:
            return {"code": code, "text": _clean(e["message"])}
    return None


def from_status(st: dict[str, Any], found: dict[str, str]) -> dict[str, Any] | None:
    """A sensor that is triggered right now."""
    for code in ("cover", "tangle"):
        if (st.get(found.get(code, "")) or {}).get("state") == "PRESSED":
            return {"code": code, "text": None}
    return None


def from_afc(afc: Any) -> dict[str, Any] | None:
    if not isinstance(afc, dict) or afc.get("error_state") is not True:
        return None
    msg = afc.get("message") if isinstance(afc.get("message"), dict) else {}
    text = _clean(str(msg.get("message") or ""))
    if not text or msg.get("type") != "error":
        return None
    return {"code": _classify(text) or "error", "text": text}


def with_lane(reason: dict[str, Any], lanes: list[dict[str, Any]]) -> dict[str, Any]:
    """The slot concerned: the one named in the message, else the one in the toolhead. Not for the front cover."""
    lane = None
    if reason["code"] != "cover":
        text = reason.get("text") or ""
        lane = next((ln for ln in lanes if re.search(rf"(?<![\w-]){re.escape(str(ln['id']))}(?![\w-])", text)), None) \
            or next((ln for ln in lanes if ln.get("in_toolhead")), None)
    return {**reason, "lane": lane["id"] if lane else None, "material": lane.get("material") if lane else None}

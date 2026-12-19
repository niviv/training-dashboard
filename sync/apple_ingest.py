"""Receive Apple Health numbers sent by the iPhone shortcut and store them encrypted.

The shortcut POSTs to GitHub's repository_dispatch API (event type "apple_health") with:
  {"event_type": "apple_health",
   "client_payload": {"v": 1,
                      "day":   {"date": "YYYY-MM-DD", "steps": .., "active_kcal": .., "rhr": .., "hrv_sdnn": .., "weight": ..},
                      "night": {"date": "YYYY-MM-DD", "sleep_h": ..}}}
"day" is a whole day (usually yesterday); "night" is the sleep that ended on that date (usually today),
the same convention Garmin uses. Values may arrive as numbers or as text like "12034" or "7.2 hr".

Every value is checked against a plausible range; anything else is dropped. Prints only which
fields were stored, never values (public logs). Env: DASHBOARD_PASSWORD, GITHUB_EVENT_PATH.
"""
import json
import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build  # noqa: E402
import envload  # noqa: E402

# field -> (min, max, decimals)
RANGES = {
    "steps": (1, 200000, 0),        # 0 = the shortcut found no samples, not a real day
    "active_kcal": (1, 10000, 0),
    "rhr": (25, 150, 0),
    "hrv_sdnn": (5, 300, 0),
    "weight": (30, 250, 1),
    "sleep_h": (0, 16, 2),
}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
THOUSANDS_RE = re.compile(r"\d,\d{3}(?:\D|$)")


def to_number(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        t = v.replace("\u200f", "").replace("\u200e", "").strip()
        t = t.replace(",", "") if THOUSANDS_RE.search(t) else t.replace(",", ".")  # 12,034 vs 7,2
        m = NUM_RE.search(t)
        if m:
            return float(m.group())
    return None


def sleep_hours(v):
    """Shortcuts may give hours, minutes or seconds; normalise to hours."""
    x = to_number(v)
    if x is None:
        return None
    if x >= 1440:      # seconds
        return x / 3600
    if x > 24:         # minutes
        return x / 60
    return x


def clean_block(block, allowed):
    out = {}
    if not isinstance(block, dict):
        return None, out
    d = str(block.get("date", "")).strip()[:10]
    if not DATE_RE.match(d):
        return None, out
    try:
        day = date.fromisoformat(d)
    except ValueError:
        return None, out
    if not (date.today() - timedelta(days=60) <= day <= date.today() + timedelta(days=1)):
        return None, out
    for key in allowed:
        if key not in block:
            continue
        x = sleep_hours(block[key]) if key == "sleep_h" else to_number(block[key])
        lo, hi, nd = RANGES[key]
        if x is None or not (lo <= x <= hi):
            continue
        if key == "sleep_h" and x == 0:
            continue
        out[key] = round(x, nd) if nd else int(round(x))
    return d, out


def parse_payload(payload):
    """Return {date: {field: value}} from one shortcut payload."""
    days = {}
    if not isinstance(payload, dict):
        return days
    d, vals = clean_block(payload.get("day"), ["steps", "active_kcal", "rhr", "hrv_sdnn", "weight"])
    if d and vals:
        days.setdefault(d, {}).update(vals)
    n, vals = clean_block(payload.get("night"), ["sleep_h"])
    if n and vals:
        days.setdefault(n, {}).update(vals)
    return days


def store(days, site=build.SITE, password=None):
    password = password or envload.get("DASHBOARD_PASSWORD")
    box, data, _ = build.load_store(site, password)
    before = json.dumps(data.get("apple", {}), sort_keys=True)
    data["apple"] = build.merge_well(data.get("apple", {}), days)
    if json.dumps(data["apple"], sort_keys=True) == before:
        return False
    build._write_json(site / "data.enc.json", box.encrypt(data))
    return True


def main():
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path or not Path(path).exists():
        raise SystemExit("No GITHUB_EVENT_PATH: this runs from the apple_health workflow.")
    event = json.loads(Path(path).read_text(encoding="utf-8"))
    days = parse_payload(event.get("client_payload") or {})
    if not days:
        raise SystemExit("Nothing usable in the payload (no valid date or values). Check the shortcut.")
    fields = sorted({k for v in days.values() for k in v})
    changed = store(days)
    print(f"Apple Health: {len(days)} day(s), fields: {', '.join(fields)}; changed={changed}")


if __name__ == "__main__":
    main()

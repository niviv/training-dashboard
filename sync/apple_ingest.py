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
from datetime import date, datetime, timedelta, timezone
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


MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}

# Accepted key spellings (lowercase, spaces/underscores removed) -> our field
ALIASES = {
    "steps": "steps", "step": "steps", "stepcount": "steps", "צעדים": "steps",
    "activekcal": "active_kcal", "activeenergy": "active_kcal", "activecalories": "active_kcal", "calories": "active_kcal",
    "kcal": "active_kcal", "קלוריות": "active_kcal",
    "rhr": "rhr", "restinghr": "rhr", "restingheartrate": "rhr", "דופקמנוחה": "rhr",
    "hrvsdnn": "hrv_sdnn", "hrv": "hrv_sdnn", "heartratevariability": "hrv_sdnn",
    "weight": "weight", "bodymass": "weight", "משקל": "weight",
    "sleeph": "sleep_h", "sleep": "sleep_h", "sleephours": "sleep_h", "sleepanalysis": "sleep_h", "שינה": "sleep_h",
}
SUM_FIELDS = {"steps", "active_kcal", "sleep_h"}


def local_today():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Jerusalem")).date()
    except Exception:  # no tz database: Israel is UTC+2 or +3, +2 is close enough for a date
        return (datetime.now(timezone.utc) + timedelta(hours=2)).date()


def parse_date(v):
    """YYYY-MM-DD anywhere in the text, D/M/YYYY, D.M.YYYY, 'Dec 18, 2026' or '18 Dec 2026'. None if not found."""
    if not isinstance(v, str):
        return None
    t = v.strip()
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    try:
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
        m = re.search(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", t)
        if m:
            return date(int(m[3]), int(m[2]), int(m[1]))
        m = re.search(r"([A-Za-z]{3})[a-z]*\.? (\d{1,2}),? (\d{4})", t) or None
        if m:
            return date(int(m[3]), MONTHS[m[1].lower()], int(m[2]))
        m = re.search(r"(\d{1,2}) ([A-Za-z]{3})[a-z]*\.? (\d{4})", t)
        if m:
            return date(int(m[3]), MONTHS[m[2].lower()], int(m[1]))
    except (ValueError, KeyError):
        return None
    return None


def as_dict(v):
    """Shortcuts sometimes sends a nested dictionary as JSON text."""
    if isinstance(v, dict):
        return v
    if isinstance(v, str) and v.strip().startswith("{"):
        try:
            x = json.loads(v)
            return x if isinstance(x, dict) else None
        except ValueError:
            return None
    return None


def value_of(field, v):
    """A number from a number, text, or a list of them (sum for totals, average otherwise)."""
    conv = sleep_hours if field == "sleep_h" else to_number
    if isinstance(v, list):
        xs = [x for x in (to_number(i) for i in v) if x is not None]
        if not xs:
            return None
        total = sum(xs) if field in SUM_FIELDS else (xs[-1] if field == "weight" else sum(xs) / len(xs))
        return conv(total)
    return conv(v)


def clean_block(block, allowed, default_day):
    """Return (YYYY-MM-DD, {field: value}). A missing or unreadable date falls back to default_day."""
    out = {}
    block = as_dict(block)
    if block is None:
        return None, out
    day = None
    for k, v in block.items():
        if str(k).strip().lower() == "date":
            day = parse_date(v)
    day = day or default_day
    today = local_today()
    if not (today - timedelta(days=60) <= day <= today + timedelta(days=1)):
        return None, out
    for k, v in block.items():
        field = ALIASES.get(re.sub(r"[\s_\-]", "", str(k).lower()))
        if field not in allowed or field in out:
            continue
        x = value_of(field, v)
        lo, hi, nd = RANGES[field]
        if x is None or not (lo <= x <= hi):
            continue
        if field == "sleep_h" and x == 0:
            continue
        out[field] = round(x, nd) if nd else int(round(x))
    return day.isoformat(), out


DAY_FIELDS = ["steps", "active_kcal", "rhr", "hrv_sdnn", "weight"]


def parse_payload(payload):
    """Return {date: {field: value}} from one shortcut payload.

    Expected: {"day": {...}, "night": {...}}. Also accepted: the same fields flat at the top level
    (day fields count for yesterday, sleep for today), and nested dictionaries sent as JSON text.
    """
    days = {}
    payload = as_dict(payload)
    if payload is None:
        return days
    today = local_today()
    yday = today - timedelta(days=1)
    blocks = []
    for k, v in payload.items():
        name = str(k).strip().lower()
        if name == "day":
            blocks.append((v, DAY_FIELDS, yday))
        elif name == "night":
            blocks.append((v, ["sleep_h"], today))
    flat = {k: v for k, v in payload.items() if str(k).strip().lower() not in ("day", "night", "v")}
    if flat:
        blocks.append((flat, DAY_FIELDS, yday))
        blocks.append((flat, ["sleep_h"], today))
    for block, allowed, default in blocks:
        d, vals = clean_block(block, allowed, default)
        if d and vals:
            days.setdefault(d, {}).update({k: v for k, v in vals.items() if k not in days.get(d, {})})
    return days


def shape(v, depth=0):
    """Describe the payload without any values: key names and value types only (public logs)."""
    if isinstance(v, dict) and depth < 3:
        parts = []
        for k, x in v.items():
            label = str(k)[:24]
            if label.strip().lower() == "date":
                parts.append(f"{label}:{type(x).__name__}({'readable' if parse_date(x) else 'unreadable'} date)")
            else:
                parts.append(f"{label}:{shape(x, depth + 1)}")
        return "{" + ", ".join(parts) + "}"
    if isinstance(v, list):
        return f"list[{len(v)}]"
    if isinstance(v, str):
        kind = "number-text" if to_number(v) is not None else "text"
        return f"{kind}"
    return type(v).__name__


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
    payload = event.get("client_payload") or {}
    print("Payload shape (names and types only): " + shape(payload))
    days = parse_payload(payload)
    if not days:
        raise SystemExit("Nothing usable in the payload (no field with a plausible value). Check the shortcut.")
    fields = sorted({k for v in days.values() for k in v})
    changed = store(days)
    print(f"Apple Health: {len(days)} day(s), fields: {', '.join(fields)}; changed={changed}")


if __name__ == "__main__":
    main()

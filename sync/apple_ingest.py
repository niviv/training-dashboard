"""Receive Apple Health numbers sent by the iPhone shortcut and store them encrypted.

The shortcut POSTs to GitHub's repository_dispatch API (event type "apple_health") with:
  {"event_type": "apple_health",
   "client_payload": {"v": 1,
                      "day":   {"date": "YYYY-MM-DD", "steps": .., "active_kcal": .., "rhr": .., "hrv_sdnn": .., "weight": ..},
                      "night": {"date": "YYYY-MM-DD", "sleep_h": ..}}}
"night" is the sleep that ended on that date (usually today), the same convention Garmin uses.
Values may arrive as numbers or as text like "12034" or "7.2 hr".

Several days at once (Find Health Samples, last 7 days, Group by Day): the same keys, one line per day:
  "day": {"date": "Dec 21, 2026\nDec 22, 2026", "steps": "5321\n8790"}
"Group by Minute" (best) or Hour instead of Day works the same way with one line per minute that has data ("Dec 21, 2026
at 3:05 PM"). They are kept in data["apple_h"][day][field], as [[minute of the day, number], ...] or, when all lines are
on the hour, as [24 numbers], so wear.py can use the iPhone only while the watch was off.
Each metric may bring its own dates as "<metric>_dates" when the days differ.
Several lines with a single date are raw samples of that one day, and are summed.

For every day we also keep when it was read (data["apple_meta"][day], local time), because a reading
taken at 10:30 is only part of a day and must not be compared with Garmin's full day.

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
import wear  # noqa: E402

# field -> (min, max, decimals)
RANGES = {
    "steps": (1, 200000, 0),        # 0 = the shortcut found no samples, not a real day
    "active_kcal": (1, 10000, 0),
    "rhr": (25, 150, 0),
    "hrv_sdnn": (5, 300, 0),
    "weight": (30, 250, 1),
    "sleep_h": (0, 16, 2),
    "km": (0.01, 200, 2),
    "flights": (1, 500, 0),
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
    "km": "km", "distance": "km", "distancekm": "km", "walkingrunningdistance": "km", "מרחק": "km",
    "flights": "flights", "flightsclimbed": "flights", "floors": "flights", "stairs": "flights", "קומות": "flights",
}
SUM_FIELDS = {"steps", "active_kcal", "sleep_h", "km", "flights"}
MIN_GAP_MIN = 15       # automations may fire often; closer readings with a tiny change are not stored


def local_today():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Jerusalem")).date()
    except Exception:  # no tz database: Israel is UTC+2 or +3, +2 is close enough for a date
        return (datetime.now(timezone.utc) + timedelta(hours=2)).date()


HE_MONTHS = {m: i + 1 for i, m in enumerate("ינו פבר מרץ אפר מאי יונ יול אוג ספט אוק נוב דצמ".split())}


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
        m = re.search(r"(\d{1,2}) ב?([א-ת]{3})[א-ת]*\S? (\d{4})", t)
        if m:
            return date(int(m[3]), HE_MONTHS[m[2]], int(m[1]))
    except (ValueError, KeyError):
        return None
    return None


HOUR_RE = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?::\d{2})?\s*(?:([AaPp])\.?[Mm])?")


def parse_minute(v):
    """The minute of the day (0-1439) of a date text such as 'Dec 21, 2026 at 3:00 PM' or '2026-12-21T15:00'. None without a time."""
    m = HOUR_RE.search(v) if isinstance(v, str) else None
    if not m:
        return None
    h = int(m[1])
    if m[3] or "אחה" in v or "לפנה" in v:
        h = h % 12 + (12 if (m[3] or "").lower() == "p" or "אחה" in v else 0)
    return h * 60 + int(m[2]) if h < 24 and int(m[2]) < 60 else None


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


def lines_of(v):
    """Shortcuts turns a list of samples into text with one line per sample; give back the list."""
    if isinstance(v, list):
        return v
    if isinstance(v, str) and "\n" in v.strip():
        return [x for x in (t.strip() for t in v.strip().splitlines()) if x]
    return None


def value_of(field, v):
    """A number from a number, text, or a list of them (sum for totals, average otherwise)."""
    conv = sleep_hours if field == "sleep_h" else to_number
    v = lines_of(v) or v
    if isinstance(v, list):
        xs = [x for x in (to_number(i) for i in v) if x is not None]
        if not xs:
            return None
        total = sum(xs) if field in SUM_FIELDS else (xs[-1] if field == "weight" else sum(xs) / len(xs))
        return conv(total)
    return conv(v)


def in_window(day):
    today = local_today()
    return today - timedelta(days=60) <= day <= today + timedelta(days=1)


def checked(field, x):
    """The rounded value if it is plausible, else None."""
    lo, hi, nd = RANGES[field]
    if x is None or not (lo <= x <= hi) or (field == "sleep_h" and x == 0):
        return None
    return round(x, nd) if nd else int(round(x))


def clean_block(block, allowed, default_day):
    """Return {YYYY-MM-DD: {field: value}}. A missing or unreadable date falls back to default_day."""
    out = {}
    block = as_dict(block)
    if block is None:
        return out
    norm = {re.sub(r"[\s_\-]", "", str(k).lower()): v for k, v in block.items()}
    shared = norm.get("date", norm.get("dates"))
    for k, v in norm.items():
        field = ALIASES.get(k)
        if field not in allowed:
            continue
        dates = norm.get(k + "dates", norm.get(k + "date", shared))
        dlines, vlines = lines_of(dates), lines_of(v)
        if dlines and len(dlines) > 1:                  # one value per day
            if not vlines or len(vlines) != len(dlines):
                continue                                # cannot tell which value belongs to which day
            per_day = {}
            for dt, val in zip(dlines, vlines):
                d = parse_date(dt)
                if d:
                    per_day.setdefault(d, []).append(val)
            pairs = [(d, value_of(field, vals)) for d, vals in per_day.items()]
        else:
            pairs = [(parse_date(dlines[0] if dlines else dates) or default_day, value_of(field, v))]
        for day, x in pairs:
            x = checked(field, x) if in_window(day) else None
            if x is not None:
                out.setdefault(day.isoformat(), {}).setdefault(field, x)
    return out


DAY_FIELDS = ["steps", "active_kcal", "rhr", "hrv_sdnn", "weight", "km", "flights"]


def parse_hours(payload):
    """{date: {field: [[minute, number], ...] or [24 numbers]}} for metrics sent by the minute (or as raw samples)
    or by the hour. Daily lines all start at 00:00 and are left out."""
    out = {}
    payload = as_dict(payload) or {}
    block = next((as_dict(v) for k, v in payload.items() if str(k).strip().lower() == "day"), None) or payload
    norm = {re.sub(r"[\s_\-]", "", str(k).lower()): v for k, v in block.items()}
    shared = norm.get("date", norm.get("dates"))
    for k, v in norm.items():
        field = ALIASES.get(k)
        if field not in wear.FIELDS:
            continue
        dlines, vlines = lines_of(norm.get(k + "dates", norm.get(k + "date", shared))), lines_of(v)
        if not dlines or not vlines or len(dlines) != len(vlines):
            continue
        rows = [(parse_date(d), parse_minute(d), to_number(x)) for d, x in zip(dlines, vlines)]
        if not any(t for _, t, _ in rows):
            continue
        by_hour, sums = not any((t or 0) % 60 for _, t, _ in rows), {}
        for d, t, x in rows:
            if d and t is not None and x is not None and x >= 0 and in_window(d):
                day = sums.setdefault(d.isoformat(), {})
                day[t] = day.get(t, 0) + x
        for d, day in sums.items():
            if sum(day.values()) <= RANGES[field][1]:
                out.setdefault(d, {})[field] = ([round(day.get(h * 60, 0), 3) for h in range(24)] if by_hour
                                                else [[t, round(x, 3)] for t, x in sorted(day.items()) if x])
    return out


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
        for d, vals in clean_block(block, allowed, default).items():
            days.setdefault(d, {}).update({k: v for k, v in vals.items() if k not in days.get(d, {})})
    return days


def shape(v, depth=0):
    """Describe the payload without any values: key names and value types only (public logs)."""
    if isinstance(v, dict) and depth < 3:
        parts = []
        for k, x in v.items():
            label = re.sub(r"[^\w .-]", "", str(k))[:24]
            if "date" in label.strip().lower():
                ls = lines_of(x)
                ok = parse_date(ls[0] if ls else x)
                parts.append(f"{label}:{type(x).__name__}({'readable' if ok else 'unreadable'} date{f', {len(ls)} lines' if ls else ''})")
            else:
                parts.append(f"{label}:{shape(x, depth + 1)}")
        return "{" + ", ".join(parts) + "}"
    if isinstance(v, list):
        return f"list[{len(v)}]"
    if isinstance(v, str):
        ls = lines_of(v)
        if not v.strip():
            return "empty-text"
        kind = "number-text" if to_number(ls[0] if ls else v) is not None else "text"
        return f"{kind}({len(ls)} lines)" if ls else kind
    return type(v).__name__


def local_now():
    import readiness
    return readiness.local_now().replace(second=0, microsecond=0)


def drop_cut_day(days, hours, stored):
    """"The last day / 3 days" may start at this hour and not at midnight, so the first day sent can be cut.
    Its totals count only when they are not lower than what is stored: a day's count never goes down."""
    first = min(days, default=None)
    if len(days) < 2 or first not in stored:
        return days, hours
    cut = {f for f, v in days[first].items() if f in SUM_FIELDS and v < stored[first].get(f, 0)}
    clean = lambda x: {d: r for d, v in x.items() if (r := {f: y for f, y in v.items() if d != first or f not in cut})}
    return clean(days), clean(hours)


def merge_reading(stored, meta, days, now):
    """Merge one reading (the latest reading wins). Returns (apple, meta, worth_saving).

    meta[day] = local time of the last reading that counted for that day. The first reading made on a later
    date closes the day: its total is final.
    """
    apple, meta = {d: dict(v) for d, v in stored.items()}, dict(meta)
    stamp, worth = now.isoformat(timespec="minutes"), False
    for d, vals in days.items():
        old, prev = apple.get(d, {}), meta.get(d)
        still_open = not prev or prev[:10] <= d
        closing = still_open and d < stamp[:10]
        moved = any(old.get(k) is None or abs(v - old[k]) > max(1, 0.02 * old[k]) for k, v in vals.items())
        waited = still_open and (not prev or (now - datetime.fromisoformat(prev)).total_seconds() >= MIN_GAP_MIN * 60)
        if not (closing or moved or waited):
            continue
        worth = True
        apple[d] = {**old, **vals}
        if still_open:
            meta[d] = stamp
    return apple, meta, worth


def store(days, site=build.SITE, password=None, now=None, hours=None):
    password = password or envload.get("DASHBOARD_PASSWORD")
    box, data, _ = build.load_store(site, password)
    days, hours = drop_cut_day(days, hours or {}, data.get("apple", {}))
    apple, meta, worth = merge_reading(data.get("apple", {}), data.get("apple_meta", {}), days, now or local_now())
    old_h = data.get("apple_h", {})
    new_h = {d: {**old_h.get(d, {}), **v} for d, v in hours.items()}
    worth = worth or any(d not in old_h for d in new_h)
    if not worth:
        return False
    data["apple"], data["apple_meta"], data["apple_h"] = apple, meta, {**old_h, **new_h}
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
    hours = parse_hours(payload)
    changed = store(days, hours=hours)
    # Notices can be read without signing in to GitHub, so a wrong shortcut can be diagnosed. Names and counts only.
    print("::notice title=Payload shape::" + shape(payload))
    print(f"::notice title=Stored::{len(days)} day(s), fields: {', '.join(fields)}; with time of day: {', '.join(sorted({k for v in hours.values() for k in v})) or 'no'}")
    print(f"Apple Health: {len(days)} day(s), fields: {', '.join(fields)}; "
          f"with time of day: {', '.join(sorted({k for v in hours.values() for k in v})) or 'no'}; changed={changed}")


if __name__ == "__main__":
    main()

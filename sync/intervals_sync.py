"""Pull activities, wellness and streams from Intervals.icu and turn them into compact rows.

Standard library only. Import it (build.py does); the CLI is for local debugging only and
refuses to print data inside GitHub Actions, whose logs are public for a public repo.

Usage (local):  py sync/intervals_sync.py <days>
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import envload  # noqa: E402
import shoes  # noqa: E402
import signs  # noqa: E402

BASE = "https://intervals.icu/api/v1"
USER_AGENT = "training-dashboard/1.0"  # Cloudflare blocks the default Python-urllib agent (error 1010)

# Row layout. The key is the first two fields: "YYYY-MM-DD HH:MM|sport".
FIELDS = [
    "start", "sport", "virtual", "cat", "name", "min", "km", "elev", "load", "hr",
    "pace", "np", "if", "ef", "dec", "temp", "z12", "eftp", "gap", "hrx",
]
# np/ef/dec/eftp come from power; Intervals leaves them empty for runs unless it analyses running power.
# gap = grade-adjusted pace (runs). hrx = max heart rate of the workout.

SPORT = {
    "Run": "R", "TrailRun": "R", "VirtualRun": "R",
    "Ride": "B", "VirtualRide": "B", "GravelRide": "B", "MountainBikeRide": "B", "EBikeRide": "B",
    "Swim": "S", "OpenWaterSwim": "S",
    "Walk": "W", "Hike": "W",
}


class IntervalsError(Exception):
    pass


def api_get(path, params=None, api_key=None, retries=3, body=None, method=None):
    api_key = api_key or envload.get("INTERVALS_API_KEY")
    query = "&".join(f"{k}={v}" for k, v in (params or {}).items())
    url = f"{BASE}{path}" + (f"?{query}" if query else "")
    auth = base64.b64encode(f"API_KEY:{api_key}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}", "User-Agent": USER_AGENT}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method or ("POST" if data else "GET"))
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise IntervalsError(f"HTTP {e.code} (key or athlete id refused)")
            if (e.code == 429 or e.code >= 500) and attempt < retries:
                time.sleep(3 * attempt)
                continue
            raise IntervalsError(f"HTTP {e.code} on {path.split('?')[0]}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < retries:
                time.sleep(3 * attempt)
                continue
            raise IntervalsError(f"network error: {getattr(e, 'reason', e)}")


# ---------- shaping ----------

def _num(v, nd=0):
    if v is None or v == "":
        return ""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return ""
    if nd == 0:
        return str(int(round(v)))
    return f"{v:.{nd}f}".rstrip("0").rstrip(".")


def _mmss(sec):
    sec = int(round(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def pace_str(sport, speed_ms):
    if not speed_ms:
        return ""
    if sport in ("R", "W"):
        return _mmss(1000 / speed_ms)  # min/km
    if sport == "S":
        return _mmss(100 / speed_ms)  # min/100 m
    if sport == "B":
        return _num(speed_ms * 3.6, 1)  # km/h
    return ""


def zone_share_12(zone_times):
    """Percent of HR-zone time spent in Z1+Z2. Accepts a list of seconds or of {secs: ..} dicts."""
    if not zone_times:
        return None
    secs = [z.get("secs", 0) if isinstance(z, dict) else (z or 0) for z in zone_times]
    total = sum(secs)
    if total <= 0:
        return None
    return 100 * sum(secs[:2]) / total


def classify(sport, name, minutes, z12, intensity):
    """Rough category so the app compares like with like. Tuned later on real data."""
    n = (name or "").lower()
    if sport not in ("R", "B"):
        return ""
    if any(w in n for w in ("race", "מרוץ", "תחרות", "parkrun")):
        return "race"
    if any(w in n for w in ("interval", "workout", "אינטרוול", "repeat", "fartlek")):
        return "int"
    if minutes >= (90 if sport == "R" else 150):
        return "long"
    if z12 is not None and z12 >= 75:
        return "easy"
    if intensity is not None and intensity < 0.75:
        return "easy"
    return "tempo"


def activity_key(act):
    start = (act.get("start_date_local") or "")[:16].replace("T", " ")
    sport = SPORT.get(act.get("type") or "", "O")
    return f"{start}|{sport}"


def to_row(act):
    """Return (key, row) for one Intervals activity."""
    typ = act.get("type") or ""
    sport = SPORT.get(typ, "O")
    start = (act.get("start_date_local") or "")[:16].replace("T", " ")
    minutes = (act.get("moving_time") or act.get("elapsed_time") or 0) / 60
    z12 = zone_share_12(act.get("icu_hr_zone_times"))
    intensity = act.get("icu_intensity")
    if intensity is not None and intensity > 3:  # Intervals reports IF as a percent
        intensity = intensity / 100
    virtual = "1" if (typ.startswith("Virtual") or act.get("trainer")) else ""
    name = (act.get("name") or "").replace("|", "/").replace("\n", " ").strip()
    eftp = next((act.get(k) for k in ("icu_eftp", "icu_pm_ftp", "icu_rolling_ftp") if act.get(k)), None)
    values = {
        "start": start,
        "sport": sport,
        "virtual": virtual,
        "cat": classify(sport, name, minutes, z12, intensity),
        "name": name,
        "min": _num(minutes),
        "km": _num((act.get("distance") or 0) / 1000, 2) if act.get("distance") else "",
        "elev": _num(act.get("total_elevation_gain")),
        "load": _num(act.get("icu_training_load")),
        "hr": _num(act.get("average_heartrate")),
        "pace": pace_str(sport, act.get("average_speed")),
        "np": _num(act.get("icu_weighted_avg_watts")),
        "if": _num(intensity, 2),
        "ef": _num(act.get("icu_efficiency_factor"), 2),
        "dec": _num(act.get("decoupling"), 1),
        "temp": _num(act.get("average_temp")),
        "z12": _num(z12),
        "eftp": _num(eftp),
        "gap": pace_str(sport, act.get("gap")) if sport in ("R", "W") else "",
        "hrx": _num(act.get("max_heartrate")),
    }
    return f"{start}|{sport}", "|".join(values[f] for f in FIELDS)


WELL_MAP = {
    "ctl": ("ctl", 1), "atl": ("atl", 1), "rampRate": ("ramp", 1),
    "restingHR": ("rhr", 0), "hrv": ("hrv", 0), "hrvSDNN": ("sdnn", 0),
    "sleepScore": ("ss", 0), "sleepQuality": ("sq", 0), "avgSleepingHR": ("shr", 0),
    "weight": ("w", 1), "bodyFat": ("bf", 1), "steps": ("steps", 0), "readiness": ("rd", 0),
    "spO2": ("spo2", 0), "vo2max": ("vo2", 1), "stress": ("stress", 0),
    # morning check-in in the Intervals app, 1 (best) .. 4 (worst); "stress" above is the same kind
    "soreness": ("sore", 0), "fatigue": ("fat", 0), "mood": ("mood", 0), "motivation": ("motiv", 0),
}


def well_compact(w):
    out = {}
    for src, (dst, nd) in WELL_MAP.items():
        v = w.get(src)
        if v is not None:
            out[dst] = round(float(v), nd) if nd else int(round(float(v)))
    log = signs.parse_log(w.get("comments"))     # only the app's own line; other comments are not kept
    if log is not None:
        out["log"] = log
    if w.get("sleepSecs"):
        out["sleep"] = round(w["sleepSecs"] / 3600, 2)
    for s in w.get("sportInfo") or []:
        if s.get("eftp") and s.get("type") in ("Ride", "Run"):
            out["eftp_" + SPORT[s["type"]]] = int(round(s["eftp"]))
    return out


def downsample(streams, step=10):
    """Intervals streams -> {"t": [...], "hr": [...], "v": [...], "w": [...]} every `step` seconds."""
    by_type = {s.get("type"): s.get("data") or [] for s in streams or []}
    t = by_type.get("time") or []
    if not t:
        return None
    idx, next_t = [], 0
    for i, ti in enumerate(t):
        if ti is not None and ti >= next_t:
            idx.append(i)
            next_t = ti + step
    out = {"t": [t[i] for i in idx]}
    for src, dst, nd in (("heartrate", "hr", 0), ("velocity_smooth", "v", 2), ("watts", "w", 0)):
        data = by_type.get(src)
        if data and any(x is not None for x in data):
            vals = [data[i] if i < len(data) else None for i in idx]
            out[dst] = [None if x is None else (round(x, nd) if nd else int(round(x))) for x in vals]
    return out


# ---------- fetching ----------

def fetch(days, api_key=None, athlete=None):
    """Return {"rows": {key: row}, "ids": {key: id}, "well": {date: {...}}, "skipped_strava": n}."""
    api_key = api_key or envload.get("INTERVALS_API_KEY")
    athlete = athlete or envload.get("INTERVALS_ATHLETE_ID")
    newest = date.today() + timedelta(days=1)
    params = {"oldest": (date.today() - timedelta(days=days)).isoformat(), "newest": newest.isoformat()}

    acts = api_get(f"/athlete/{athlete}/activities", params, api_key) or []
    present = sorted({k for a in acts for k, v in a.items() if v not in (None, "", [], {})})
    # Units check without printing values: gap should be a speed close to average_speed.
    pairs = [(a["gap"], a["average_speed"]) for a in acts if a.get("gap") and a.get("average_speed")]
    gap_ok = sum(1 for g, v in pairs if 0.6 < g / v < 1.6)
    rows, ids, skipped = {}, {}, 0
    for a in acts:
        if a.get("source") == "STRAVA" and not a.get("moving_time"):
            skipped += 1  # Strava terms: the API returns these empty
            continue
        if not a.get("start_date_local"):
            continue
        key, row = to_row(a)
        rows[key] = row
        ids[key] = a.get("id")

    well = {}
    for w in api_get(f"/athlete/{athlete}/wellness", params, api_key) or []:
        day = w.get("id")
        if day:
            c = well_compact(w)
            if c:
                well[day] = c
    return {"rows": rows, "ids": ids, "well": well, "skipped_strava": skipped, "present_keys": present,
            "gap_check": f"{gap_ok}/{len(pairs)}"}


PLAN_PREFIX = "td-"  # external_id of workouts this app writes to the calendar: td-YYYY-MM-DD
EVENT_CATS = {"WORKOUT", "RACE_A", "RACE_B", "RACE_C", "RACE"}


def event_compact(e):
    """A planned workout or race from the Intervals calendar, without its description."""
    start = (e.get("start_date_local") or "")[:16].replace("T", " ")
    if not start:
        return None
    minutes = e.get("moving_time") or e.get("time_target")
    dist = e.get("distance") or e.get("distance_target")
    return {k: v for k, v in {
        "start": start,
        "cat": str(e.get("category") or ""),
        "name": (e.get("name") or "").strip()[:80],
        "sport": SPORT.get(e.get("type") or "", "O"),
        "min": round(minutes / 60) if minutes else None,
        "km": round(dist / 1000, 1) if dist else None,
        "load": round(e["icu_training_load"]) if e.get("icu_training_load") else None,
        "ours": True if str(e.get("external_id") or "").startswith(PLAN_PREFIX) else None,
    }.items() if v not in (None, "")}


def fetch_events(days_ahead=21, api_key=None, athlete=None):
    """Planned workouts and races from today on: [{start, cat, name, sport, min, km, load}] and field names."""
    api_key = api_key or envload.get("INTERVALS_API_KEY")
    athlete = athlete or envload.get("INTERVALS_ATHLETE_ID")
    today = date.today()
    params = {"oldest": today.isoformat(), "newest": (today + timedelta(days=days_ahead)).isoformat()}
    raw = api_get(f"/athlete/{athlete}/events", params, api_key) or []
    present = sorted({k for e in raw for k, v in e.items() if v not in (None, "", [], {})})
    out = [c for c in (event_compact(e) for e in raw if str(e.get("category", "")).upper() in EVENT_CATS) if c]
    return sorted(out, key=lambda e: e["start"]), present


def post_workout(day, w, api_key=None, athlete=None):
    """Write (or update) the suggested run for `day` on the Intervals calendar. Returns the event id.

    Upserts on external_id td-<day>, so running it twice never makes two workouts. Intervals parses the
    description (workout-builder text) into steps; from there its Garmin connection can send it to the watch.
    """
    api_key = api_key or envload.get("INTERVALS_API_KEY")
    athlete = athlete or envload.get("INTERVALS_ATHLETE_ID")
    event = {
        "category": "WORKOUT",
        "start_date_local": f"{day}T00:00:00",
        "type": "Run",
        "name": w["title"],
        "description": w["text"],
        "moving_time": int(w["min"] * 60),
        "external_id": PLAN_PREFIX + day,
    }
    got = api_get(f"/athlete/{athlete}/events/bulk", {"upsert": "true"}, api_key, body=[event])
    first = got[0] if isinstance(got, list) and got else got if isinstance(got, dict) else {}
    return first.get("id")


def fetch_athlete(api_key=None, athlete=None):
    """Running settings: {"max_hr", "lthr", "rhr", "tpace", "watch_upload"} (any may be missing).
    tpace = threshold pace in seconds per km; while it is not set, Intervals drops pace targets on the way
    to the watch. watch_upload = is "Upload planned workouts" to Garmin switched on in Intervals."""
    api_key = api_key or envload.get("INTERVALS_API_KEY")
    athlete = athlete or envload.get("INTERVALS_ATHLETE_ID")
    a = api_get(f"/athlete/{athlete}", None, api_key) or {}
    out = {}
    for s in a.get("sportSettings") or []:
        if "Run" in (s.get("types") or []):
            for src, dst in (("max_hr", "max_hr"), ("lthr", "lthr")):
                if s.get(src):
                    out[dst] = int(s[src])
            if s.get("threshold_pace"):
                out["tpace"] = round(1000 / float(s["threshold_pace"]))
    if a.get("icu_resting_hr"):
        out["rhr"] = int(a["icu_resting_hr"])
    if isinstance(a.get("icu_garmin_upload_workouts"), bool):
        out["watch_upload"] = a["icu_garmin_upload_workouts"]
    return out


def fetch_shoes(api_key=None, athlete=None):
    """The pairs of shoes added in the app (sync/shoes.py)."""
    api_key = api_key or envload.get("INTERVALS_API_KEY")
    athlete = athlete or envload.get("INTERVALS_ATHLETE_ID")
    return shoes.read(api_get(f"/athlete/{athlete}/gear", None, api_key))


def fetch_streams(activity_id, api_key=None):
    data = api_get(
        f"/activity/{activity_id}/streams.json",
        {"types": "time,heartrate,velocity_smooth,watts"},
        api_key,
    )
    return downsample(data)


if __name__ == "__main__":
    if os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("Refusing to print health data in public CI logs. Use build.py.")
    d = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    print(json.dumps(fetch(d), ensure_ascii=False, indent=1))

"""Daily health data from the official Garmin Connect Personal API.

Garmin is the primary source for daily calories, steps, resting HR, stress, Body Battery, sleep and
overnight HRV (Intervals is the backup). Workouts are NOT imported from Garmin: they come from Intervals.

Auth (from Garmin's official client, github.com/garmin/connect-personal-api-python):
  POST https://personal.connectapi.garmin.com/personalapitoken-service/personal-api/personal-api-key/token
       Authorization: ApiKey <key>   ->  response body is the bearer token (JWT text), valid up to 24 h
  then GET <endpoint> with Authorization: Bearer <token>
Env: GARMIN_API_KEY (Garmin Connect web: Profile & Account -> Account Settings -> Personal API Key).
Standard library only. Prints nothing about values (public logs).
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import envload  # noqa: E402
import readiness  # noqa: E402  (local date and time)
import wear  # noqa: E402

BASE = "https://personal.connectapi.garmin.com"
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
USER_AGENT = "training-dashboard/1.0"

# (name, path template, style, max days per request)
#   style "range-params": ?startDate=&endDate=   "range-path": /{start}/{end}
ENDPOINTS = [
    ("summary", "/usersummary-service/v2/dailysummaries", "range-params", 28),
    ("sleep", "/sleep-service/sleep/dailySleepSummariesByDate", "range-params", 31),
    ("hrv", "/hrv-service/hrv/daily/{start}/{end}", "range-path", 28),
    ("bb", "/wellness-service/wellness/bodyBattery/reports/daily", "range-params", 31),
    ("stress", "/usersummary-service/stats/stress/daily/{start}/{end}", "range-path", 28),
]

# Our short name -> candidate Garmin field paths (dotted for nested). First non-empty wins.
FIELDS = {
    "summary": {
        # field paths confirmed on a live response (2026-12-19); older names kept as fallbacks
        "kcal": ["calories.burnedTotal", "totalKilocalories"],
        "kcal_act": ["calories.burnedActive", "activeKilocalories"],
        "kcal_bmr": ["calories.burnedResting", "bmrKilocalories"],
        "steps": ["movement.steps.value", "totalSteps"],
        "rhr": ["heartRate.restingValue", "restingHeartRate"],
        "stress": ["stress.avgLevel", "averageStressLevel"],
        "bb_max": ["bodyBattery.maxValue", "bodyBatteryHighestValue"],
        "bb_min": ["bodyBattery.minValue", "bodyBatteryLowestValue"],
        "bb_now": ["bodyBattery.latestValue"],
        "bb_charged": ["bodyBattery.chargedValue"],
        "bb_drained": ["bodyBattery.drainedValue"],
        "resp": ["respiration.avgValue"],
        "im_mod": ["intensityMinutes.moderate"],
        "im_vig": ["intensityMinutes.vigorous"],
        "im_goal": ["intensityMinutes.goal"],
        "step_goal": ["movement.steps.goal", "dailyStepGoal"],
        "dist_m": ["movement.steps.distanceInMeters", "totalDistanceMeters"],
        "floors": ["movement.floorsAscended.value", "floorsAscended"],
        "floors_goal": ["movement.floorsAscended.goal"],
        "hr_max": ["heartRate.maxValue", "maxHeartRate"],
        "hr_min": ["heartRate.minValue", "minHeartRate"],
        "st_rest_ms": ["stress.restDurationInMillis"],
        "st_low_ms": ["stress.lowStressDurationInMillis"],
        "st_med_ms": ["stress.mediumStressDurationInMillis"],
        "st_high_ms": ["stress.highStressDurationInMillis"],
        "asof": ["wellnessChronology.endTimestampLocal"],   # how far into the day the watch data goes
    },
    "sleep": {
        "sleep_s": ["sleepTimeSeconds", "totalSleepSeconds", "sleepingSeconds", "dailySleepDTO.sleepTimeSeconds"],
        "deep_s": ["deepSleepSeconds", "dailySleepDTO.deepSleepSeconds"],
        "light_s": ["lightSleepSeconds", "dailySleepDTO.lightSleepSeconds"],
        "rem_s": ["remSleepSeconds", "dailySleepDTO.remSleepSeconds"],
        "awake_s": ["awakeSleepSeconds", "dailySleepDTO.awakeSleepSeconds"],
        "sleep_score": ["sleepScores.overall.value", "overallSleepScore", "sleepScore", "dailySleepDTO.sleepScores.overall.value"],
        "sleep_need_min": ["sleepNeed.actual"],
        "sleep_stress": ["avgSleepStress"],
        "sleep_hr": ["avgHeartRate"],
        "sleep_resp": ["averageRespirationValue"],
        "sleep_from": ["sleepStartTimestampLocal"],
        "sleep_to": ["sleepEndTimestampLocal"],
        "awake_n": ["awakeCount"],
        "nap_s": ["napTimeSeconds"],
        # Garmin's recommended share of the night for each stage, in percent
        "deep_lo": ["sleepScores.deepPercentage.optimalStart"],
        "deep_hi": ["sleepScores.deepPercentage.optimalEnd"],
        "light_lo": ["sleepScores.lightPercentage.optimalStart"],
        "light_hi": ["sleepScores.lightPercentage.optimalEnd"],
        "rem_lo": ["sleepScores.remPercentage.optimalStart"],
        "rem_hi": ["sleepScores.remPercentage.optimalEnd"],
        # how each part of the sleep score was rated: EXCELLENT / GOOD / FAIR / POOR
        "sq_total": ["sleepScores.totalDuration.qualifierKey"],
        "sq_deep": ["sleepScores.deepPercentage.qualifierKey"],
        "sq_light": ["sleepScores.lightPercentage.qualifierKey"],
        "sq_rem": ["sleepScores.remPercentage.qualifierKey"],
        "sq_awake": ["sleepScores.awakeCount.qualifierKey"],
        "sq_restless": ["sleepScores.restlessness.qualifierKey"],
        "sq_stress": ["sleepScores.stress.qualifierKey"],
    },
    "hrv": {
        "hrv": ["lastNightAvg", "lastNightAverage", "hrvSummary.lastNightAvg"],
        "hrv_high": ["lastNight5MinHigh"],
        "hrv_week": ["weeklyAvg"],
        "hrv_status": ["status", "hrvSummary.status"],
    },
    "bb": {
        "bb_max": ["highestValue", "maxValue", "bodyBatteryHighestValue", "charged"],
        "bb_min": ["lowestValue", "minValue", "bodyBatteryLowestValue"],
    },
    "stress": {
        "stress": ["values.overallStressLevel", "overallStressLevel", "averageStressLevel", "value"],
    },
}
TIME_FIELDS = {"asof", "sleep_from", "sleep_to"}   # kept as local "YYYY-MM-DDTHH:MM"
INTRADAY_DAYS = 2      # Body Battery comes only as turning points (this key may not read the 3-minute list)
HR_STEP = 2            # minutes; how often the watch reports heart rate
HR_DAY_PATH = "/wellness-service/wellness/dailyHeartRate"
SLEEP_DAY_PATH = "/sleep-service/sleep/dailySleep"
STAGES = {0: "d", 1: "l", 2: "r", 3: "a", "deep": "d", "light": "l", "rem": "r", "awake": "a"}
DATE_KEYS = ["calendarDate", "date", "summaryDate", "startDate", "sleepStartDate", "statisticsStartDate", "dailySleepDTO.calendarDate"]


class GarminError(Exception):
    pass


def _http(method, url, headers, retries=3):
    req = urllib.request.Request(url, method=method, headers={**headers, "User-Agent": USER_AGENT})
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise GarminError(f"HTTP {e.code} (key refused or expired)")
            if (e.code == 429 or e.code >= 500) and attempt < retries:
                time.sleep(5 * attempt)
                continue
            raise GarminError(f"HTTP {e.code} on {urllib.parse.urlsplit(url).path}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < retries:
                time.sleep(3 * attempt)
                continue
            raise GarminError(f"network error: {getattr(e, 'reason', e)}")


def get_token(api_key):
    tok = _http("POST", BASE + TOKEN_PATH, {"Authorization": f"ApiKey {api_key}", "Accept": "*/*"}).strip()
    if tok.startswith("{"):  # tolerate a JSON wrapper, in case the format changes
        obj = json.loads(tok)
        tok = obj.get("access_token") or obj.get("accessToken") or obj.get("token") or ""
    if not tok:
        raise GarminError("empty token response")
    return tok


def dig(obj, path):
    for part in path.split("."):
        if not isinstance(obj, dict):
            return None
        obj = obj.get(part)
    return obj


def pick(obj, candidates):
    for c in candidates:
        v = dig(obj, c)
        if v not in (None, "", [], {}):
            return v
    return None


def records(payload):
    """Find the list of per-day records in a response of unknown shape."""
    if isinstance(payload, list):
        if payload and all(isinstance(x, dict) for x in payload):
            return payload
        return []
    if isinstance(payload, dict):
        for v in payload.values():
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                return v
        for v in payload.values():
            if isinstance(v, dict):
                r = records(v)
                if r:
                    return r
        return [payload] if pick(payload, DATE_KEYS) else []
    return []


def flat_keys(rec, prefix="", depth=3):
    out = []
    for k, v in rec.items():
        name = prefix + k
        if isinstance(v, dict) and depth > 1:
            out += flat_keys(v, name + ".", depth - 1)
        elif v not in (None, "", [], {}):
            out.append(name)
    return out


def shape(name, payload):
    """Turn one endpoint's payload into {date: {field: value}}."""
    out = {}
    for rec in records(payload):
        day = pick(rec, DATE_KEYS)
        if not day:
            continue
        day = str(day)[:10]
        vals = {}
        for short, cands in FIELDS[name].items():
            v = pick(rec, cands)
            if short in TIME_FIELDS:
                v = local_minute(v)
                if v:
                    vals[short] = v
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                vals[short] = round(v, 1) if isinstance(v, float) else v
            elif isinstance(v, str) and (short.endswith("status") or short.startswith("sq_")):
                vals[short] = v
        if vals:
            out.setdefault(day, {}).update(vals)
    return out


def local_minute(v):
    """Garmin "...Local" timestamps: ISO text, or epoch milliseconds already shifted to local time."""
    if isinstance(v, str) and len(v) >= 16 and v[4] == "-":
        return v[:16].replace(" ", "T")
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 1e11:
        return datetime.fromtimestamp(v / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M")
    return None


def curve(rows, day, lo, hi, step):
    """[[minute of the local day, value]] averaged over `step` minutes, from Garmin's [[epoch ms, ..., value]].

    The value is the first number after the timestamp that lies in lo..hi (some lists carry a status between).
    """
    bins = {}
    for r in rows or []:
        if not isinstance(r, (list, tuple)) or len(r) < 2 or not isinstance(r[0], (int, float)) or r[0] < 1e11:
            continue
        v = next((x for x in r[1:] if isinstance(x, (int, float)) and not isinstance(x, bool) and lo <= x <= hi), None)
        if v is None:
            continue
        t = readiness.local_now(datetime.fromtimestamp(r[0] / 1000, timezone.utc))
        if t.date().isoformat() == day:
            bins.setdefault((t.hour * 60 + t.minute) // step * step, []).append(v)
    return [[m, round(sum(x) / len(x))] for m, x in sorted(bins.items())]


def thin(rows, step):
    """A curve averaged over `step` minutes, to keep older days small."""
    bins = {}
    for m, v in rows:
        bins.setdefault(m // step * step, []).append(v)
    return [[m, round(sum(x) / len(x))] for m, x in sorted(bins.items())]


def day_end(day, today, asof):
    """Minutes of `day` that the watch data can cover: all of a past day, today only up to the last sync.
    None = today, and we do not know when the watch synced."""
    if day < today:
        return 1440
    if not asof or asof[:10] != day:
        return None
    return int(asof[11:13]) * 60 + int(asof[14:16])


def find_list(payload, key, depth=3):
    """The list stored under `key`, however deep it is wrapped."""
    if isinstance(payload, list):
        payload = next((x for x in payload if isinstance(x, dict)), None)
    if not isinstance(payload, dict) or depth < 0:
        return None
    if isinstance(payload.get(key), list):
        return payload[key]
    return next((r for r in (find_list(v, key, depth - 1) for v in payload.values() if isinstance(v, dict)) if r), None)


def night_minute(v, day):
    """A GMT time (ISO text or epoch ms) as minutes from the local midnight that starts `day`; negative = evening before."""
    if isinstance(v, str) and len(v) >= 19:
        t = datetime.strptime(v[:19].replace(" ", "T"), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    elif isinstance(v, (int, float)) and not isinstance(v, bool) and v > 1e11:
        t = datetime.fromtimestamp(v / 1000, timezone.utc)
    else:
        return None
    t = readiness.local_now(t)
    return (t.date() - datetime.strptime(day, "%Y-%m-%d").date()).days * 1440 + t.hour * 60 + t.minute


def night(payload, day, known=None):
    """[[from minute, to minute, stage]] through the night, stage = d(eep) l(ight) r(em) a(wake).

    `known` is the day's summary record. If the stage totals do not agree with it, the list means something
    else than we think, and nothing is returned.
    """
    out = []
    for r in find_list(payload, "sleepLevels") or []:
        lv = r.get("activityLevel") if isinstance(r, dict) else None
        stage = STAGES.get(lv.lower() if isinstance(lv, str) else lv)
        a, b = (night_minute(r.get(k), day) for k in ("startGMT", "endGMT")) if stage else (None, None)
        if a is None or b is None or b <= a:
            continue
        if out and out[-1][2] == stage and a - out[-1][1] <= 1:
            out[-1][1] = b
        else:
            out.append([a, b, stage])
    out.sort()
    for stage, field in (("d", "deep_s"), ("r", "rem_s")):
        want = (known or {}).get(field)
        if out and want is not None and want >= 0 and abs(sum(b - a for a, b, s in out if s == stage) - want / 60) > 15:
            return []
    return out if len(out) >= 3 else []


def finish_day(v):
    """Convert units (s -> h, ms -> min, m -> km) and drop sentinel values (Garmin uses -1 / -2 for 'no data')."""
    out = {}
    for k, x in v.items():
        if isinstance(x, (int, float)) and x < 0:
            continue
        if k.endswith("_ms"):
            out[k[:-3]] = round(x / 60000)
        elif k.endswith("_s"):
            out[k[:-2] + "_h"] = round(x / 3600, 2)
        elif k == "dist_m":
            out["km"] = round(x / 1000, 2)
        else:
            out[k] = x
    return out


def windows(start, end, size):
    s = start
    while s <= end:
        e = min(end, s + timedelta(days=size - 1))
        yield s, e
        s = e + timedelta(days=1)


def fetch(days, api_key=None, getter=None, intraday_days=INTRADAY_DAYS):
    """Return {"days": {date: {...}}, "intraday": {date: {"hr": curve, "bb": curve, "sl": night}},
    "off": {date: [[from, to]]} (watch not worn),
    "errors": {endpoint: msg}, "present": {endpoint: [field names]}}. Intraday covers the last `intraday_days` days."""
    if getter is None:
        api_key = api_key or envload.get("GARMIN_API_KEY")
        token = get_token(api_key)
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

        def getter(path, params):
            q = ("?" + urllib.parse.urlencode(params)) if params else ""
            text = _http("GET", BASE + path + q, headers)
            return json.loads(text) if text.strip() else None

    end = readiness.local_today()
    recent = [(end - timedelta(days=i)).isoformat() for i in range(intraday_days)]
    intraday, off = {}, {}
    start = end - timedelta(days=max(1, days) - 1)
    result, errors, present = {}, {}, {}
    for name, tpl, style, size in ENDPOINTS:
        try:
            for s, e in windows(start, end, size):
                if style == "range-params":
                    payload = getter(tpl, {"startDate": s.isoformat(), "endDate": e.isoformat()})
                else:
                    payload = getter(tpl.format(start=s.isoformat(), end=e.isoformat()), None)
                for rec in records(payload):  # union over all records: early days may be empty
                    present.setdefault(name, set()).update(flat_keys(rec))
                    day = str(pick(rec, DATE_KEYS) or "")[:10]
                    if name == "bb" and day in recent:
                        c = curve(rec.get("bodyBatteryValuesArray"), day, 0, 100, 10)
                        if len(c) >= 3:
                            intraday.setdefault(day, {})["bb"] = c
                for day, vals in shape(name, payload).items():
                    result.setdefault(day, {}).update({k: v for k, v in vals.items() if k not in result.get(day, {})})
        except GarminError as e:
            errors[name] = str(e)
        except (ValueError, TypeError) as e:
            errors[name] = f"unexpected response: {type(e).__name__}"
    try:
        for day in recent:
            payload = getter(HR_DAY_PATH, {"date": day})
            if isinstance(payload, dict):
                present.setdefault("hr_day", set()).update(flat_keys(payload))
                c = curve(payload.get("heartRateValues"), day, 25, 230, HR_STEP)
                if len(c) >= 3:
                    intraday.setdefault(day, {})["hr"] = c
                stop = day_end(day, end.isoformat(), result.get(day, {}).get("asof"))
                counted = result.get(day, {}).get("steps") or 0      # no heart rate but a day of steps: a gap in the answer, not on the wrist
                if stop is not None and day in result and (c or counted <= 300):
                    off[day] = wear.gaps([m for m, _ in c], stop)
    except GarminError as e:
        errors["hr_day"] = str(e)
    except (ValueError, TypeError) as e:
        errors["hr_day"] = f"unexpected response: {type(e).__name__}"
    try:
        for day in recent:
            payload = getter(SLEEP_DAY_PATH, {"date": day})
            if isinstance(payload, dict):
                present.setdefault("sleep_day", set()).update(flat_keys(payload))
            c = night(payload, day, result.get(day))
            if c:
                intraday.setdefault(day, {})["sl"] = c
    except GarminError as e:
        errors["sleep_day"] = str(e)
    except (ValueError, TypeError, AttributeError) as e:
        errors["sleep_day"] = f"unexpected response: {type(e).__name__}"
    days_out = {d: finish_day(v) for d, v in result.items()}
    present = {k: sorted(v) for k, v in present.items()}
    return {"days": {d: v for d, v in days_out.items() if v}, "intraday": intraday, "off": off, "errors": errors, "present": present}


if __name__ == "__main__":
    import os
    if os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("Refusing to print health data in public CI logs. Use build.py.")
    print(json.dumps(fetch(int(sys.argv[1]) if len(sys.argv) > 1 else 3), ensure_ascii=False, indent=1))

"""Running performance from the stored activity rows: race-time predictions and aerobic efficiency.

Race predictions use Jack Daniels' VDOT. A race gives VDOT directly from distance and time. An ordinary
steady run gives it through heart rate: the run's oxygen cost divided by the fraction of heart-rate reserve
it used (%HRR ~ %VO2 reserve, Swain 1997), the same idea Garmin/Firstbeat use for their VO2max estimate.
The current VDOT is the 75th percentile of the last 6 weeks' values (at least 3 runs), so one noisy run
does not move it much. Grade-adjusted pace is used when Intervals has it, so hills count fairly.

Aerobic efficiency: each steady easy run's speed scaled to one reference heart rate, i.e. "what would my
pace be at HR X". Weekly medians show whether the aerobic base improves. Heart-rate drift
(decoupling) compares pace:HR in the first and second halves of longer easy runs.
"""
import math
from datetime import datetime, timedelta
from statistics import mean, median

DISTANCES = {"5k": 5.0, "10k": 10.0, "half": 21.0975, "marathon": 42.195}
WINDOW_DAYS = 42
STEADY = {"easy", "long", "tempo"}


def vo2_of_speed(v):
    """O2 cost (ml/kg/min) of running at v metres per minute (Daniels & Gilbert)."""
    return -4.60 + 0.182258 * v + 0.000104 * v * v


def pct_max(t):
    """Fraction of VO2max sustainable for t minutes (Daniels & Gilbert)."""
    return 0.8 + 0.1894393 * math.exp(-0.012778 * t) + 0.2989558 * math.exp(-0.1932605 * t)


def vdot_race(km, minutes):
    return vo2_of_speed(km * 1000 / minutes) / pct_max(minutes)


def race_time(vdot, km):
    """Minutes to race km at this VDOT (bisection on time)."""
    lo, hi = km * 2.0, km * 20.0  # 2..20 min/km
    for _ in range(60):
        mid = (lo + hi) / 2
        if vdot_race(km, mid) > vdot:
            lo = mid  # too fast for this VDOT
        else:
            hi = mid
    return (lo + hi) / 2


def _pace_s(txt):
    try:
        m, s = txt.split(":")
        return int(m) * 60 + int(s)
    except (ValueError, AttributeError):
        return None


def runs(data, fields):
    """Runs with what the models need: date, minutes, km, speed (m/min, grade-adjusted if known), hr, cat."""
    out = []
    for key, row in (data.get("acts") or {}).items():
        a = dict(zip(fields, row.split("|")))
        if a.get("sport") != "R" or a.get("virtual") == "1":
            continue
        try:
            minutes, km = float(a.get("min") or 0), float(a.get("km") or 0)
        except ValueError:
            continue
        if minutes < 10 or km < 1.5:
            continue
        pace = _pace_s(a.get("gap")) or _pace_s(a.get("pace")) or minutes * 60 / km
        if not 150 <= pace <= 600:  # 2:30 .. 10:00 min/km: walking breaks or GPS trouble outside this
            continue
        hr = float(a["hr"]) if a.get("hr") else None
        hrx = float(a["hrx"]) if a.get("hrx") else None
        out.append({"key": key, "date": key[:10], "min": minutes, "km": km, "v": 60000 / pace, "hr": hr,
                    "hrx": hrx, "cat": a.get("cat") or "", "name": a.get("name") or ""})
    return sorted(out, key=lambda r: r["key"])


def resting_hr(data, day, days=30):
    """Median resting HR over the 30 days up to `day` (Garmin first, then Intervals)."""
    end = datetime.strptime(day, "%Y-%m-%d")
    vals = []
    for i in range(days):
        d = (end - timedelta(days=i)).strftime("%Y-%m-%d")
        v = ((data.get("garmin") or {}).get(d) or {}).get("rhr") or ((data.get("well") or {}).get(d) or {}).get("rhr")
        if v:
            vals.append(v)
    return median(vals) if vals else None


def max_hr(data, rs):
    """(max HR, source): the Intervals setting if set, else the second-highest workout max (wrist spikes)."""
    s = (data.get("athlete") or {}).get("max_hr")
    if s:
        return float(s), "intervals"
    peaks = sorted((r["hrx"] for r in rs if r["hrx"] and 120 < r["hrx"] < 225), reverse=True)
    if len(peaks) >= 2:
        return peaks[1], "observed"
    return None, None


def run_vdot(r, rhr, hrmax):
    """VDOT estimate from one run, or None. Races count as such; steady runs go through heart rate."""
    if r["cat"] == "race" and 10 <= r["min"] <= 300:
        return vdot_race(r["km"], r["min"])
    if r["cat"] not in STEADY or r["min"] < 20 or not (r["hr"] and rhr and hrmax) or hrmax - rhr < 40:
        return None
    frac = (r["hr"] - rhr) / (hrmax - rhr)
    if not 0.55 <= frac <= 0.97:
        return None
    vo2 = vo2_of_speed(r["v"])
    return 3.5 + (vo2 - 3.5) / frac  # %HRR ~ %VO2 reserve; 3.5 = resting VO2


def _p75(xs):
    xs = sorted(xs)
    k = (len(xs) - 1) * 0.75
    lo = math.floor(k)
    return xs[lo] + (xs[min(lo + 1, len(xs) - 1)] - xs[lo]) * (k - lo)


def predict(data, fields, today, weeks=26):
    """{"vdot", "n", "times": {5k: sec, ...}, "series": [[date, vdot, 10k sec]], "hrmax", "hrmax_src"} or None."""
    rs = runs(data, fields)
    if not rs:
        return None
    hrmax, src = max_hr(data, rs)
    vals = []
    for r in rs:
        v = run_vdot(r, resting_hr(data, r["date"]), hrmax)
        if v and 20 <= v <= 85:
            vals.append((r["date"], v))

    def at(day):
        lo = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d")
        w = [v for d, v in vals if lo < d <= day]
        return (_p75(w), len(w)) if len(w) >= 3 else (None, len(w))

    cur, n = at(today)
    end = datetime.strptime(today, "%Y-%m-%d")
    series = []
    for i in range(weeks - 1, -1, -1):
        d = (end - timedelta(days=7 * i)).strftime("%Y-%m-%d")
        v, _ = at(d)
        if v:
            series.append([d, round(v, 1), int(round(race_time(v, 10.0) * 60))])  # date, VDOT, 10K seconds
    out = {"n": n, "hrmax": hrmax, "hrmax_src": src, "series": series}
    if cur:
        out["vdot"] = round(cur, 1)
        out["times"] = {k: int(round(race_time(cur, km) * 60)) for k, km in DISTANCES.items()}
    return out


def efficiency(data, fields, today, weeks=26):
    """Pace (sec/km) at a reference heart rate, weekly medians: {"ref_hr", "series": [[week start, sec]],
    "now", "then"} where now/then are the last 4 weeks and the 4 weeks before. None without enough runs."""
    rs = [r for r in runs(data, fields) if r["cat"] in ("easy", "long") and r["min"] >= 20 and r["hr"]]
    pts = []
    for r in rs:
        rhr = resting_hr(data, r["date"])
        if rhr and r["hr"] - rhr >= 25:
            pts.append((r, rhr))
    if len(pts) < 3:
        return None
    ref = 5 * round(median(r["hr"] for r, _ in pts) / 5)
    end = datetime.strptime(today, "%Y-%m-%d")
    first = end - timedelta(days=7 * weeks)
    per = []
    for r, rhr in pts:
        if ref - rhr < 15:
            continue
        speed = r["v"] * (ref - rhr) / (r["hr"] - rhr)  # speed scales ~ with heart rate above resting
        per.append((r["date"], 60000 / speed))
    series = []
    for i in range(weeks):
        s = first + timedelta(days=7 * i + 1)
        e = s + timedelta(days=7)
        w = [p for d, p in per if s.strftime("%Y-%m-%d") <= d < e.strftime("%Y-%m-%d")]
        if w:
            series.append([s.strftime("%Y-%m-%d"), int(round(median(w)))])

    def span(a, b):
        lo, hi = (end - timedelta(days=a)).strftime("%Y-%m-%d"), (end - timedelta(days=b)).strftime("%Y-%m-%d")
        w = [p for d, p in per if lo < d <= hi]
        return int(round(median(w))) if w else None

    return {"ref_hr": ref, "series": series, "now": span(28, 0), "then": span(56, 28)}


def drift(streams, rs, limit=12):
    """Heart-rate drift of recent easy/long runs of 40+ minutes: [[key, percent]] newest last.

    Pace:HR in the second half vs the first, skipping the first 10% (warm-up). Under ~5% means the
    aerobic base held for the whole run."""
    out = []
    for r in rs:
        if r["cat"] not in ("easy", "long") or r["min"] < 40:
            continue
        s = streams.get(r["key"]) or {}
        hr, v = s.get("hr"), s.get("v")
        if not hr or not v:
            continue
        pairs = [(a, b) for a, b in zip(v, hr) if a and b and a > 1.5 and b > 60]
        if len(pairs) < 60:
            continue
        pairs = pairs[len(pairs) // 10:]
        half = len(pairs) // 2

        def ef(p):
            return mean(a for a, _ in p) / mean(b for _, b in p)

        e1, e2 = ef(pairs[:half]), ef(pairs[half:])
        out.append([r["key"], round((e1 - e2) / e1 * 100, 1)])
    return out[-limit:]

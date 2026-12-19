"""Daily training readiness (1-100), modelled on Garmin's Training Readiness.

Garmin documents six inputs (sleep score, recovery time, HRV status, acute load, 3-night sleep history,
3-day stress history) and five bands, but not the weights. Its score behaves like a "limiting factor"
model: one poor input pulls the score down even when the rest are good. We reproduce that:

  score = weighted average of the available factor scores  -  0.5 * max(0, 60 - worst factor)

Each factor is scored 0-100 from our own data (Garmin first, Intervals as backup). A factor with no
data is left out and the weights of the rest are renormalised; fewer than two factors -> no score.
The day's score is computed as of 07:00 local time, so it only changes when its inputs change.
"""
from datetime import datetime, timedelta, timezone
from statistics import mean, pstdev

WEIGHTS = {"sleep": 0.25, "recovery": 0.20, "hrv": 0.20, "load": 0.15, "sleep_hist": 0.10, "stress": 0.10}
BANDS = [(95, "prime"), (75, "high"), (50, "moderate"), (25, "low"), (0, "poor")]
DEFAULT_SLEEP_NEED_H = 7.5
MORNING_HOUR = 7


def local_today():
    """Today's date in Israel (where the athlete lives)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Jerusalem")).date()
    except Exception:
        return (datetime.now(timezone.utc) + timedelta(hours=2)).date()


def clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


def band(score):
    return next(name for lo, name in BANDS if score >= lo)


def day_view(data, d):
    """Merged daily values for date string d: Garmin first, Intervals wellness as backup."""
    g = (data.get("garmin") or {}).get(d, {})
    w = (data.get("well") or {}).get(d, {})
    pick = lambda *vals: next((v for v in vals if v is not None), None)
    return {
        "sleep_score": pick(g.get("sleep_score"), w.get("ss")),
        "sleep_h": pick(g.get("sleep_h"), w.get("sleep")),
        "sleep_need_h": (g["sleep_need_min"] / 60) if g.get("sleep_need_min") else None,
        "hrv": pick(g.get("hrv"), w.get("hrv")),
        "hrv_status": g.get("hrv_status"),
        "stress": g.get("stress"),
        "ctl": w.get("ctl"),
        "atl": w.get("atl"),
    }


def parse_acts(data):
    """[(end datetime, load)] from the compact activity rows."""
    out = []
    for row in (data.get("acts") or {}).values():
        f = row.split("|")
        try:
            start = datetime.strptime(f[0], "%Y-%m-%d %H:%M")
            minutes = float(f[5] or 0)
            load = float(f[8]) if len(f) > 8 and f[8] else None
        except (ValueError, IndexError):
            continue
        if load:
            out.append((start + timedelta(minutes=minutes), load))
    return out


def ratio_score(ratio):
    """Sleep amount vs need: 100% or more -> 100, 80% -> 60, 60% -> 20."""
    return clamp(100 - (1 - ratio) * 200) if ratio < 1 else 100.0


def acwr_score(r):
    """Acute:chronic load ratio. Sweet spot 0.8-1.1; risk rises past 1.3, steeply past 1.5."""
    if r < 0.8:
        return 85.0
    if r <= 1.1:
        return 100.0
    if r <= 1.3:
        return 100 - (r - 1.1) / 0.2 * 25        # 100 -> 75
    if r <= 1.5:
        return 75 - (r - 1.3) / 0.2 * 35         # 75 -> 40
    return clamp(40 - (r - 1.5) / 0.5 * 30, 10)  # 40 -> 10 at 2.0


def recovery_hours(load, ctl):
    """Hours of recovery a workout needs: grows with its load, shrinks as fitness (CTL) grows."""
    return clamp(load * 0.35 * (40 / max(ctl or 0, 20)), 0, 96)


def compute(data, d, acts=None):
    """Readiness for date string d (as of 07:00 local). None if fewer than two factors have data."""
    day = datetime.strptime(d, "%Y-%m-%d")
    at = day.replace(hour=MORNING_HOUR)
    v = day_view(data, d)
    need = v["sleep_need_h"] or DEFAULT_SLEEP_NEED_H
    f = {}

    # 1. last night's sleep
    if v["sleep_score"] is not None:
        f["sleep"] = {"v": clamp(v["sleep_score"]), "score": v["sleep_score"], "h": v["sleep_h"]}
    elif v["sleep_h"]:
        f["sleep"] = {"v": ratio_score(v["sleep_h"] / need), "h": v["sleep_h"], "need": round(need, 2)}

    # 2. recovery time still open from recent workouts
    acts = parse_acts(data) if acts is None else acts
    ctl = v["ctl"]
    remaining = 0.0
    for end, load in acts:
        if timedelta(0) <= at - end <= timedelta(days=4):
            remaining = max(remaining, recovery_hours(load, ctl) - (at - end).total_seconds() / 3600)
    if acts:
        f["recovery"] = {"v": clamp(100 * (1 - remaining / 72)), "hours": round(max(0, remaining))}

    # 3. HRV vs personal baseline (30 days before), else Garmin's own status
    if v["hrv"] is not None:
        prior = [day_view(data, (day - timedelta(days=i)).strftime("%Y-%m-%d"))["hrv"] for i in range(1, 31)]
        prior = [x for x in prior if x is not None]
        if len(prior) >= 5:
            m = mean(prior)
            sd = max(pstdev(prior), 0.07 * m)  # day-to-day noise floor: ~7% of the baseline
            z = (v["hrv"] - m) / sd
            f["hrv"] = {"v": clamp(80 + 15 * z, 5), "hrv": v["hrv"], "base": round(m)}
        elif v["hrv_status"]:
            st = {"BALANCED": 80, "UNBALANCED": 55, "LOW": 30, "POOR": 20}.get(str(v["hrv_status"]).upper())
            if st:
                f["hrv"] = {"v": float(st), "hrv": v["hrv"], "status": v["hrv_status"]}

    # 4. acute load vs chronic (ATL / CTL); meaningless while fitness is near zero
    if ctl and ctl >= 5 and v["atl"] is not None:
        r = v["atl"] / ctl
        f["load"] = {"v": acwr_score(r), "acwr": round(r, 2)}

    # 5. sleep over the last three nights
    hs = [day_view(data, (day - timedelta(days=i)).strftime("%Y-%m-%d"))["sleep_h"] for i in range(3)]
    hs = [h for h in hs if h]
    if len(hs) >= 2:
        avg = mean(hs)
        f["sleep_hist"] = {"v": ratio_score(avg / need), "avg_h": round(avg, 2), "need": round(need, 2)}

    # 6. stress over the last three days (previous days: today has barely started)
    ss = [day_view(data, (day - timedelta(days=i)).strftime("%Y-%m-%d"))["stress"] for i in range(1, 4)]
    ss = [s for s in ss if s is not None]
    if ss:
        avg = mean(ss)
        f["stress"] = {"v": clamp(100 - (avg - 15) * 1.6, 5), "avg": round(avg)}

    if len(f) < 2:
        return None
    total_w = sum(WEIGHTS[k] for k in f)
    avg = sum(WEIGHTS[k] * f[k]["v"] for k in f) / total_w
    worst_k = min(f, key=lambda k: f[k]["v"])
    score = int(round(clamp(avg - 0.5 * max(0.0, 60 - f[worst_k]["v"]), 1, 100)))
    for k in f:
        f[k]["v"] = int(round(f[k]["v"]))
    return {"score": score, "band": band(score), "limiter": worst_k, "factors": f}


def compute_range(data, last_day, days=60):
    """{date: readiness} for the `days` days ending at last_day (date string)."""
    acts = parse_acts(data)
    end = datetime.strptime(last_day, "%Y-%m-%d")
    out = {}
    for i in range(days):
        d = (end - timedelta(days=i)).strftime("%Y-%m-%d")
        r = compute(data, d, acts)
        if r:
            out[d] = r
    return out

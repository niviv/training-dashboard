"""Several unusual nights in a row, and the rest mode the athlete switches on.

A night is compared with the athlete's own previous 30 nights, never with other people. One odd night says
little, so a warning needs either 2 nights in a row with two numbers off, or 3 nights in a row with one.
These limits are our own choice, meant to stay quiet most weeks; they are not a medical test.
"""
from datetime import datetime, timedelta
from statistics import mean, pstdev

Z = 1.5
MIN_NIGHTS = 7
# name -> (Garmin field, Intervals field, +1 = high is unusual / -1 = low is, smallest spread assumed)
METRICS = {
    "rhr": ("rhr", "rhr", 1, lambda m: 2.0),
    "hrv": ("hrv", "hrv", -1, lambda m: 0.07 * m),
    "resp": ("sleep_resp", None, 1, lambda m: 0.7),
}
LOG_TAGS = {"alc", "caf", "late", "tense", "sick", "rest"}
PAINS = {"foot", "ankle", "shin", "calf", "knee", "thigh", "hip", "back", "other"}


def parse_log(comments):
    """The app's own line in the day's Intervals comments ("#log alc pain:knee") -> ["alc", "pain:knee"], or None."""
    line = next((x for x in str(comments or "").splitlines() if x.strip().startswith("#log")), None)
    if line is None:
        return None
    return [t for t in line.split()[1:] if t in LOG_TAGS or (t.startswith("pain:") and t[5:] in PAINS)]


def _back(day, i):
    return (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=i)).strftime("%Y-%m-%d")


def value(data, day, name):
    gk, wk, _, _ = METRICS[name]
    v = (data.get("garmin") or {}).get(day, {}).get(gk)
    return v if v is not None or not wk else (data.get("well") or {}).get(day, {}).get(wk)


def night(data, day):
    """{metric: [value, usual]} for the numbers of this night that are outside the athlete's usual range."""
    out = {}
    for name, (_, _, side, floor) in METRICS.items():
        v = value(data, day, name)
        base = [x for x in (value(data, _back(day, i), name) for i in range(1, 31)) if x is not None]
        if v is None or len(base) < MIN_NIGHTS:
            continue
        m = mean(base)
        if side * (v - m) > Z * max(pstdev(base), floor(m)):
            out[name] = [round(v), round(m)]
    return out


def unusual(data, today):
    """{"nights": how many in a row, "off": {metric: [value, usual]} of last night} or None."""
    run = []
    for i in range(7):
        off = night(data, _back(today, i))
        if not off:
            break
        run.append(off)
    if len(run) >= 3 or (len(run) == 2 and all(len(x) >= 2 for x in run)):
        return {"nights": len(run), "off": run[0]}
    return None


def resting(data, today):
    """The day rest mode was switched on, or None. It stays on until a later morning log without it (14 days at most)."""
    well, since = data.get("well") or {}, None
    for i in range(14):
        d = _back(today, i)
        log = well.get(d, {}).get("log")
        if log is None:
            continue
        if "rest" not in log:
            break
        since = d
    return since

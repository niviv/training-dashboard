"""Today's suggested run, from readiness and the last two weeks of training.

Rules (simple and explainable, in the spirit of polarised training):
  readiness < 25            -> rest
  readiness < 50            -> short recovery run
  readiness 50-74           -> easy run
  readiness >= 75:
    several unusual nights in a row (signs.py)           -> easy run
    a hard session yesterday or 2 already this week      -> easy run (strides if fresh)
    Friday/Saturday and no long run in the last 6 days        -> long run
    otherwise                                                 -> quality: intervals and tempo alternate
Durations scale with the athlete's own typical run (median of the last 4 weeks), and a long run never
grows more than ~15% past the longest of the last 4 weeks.

The workout text uses Intervals.icu's workout-builder syntax with heart-rate zones (pace zones need a
threshold pace set in Intervals). Intervals turns it into steps; its Garmin connection sends it to the watch.
"""
from datetime import datetime, timedelta
from statistics import median

HARD = {"int", "tempo", "race"}


def _r5(x):
    return int(5 * round(x / 5))


def recent_runs(data, fields, today, days=28):
    lo = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
    out = []
    for key, row in (data.get("acts") or {}).items():
        a = dict(zip(fields, row.split("|")))
        if a.get("sport") != "R" or not (lo <= key[:10] < today):
            continue
        try:
            out.append({"date": key[:10], "min": float(a.get("min") or 0), "cat": a.get("cat") or ""})
        except ValueError:
            continue
    return sorted(out, key=lambda r: r["date"])


def suggest(data, fields, today, ready):
    """{kind, min, title (for the watch, English), he (Hebrew name), why (Hebrew), text} or None."""
    if not ready:
        return None
    score = ready["score"]
    day = datetime.strptime(today, "%Y-%m-%d")
    rs = recent_runs(data, fields, today)
    base = min(60, max(25, median(r["min"] for r in rs))) if rs else 35
    longest = max((r["min"] for r in rs), default=0)
    ago = lambda r: (day - datetime.strptime(r["date"], "%Y-%m-%d")).days
    hard = [r for r in rs if r["cat"] in HARD]
    last_hard = min((ago(r) for r in hard), default=99)
    hard_7 = sum(1 for r in hard if ago(r) <= 7)
    long_6 = any(r["cat"] == "long" or r["min"] >= max(75, base * 1.5) for r in rs if ago(r) <= 6)
    last_hard_cat = max(hard, key=lambda r: r["date"])["cat"] if hard else ""
    ctl = next((w["ctl"] for d, w in sorted((data.get("well") or {}).items(), reverse=True)
                if d <= today and w.get("ctl") is not None), 0)
    tsb = None
    w_today = (data.get("well") or {}).get(today) or {}
    if w_today.get("ctl") is not None and w_today.get("atl") is not None:
        tsb = w_today["ctl"] - w_today["atl"]

    if score < 25:
        return {"kind": "rest", "min": 0, "he": "מנוחה", "title": "Rest day",
                "why": f"המוכנות {score}: הגוף צריך יום בלי אימון. הליכה קלה בסדר.", "text": ""}
    if score < 50:
        m = _r5(min(30, base * 0.7))
        return easy("recovery", m, f"המוכנות {score}: ריצת התאוששות קצרה ונינוחה, בלי לדחוף.")
    if score < 75:
        return easy("easy", _r5(base), f"המוכנות {score}: יום רגיל. ריצה קלה באזור 2, בלי עצימות.")
    if data.get("signs"):
        return easy("easy", _r5(base), f"מוכנות {score}, אבל כמה לילות ברצף היו חריגים: עדיף קל היום.")
    if last_hard <= 1:
        return easy("easy", _r5(base), f"מוכנות {score}, אבל אתמול היה אימון קשה: עדיף קל היום.",
                    strides=tsb is not None and tsb > 5)
    if day.weekday() in (4, 5) and not long_6:  # Friday, Saturday
        cap = longest * 1.15 if longest >= 40 else 70
        m = _r5(min(120, max(50, base * 1.5), max(cap, 50)))
        return long_run(m, f"מוכנות {score} וסוף שבוע בלי ריצה ארוכה ב-6 הימים האחרונים.")
    if hard_7 < 2:
        if last_hard_cat == "int":
            return tempo(base, f"מוכנות {score}: יום לאימון איכות. אחרי האינטרוולים הקודמים, הפעם טמפו.")
        return intervals(base, ctl, f"מוכנות {score}: יום לאימון איכות.")
    return easy("easy", _r5(base), f"מוכנות {score}, אבל כבר היו 2 אימונים קשים השבוע: נשמור על 80/20.",
                strides=tsb is not None and tsb > 5)


def easy(kind, m, why, strides=False):
    m = max(20, m)
    main = m - 10
    text = f"Warmup\n- 5m Z1 HR\n\nMain\n- {main}m Z2 HR\n\nCooldown\n- 5m Z1 HR"
    he = ("ריצת התאוששות" if kind == "recovery" else "ריצה קלה") + f" {m} דק׳"
    title = ("Recovery run" if kind == "recovery" else "Easy run") + f" {m}m"
    if strides:
        text = f"Warmup\n- 5m Z1 HR\n\nMain\n- {main - 4}m Z2 HR\n\nStrides 6x\n- 20s Z5 HR\n- 20s Z1 HR\n\nCooldown\n- 5m Z1 HR"
        he += " + האצות"
        title += " + strides"
        why += " אתה רענן: 6 האצות קצרות בסוף."
    return {"kind": kind, "min": m, "he": he, "title": title, "why": why, "text": text}


def long_run(m, why):
    text = f"Warmup\n- 10m Z1 HR\n\nMain\n- {m - 15}m Z2 HR\n\nCooldown\n- 5m Z1 HR"
    return {"kind": "long", "min": m, "he": f"ריצה ארוכה {m} דק׳", "title": f"Long run {m}m", "why": why + " קצב שיחה לכל אורכה.",
            "text": text}


def tempo(base, why):
    block = _r5(min(30, max(15, base * 0.5)))
    m = block + 20
    text = f"Warmup\n- 12m Z2 HR\n\nMain\n- {block}m Z3 HR\n\nCooldown\n- 8m Z1 HR"
    return {"kind": "tempo", "min": m, "he": f"טמפו {block} דק׳", "title": f"Tempo {block}m", "why": why + " קצב 'נוח-קשה' רציף.",
            "text": text}


def intervals(base, ctl, why):
    if (ctl or 0) < 25:  # young fitness: shorter, gentler reps
        reps, on, off = 6, "1m", "2m"
        m = 12 + reps * 3 + 8
        he = f"אינטרוולים {reps}×1′"
    else:
        reps = 5 if base >= 40 else 4
        on, off = "3m", "2m"
        m = 12 + reps * 5 + 8
        he = f"אינטרוולים {reps}×3′"
    text = f"Warmup\n- 12m Z2 HR\n\nMain set {reps}x\n- {on} Z4 HR\n- {off} Z1 HR\n\nCooldown\n- 8m Z1 HR"
    return {"kind": "int", "min": m, "he": he, "title": f"Intervals {reps}x{on}", "text": text,
            "why": why + " קשה במקטעים, ממש קל בהפסקות."}


def should_post(plan_today, events, acts_today, hour):
    """Write to the calendar only once a day, in the day's useful hours, and never next to the athlete's
    own planned workout or after a run is already done."""
    if not plan_today or plan_today.get("kind") == "rest" or plan_today.get("posted"):
        return False
    if not 5 <= hour <= 18 or acts_today:
        return False
    return not any(not e.get("ours") for e in events)

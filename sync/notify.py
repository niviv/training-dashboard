"""Web Push notifications: a morning summary once sleep arrives, and one message per new workout.

Runs after build.py. Reads the encrypted data, keeps its own state encrypted in state/notify.enc.json
(which workouts were announced, the last morning sent). On the first run it marks everything as sent
without sending anything.

Env: DASHBOARD_PASSWORD, WEBPUSH_CONFIG = {"sub": <PushSubscription JSON>, "vapid_private": <base64url>}
     (created by the app: עוד ← התראות). Needs the `pywebpush` package.
Usage:  python sync/notify.py [--test]
Prints only what kind of message was sent, never its content (public logs).
"""
import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
import build  # noqa: E402
import crypto_box  # noqa: E402
import envload  # noqa: E402
import intervals_sync  # noqa: E402
import readiness  # noqa: E402

TZ = ZoneInfo("Asia/Jerusalem")
STATE = build.ROOT / "state" / "notify.enc.json"
SITE_URL = "./"
MORNING_HOURS = range(5, 14)        # local time window for the morning message
NEW_WORKOUT_MAX_AGE = timedelta(days=2)
SPORT_NAME = {"R": "ריצה", "B": "רכיבה", "S": "שחייה", "W": "הליכה", "O": "אימון"}
CAT_NAME = {"easy": "קל", "int": "אינטרוולים", "tempo": "טמפו", "long": "ארוך", "race": "מרוץ"}


class PushGone(Exception):
    """The subscription no longer exists (app removed / permission revoked)."""


def _h(key):
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def _hm(minutes):
    minutes = int(round(minutes))
    return f"{minutes} דק׳" if minutes < 60 else f"{minutes // 60}:{minutes % 60:02d} שע׳"


def parse_row(row):
    return dict(zip(intervals_sync.FIELDS, row.split("|")))


def workout_message(key, row):
    a = parse_row(row)
    sport = SPORT_NAME.get(a["sport"], "אימון")
    parts = [sport + (f" {CAT_NAME[a['cat']]}" if a.get("cat") in CAT_NAME else "")]
    if a.get("km"):
        parts.append(f"{a['km']} ק״מ")
    if a.get("min"):
        parts.append(_hm(float(a["min"])))
    if a.get("pace"):
        parts.append(f"{a['pace']} קמ״ש" if a["sport"] == "B" else f"{a['pace']} לק״מ")
    if a.get("hr"):
        parts.append(f"דופק {a['hr']}")
    if a.get("load"):
        parts.append(f"עומס {a['load']}")
    return {
        "title": f"אימון חדש: {a.get('name') or sport}",
        "body": " · ".join(parts),
        "url": f"{SITE_URL}#/a/{quote(key, safe='')}",
        "tag": "w-" + _h(key),
    }


def form_text(tsb):
    if tsb > 25:
        return "מנוחה ארוכה"
    if tsb > 5:
        return "רענן ומוכן"
    if tsb > -10:
        return "אזור ניטרלי"
    if tsb > -30:
        return "עומס אופטימלי"
    return "עומס גבוה, כדאי להתאושש"


BAND_HE = {"prime": "שיא", "high": "גבוה", "moderate": "בינוני", "low": "נמוך", "poor": "חלש"}


def morning_message(well, today, ready=None, view=None, plan=None, load_since=None):
    w = dict(well.get(today, {}))
    if view:  # Garmin values win over Intervals wellness
        for src, dst in (("sleep_h", "sleep"), ("hrv", "hrv")):
            if view.get(src) is not None:
                w[dst] = view[src]
    parts = []
    if ready:
        parts.append(f"מוכנות {ready['score']} ({BAND_HE.get(ready['band'], ready['band'])})")
    if w.get("sleep"):
        parts.append(f"שינה {_hm(w['sleep'] * 60).replace(' שע׳', '')}")
    if w.get("hrv"):
        prev = [well[d]["hrv"] for d in sorted(well) if d < today and well[d].get("hrv")][-7:]
        avg = f" (ממוצע {round(sum(prev) / len(prev))})" if prev else ""
        parts.append(f"HRV {w['hrv']}{avg}")
    if w.get("rhr"):
        parts.append(f"דופק מנוחה {w['rhr']}")
    ctl, atl = w.get("ctl"), w.get("atl")
    if ctl is None or atl is None:  # wellness for today may not have load yet: use the latest day that does
        for d in sorted(well, reverse=True):
            if well[d].get("ctl") is not None and well[d].get("atl") is not None:
                ctl, atl = well[d]["ctl"], well[d]["atl"]
                break
    building = load_since and (datetime.fromisoformat(today) - datetime.fromisoformat(load_since)).days < 42
    if ctl is not None and atl is not None and not building:  # before 6 weeks of data TSB is misleading
        tsb = round(ctl - atl)
        parts.append(f"כושר יומי {tsb:+d}, {form_text(tsb)}")
    if plan and plan.get("he"):
        parts.append(f"הצעה להיום: {plan['he']}")
    return {"title": "בוקר טוב ☀️", "body": " · ".join(parts), "url": f"{SITE_URL}#/ready", "tag": "morning"}


def week_totals(acts, start, end):
    """Count, minutes, km and load of workouts with start in [start, end) (dates)."""
    out = {"n": 0, "min": 0.0, "km": 0.0, "load": 0.0}
    for key, row in acts.items():
        d = key[:10]
        if start.isoformat() <= d < end.isoformat():
            a = parse_row(row)
            out["n"] += 1
            for f, k in (("min", "min"), ("km", "km"), ("load", "load")):
                try:
                    out[k] += float(a.get(f) or 0)
                except ValueError:
                    pass
    return out


def week_mean(data, field, backup, start, end):
    """Average of a daily number over [start, end), or None with fewer than 3 days."""
    g, w, out = data.get("garmin") or {}, data.get("well") or {}, []
    for i in range((end - start).days):
        d = (start + timedelta(days=i)).isoformat()
        v = g.get(d, {}).get(field)
        v = w.get(d, {}).get(backup) if v is None else v
        if v is not None:
            out.append(v)
    return sum(out) / len(out) if len(out) >= 3 else None


def change(now, before, fmt=lambda x: str(round(x)), least=1):
    """" (+4)" when there is something to compare with and it really moved."""
    return "" if now is None or before is None or abs(now - before) < least else f" ({'+' if now > before else '−'}{fmt(abs(now - before))})"


def weekly_message(data, today_date):
    """Sunday morning: the week that just ended (Sunday-Saturday) vs the one before."""
    end, start = today_date, today_date - timedelta(days=7)
    prev_start = start - timedelta(days=7)
    cur, prev = week_totals(data.get("acts", {}), start, end), week_totals(data.get("acts", {}), prev_start, start)
    parts = []
    if cur["n"]:
        parts.append(("אימון אחד" if cur["n"] == 1 else f"{cur['n']} אימונים") + f", {_hm(cur['min'])}")
        if cur["km"]:
            parts.append(f"{cur['km']:.1f} ק״מ" + change(cur["km"], prev["km"] if prev["n"] else None, lambda x: f"{x:.1f}"))
    else:
        parts.append("שבוע בלי אימונים")
    hm = lambda h: f"{int(round(h * 60)) // 60}:{int(round(h * 60)) % 60:02d}"
    for name, field, backup, fmt, least in (("קלוריות ביום", "kcal", "", lambda x: f"{round(x):,}", 50), ("שינה", "sleep_h", "sleep", hm, 1 / 6), ("דופק במנוחה", "rhr", "rhr", lambda x: str(round(x)), 1), ("HRV", "hrv", "hrv", lambda x: str(round(x)), 2)):
        v = week_mean(data, field, backup, start, end)
        if v is not None:
            parts.append(f"{name} {fmt(v)}" + change(v, week_mean(data, field, backup, prev_start, start), fmt, least))
    return {"title": "השבוע שלך", "body": " · ".join(parts), "url": f"{SITE_URL}#/week", "tag": "weekly"}


SIGN_NAME = {"rhr": "דופק במנוחה", "hrv": "HRV", "resp": "נשימות בשינה"}


def signs_message(odd):
    nums = ", ".join(f"{SIGN_NAME[k]} {v} (בדרך כלל {base})" for k, (v, base) in odd["off"].items())
    return {"title": f"{'שני' if odd['nights'] == 2 else odd['nights']} לילות לא רגילים ברצף",
            "body": f"{nums}. זה קורה אחרי עומס, לילה קצר או אלכוהול, ולפעמים לפני מחלה. כדאי יום קל, ולפי ההרגשה.",
            "url": f"{SITE_URL}#/ready", "tag": "alert-signs"}


def alerts(data, state, today, status):
    """Load spike, several unusual nights in a row, and a source whose key stopped working. Each at most once per window."""
    out = []
    ready = data.get("readiness") or {}
    r = ready.get(today) or {}
    load = (r.get("factors") or {}).get("load") or {}
    if load.get("acwr", 0) >= 1.5 and not data.get("rest") and state.get("alert_load") != today:
        out.append(("alert_load", {"title": "עומס חריג", "body": f"העומס של השבוע גבוה פי {load['acwr']} מהממוצע שלך. סיכון לפציעה עולה: כדאי יום קל או מנוחה.", "url": f"{SITE_URL}#/ready", "tag": "alert-load"}))
    odd, last = data.get("signs"), state.get("alert_signs", "")
    three_ago = (datetime.fromisoformat(today) - timedelta(days=3)).date().isoformat()
    if odd and not data.get("rest") and last <= three_ago:
        out.append(("alert_signs", signs_message(odd)))
    for s in data.get("shoes") or []:                    # twice per pair: getting close, and there
        level = 2 if s["km"] >= s["max"] else 1 if s["km"] >= 0.9 * s["max"] else 0
        key = "alert_shoe_" + _h(s["id"])
        if level > int(state.get(key, 0) or 0) and not s.get("end"):
            out.append((key, {"title": f"{s['name']}: {round(s['km'])} ק״מ", "url": f"{SITE_URL}#/shoes", "tag": key,
                              "body": "הגיעו ליעד שקבעת. כדאי לבדוק את הסוליה ולחשוב על זוג חדש." if level == 2 else f"מתקרבות ל-{round(s['max'])} ק״מ שקבעת."}))
    for src, name in (("garmin", "Garmin"), ("intervals", "Intervals")):
        s = (status.get("sources") or {}).get(src) or {}
        err = str(s.get("error", ""))
        key = f"alert_key_{src}"
        week_ago = (datetime.fromisoformat(today) - timedelta(days=7)).date().isoformat()
        if s.get("ok") is False and ("401" in err or "403" in err) and state.get(key, "") <= week_ago:
            out.append((key, {"title": f"החיבור ל-{name} נכשל", "body": f"{name} דחה את המפתח (אולי פג תוקפו). צריך ליצור מפתח חדש ולעדכן אותו ב-GitHub Secrets.", "url": f"{SITE_URL}#/more", "tag": key}))
    return out


def decide(data, state, now_utc, status=None):
    """Return (messages, new_state). Pure: no I/O."""
    now = now_utc.astimezone(TZ)
    today = now.date().isoformat()
    acts = data.get("acts", {})
    well = data.get("well", {})
    extra = {k: v for k, v in state.items() if k.startswith("alert_") or k == "weekly"}
    state = {"init": state.get("init", False), "acts": list(state.get("acts", [])), "morning": state.get("morning", ""), **extra}
    seen = set(state["acts"])
    view = readiness.day_view(data, today)
    has_sleep_today = bool(well.get(today, {}).get("sleep") or well.get(today, {}).get("hrv")
                           or view.get("sleep_h") or view.get("hrv"))

    if not state["init"]:
        state.update(init=True, acts=sorted(_h(k) for k in acts), morning=today if has_sleep_today else "")
        return [], state

    msgs = []
    new_keys = sorted((k for k in acts if _h(k) not in seen), reverse=True)
    for key in new_keys:
        start = datetime.fromisoformat(key.split("|")[0]).replace(tzinfo=TZ)
        if now - start <= NEW_WORKOUT_MAX_AGE and len(msgs) < 3:
            msgs.append(("workout", workout_message(key, acts[key])))
        seen.add(_h(key))

    if has_sleep_today and state["morning"] != today and now.hour in MORNING_HOURS:
        msgs.append(("morning", morning_message(well, today, (data.get("readiness") or {}).get(today), view,
                                                    (data.get("plan") or {}).get(today), load_since=data.get("load_since"))))
        state["morning"] = today

    if now.weekday() == 6 and now.hour in MORNING_HOURS and state.get("weekly") != today:  # Sunday
        msgs.append(("weekly", weekly_message(data, now.date())))
        state["weekly"] = today

    if now.hour in MORNING_HOURS:
        for key, msg in alerts(data, state, today, status or {}):
            msgs.append((key, msg))
            state[key] = 2 if key.startswith("alert_shoe_") and "הגיעו" in msg["body"] else 1 if key.startswith("alert_shoe_") else today

    state["acts"] = sorted(seen)
    return msgs, state


def send_push(config, payload):
    from pywebpush import WebPushException, webpush

    try:
        webpush(
            subscription_info=config["sub"],
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=config["vapid_private"],
            vapid_claims={"sub": "https://github.com"},
            ttl=12 * 3600,
        )
    except WebPushException as e:
        code = getattr(e.response, "status_code", None)
        if code in (404, 410):
            raise PushGone(f"subscription gone (HTTP {code})")
        raise


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--test", action="store_true", help="send one test notification")
    args = p.parse_args()

    raw = os.environ.get("WEBPUSH_CONFIG", "").strip()
    if not raw:
        print("WEBPUSH_CONFIG not set: notifications are off")
        return
    try:
        config = json.loads(raw)
        assert config["sub"]["endpoint"] and config["vapid_private"]
    except Exception:
        raise SystemExit("WEBPUSH_CONFIG is not valid. Create it again in the app: עוד ← התראות.")

    if args.test:
        send_push(config, {"title": "בדיקה ✓", "body": "ההתראות מ-GitHub מגיעות למכשיר.", "url": f"{SITE_URL}#/more", "tag": "test"})
        print("Sent: test")
        return

    password = envload.get("DASHBOARD_PASSWORD")
    box, data, _ = build.load_store(build.SITE, password)
    state = {}
    if STATE.exists():
        try:
            state = box.decrypt(json.loads(STATE.read_text(encoding="utf-8")))
        except crypto_box.WrongPassword:
            state = {}

    try:
        status = json.loads((build.SITE / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = {}
    msgs, new_state = decide(data, state, datetime.now(timezone.utc), status)
    if not state.get("init"):
        print("First run: marked existing workouts as sent, nothing sent")
    for kind, payload in msgs:
        try:
            send_push(config, payload)
            print(f"Sent: {kind}")
        except PushGone as e:
            print(f"Warning: {e}. Turn notifications on again in the app: עוד ← התראות.")
            break
    if new_state != state:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(box.encrypt(new_state), separators=(",", ":")) + "\n", encoding="utf-8")
    if not msgs:
        print("Nothing new to send")


if __name__ == "__main__":
    main()

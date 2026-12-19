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


def morning_message(well, today):
    w = well.get(today, {})
    parts = []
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
    if ctl is not None and atl is not None:
        tsb = round(ctl - atl)
        parts.append(f"כושר יומי {tsb:+d}, {form_text(tsb)}")
    return {"title": "בוקר טוב ☀️", "body": " · ".join(parts), "url": f"{SITE_URL}#/home", "tag": "morning"}


def decide(data, state, now_utc):
    """Return (messages, new_state). Pure: no I/O."""
    now = now_utc.astimezone(TZ)
    today = now.date().isoformat()
    acts = data.get("acts", {})
    well = data.get("well", {})
    state = {"init": state.get("init", False), "acts": list(state.get("acts", [])), "morning": state.get("morning", "")}
    seen = set(state["acts"])
    has_sleep_today = bool(well.get(today, {}).get("sleep") or well.get(today, {}).get("hrv"))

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
        msgs.append(("morning", morning_message(well, today)))
        state["morning"] = today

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

    msgs, new_state = decide(data, state, datetime.now(timezone.utc))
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

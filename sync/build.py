"""Fetch from the sources, merge into the stored data, encrypt, and write the site files.

  site/data.enc.json     activities (compact rows) + daily wellness   (encrypted)
  site/streams.enc.json  10-second streams per activity               (encrypted)
  site/status.json       when it ran and whether each source worked   (plain, no health data)

Usage:  python sync/build.py [--days N]
  default window: 10 days, or 45 days on the 01 UTC run (catches late edits).

Env: DASHBOARD_PASSWORD, INTERVALS_API_KEY, INTERVALS_ATHLETE_ID.
     RESET_DATA=1 starts fresh if the stored files cannot be decrypted (e.g. after changing the password).
Prints only counts: in a public repo the Actions log is public.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import crypto_box  # noqa: E402
import envload  # noqa: E402
import garmin_sync  # noqa: E402
import intervals_sync  # noqa: E402
import performance  # noqa: E402
import planner  # noqa: E402
import readiness  # noqa: E402
import shoes  # noqa: E402
import signs  # noqa: E402
import wear  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
MAX_STREAMS_PER_RUN = 40
KEEP_CURVES = 7        # days of heart rate, Body Battery and sleep-stage curves kept for the app
KEEP_MINUTES = 14      # days of iPhone minutes kept; older days keep only the result
INTRADAY_V = 3         # raise to fetch the whole week of curves again once


# ---------- merge rules ----------

def merge_row(old, new):
    """Field by field: the new row wins, but an empty field in the new row keeps the old value."""
    if not old:
        return new
    o, n = old.split("|"), new.split("|")
    width = max(len(o), len(n))
    o += [""] * (width - len(o))
    n += [""] * (width - len(n))
    return "|".join(nv if nv != "" else ov for ov, nv in zip(o, n))


def merge_rows(old_rows, new_rows):
    out = dict(old_rows)
    for key, row in new_rows.items():
        out[key] = merge_row(out.get(key), row)
    return out


def merge_well(old, new):
    out = {d: dict(v) for d, v in old.items()}
    for day, vals in new.items():
        out.setdefault(day, {}).update({k: v for k, v in vals.items() if v is not None})
    return out


def keep_curves(intraday, today):
    """Today and yesterday in full detail; older days of the week with heart rate every 10 minutes; nothing before."""
    full, first = (today - timedelta(days=1)).isoformat(), (today - timedelta(days=KEEP_CURVES - 1)).isoformat()
    return {d: v if d >= full or "hr" not in v else {**v, "hr": garmin_sync.thin(v["hr"], 10)}
            for d, v in intraday.items() if d >= first}


# ---------- files ----------

def _read_json(path):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return None


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")


def load_store(site, password):
    """Return (box, data, streams). Reuses the stored salt so the browser can cache its key."""
    data_env = _read_json(site / "data.enc.json")
    streams_env = _read_json(site / "streams.enc.json")
    empty_data = {"v": 1, "acts": {}, "ids": {}, "well": {}, "garmin": {}, "apple": {}, "apple_h": {}, "apple_meta": {}, "off": {}, "readiness": {}}
    if not data_env:
        return crypto_box.Box(password), empty_data, {}
    salt, iters = crypto_box.salt_of(data_env)
    box = crypto_box.Box(password, salt, iters)
    try:
        data = box.decrypt(data_env)
        streams = box.decrypt(streams_env) if streams_env else {}
    except crypto_box.WrongPassword:
        if os.environ.get("RESET_DATA") == "1":
            print("Stored data could not be decrypted; RESET_DATA=1, starting fresh.")
            return crypto_box.Box(password), empty_data, {}
        raise SystemExit(
            "Stored data cannot be decrypted with DASHBOARD_PASSWORD. "
            "If you changed the password on purpose, run once with RESET_DATA=1 and a long window."
        )
    for k, v in empty_data.items():
        data.setdefault(k, v)
    return box, data, streams


def run(days, site=SITE, fetch=None, fetch_streams=None, now=None, fetch_garmin=None, fetch_events=None,
        fetch_athlete=None, post_workout=None, fetch_shoes=None):
    live = fetch is None  # real APIs (tests pass fakes and never reach the network)
    fetch = fetch or intervals_sync.fetch
    fetch_streams = fetch_streams or intervals_sync.fetch_streams
    now = now or datetime.now(timezone.utc)
    password = envload.get("DASHBOARD_PASSWORD")
    if len(password) < 12:
        raise SystemExit("DASHBOARD_PASSWORD must be at least 12 characters (longer is better).")

    box, data, streams = load_store(site, password)
    old_data = json.loads(json.dumps(data))
    old_streams_keys = set(streams)

    status = {
        "ran": now.isoformat(timespec="seconds"),
        "days": days,
        "sources": {"intervals": {"ok": False}, "garmin": {"ok": None, "note": "not set up yet"}},
    }

    # Garmin: daily health (primary for sleep, HRV, resting HR, stress, Body Battery, calories)
    if fetch_garmin or envload.get("GARMIN_API_KEY", required=False):
        g_days = 3 if days == 10 else min(days, 60)  # the watch is new; keep backfills light on the API
        try:
            # Curves: the last two days every run; the whole week once, when this version first runs
            week = data.get("intraday_v") != INTRADAY_V
            if week:
                g_days = max(g_days, KEEP_CURVES)
            got_g = fetch_garmin(g_days) if fetch_garmin else garmin_sync.fetch(g_days, intraday_days=max(garmin_sync.INTRADAY_DAYS, min(g_days, KEEP_CURVES)))
            data["off"] = wear.refresh(data.get("off", {}), got_g.get("off", {}), data.get("garmin", {}), got_g["days"])
            data["seen"] = wear.note(data.get("seen", {}), got_g["days"])
            data["garmin"] = merge_well(data.get("garmin", {}), got_g["days"])
            data["intraday"] = keep_curves(merge_well(data.get("intraday", {}), got_g.get("intraday", {})), readiness.local_now(now).date())
            if "hr_day" not in got_g.get("errors", {}):
                data["intraday_v"] = INTRADAY_V
            print("Intraday curves: " + (", ".join(sorted({k for v in data["intraday"].values() for k in v})) or "none"))
            errs = got_g.get("errors", {})
            status["sources"]["garmin"] = {"ok": not errs or len(errs) < len(garmin_sync.ENDPOINTS)}
            if errs:
                status["sources"]["garmin"]["partial"] = sorted(errs)
            print(f"Garmin: {len(got_g['days'])} days" + (f"; failed: {', '.join(f'{k} ({v})' for k, v in sorted(errs.items()))}" if errs else ""))
            if os.environ.get("SHOW_FIELD_NAMES") == "1":  # names only, never values
                for ep, names in sorted(got_g.get("present", {}).items()):
                    print(f"Garmin field names [{ep}]: " + " ".join(names))
        except garmin_sync.GarminError as e:
            status["sources"]["garmin"] = {"ok": False, "error": str(e)}
            print(f"Garmin failed: {e}")

    # Intervals: activities + wellness
    try:
        got = fetch(days)
        data["acts"] = merge_rows(data["acts"], got["rows"])
        data["ids"].update({k: v for k, v in got["ids"].items() if v})
        data["well"] = merge_well(data["well"], got["well"])
        status["sources"]["intervals"] = {"ok": True}
        print(f"Intervals: {len(got['rows'])} activities, {len(got['well'])} wellness days in window")
        if got.get("skipped_strava"):
            print(f"Warning: skipped {got['skipped_strava']} empty STRAVA-sourced activities")
        fill = {f: 0 for f in intervals_sync.FIELDS}
        for row in got["rows"].values():
            for f, v in zip(intervals_sync.FIELDS, row.split("|")):
                fill[f] += v != ""
        print("Fields filled: " + ", ".join(f"{f} {c}/{len(got['rows'])}" for f, c in fill.items()))
        if got.get("gap_check"):
            print(f"GAP units look like speed: {got['gap_check']}")
        if os.environ.get("SHOW_FIELD_NAMES") == "1":  # names only, never values
            print("API field names with data: " + " ".join(got.get("present_keys", [])))
    except intervals_sync.IntervalsError as e:
        status["sources"]["intervals"] = {"ok": False, "error": str(e)}
        print(f"Intervals failed: {e}")

    # Planned workouts and races (Intervals calendar); a failure here never fails the run
    if status["sources"]["intervals"]["ok"] and (fetch_events or fetch is intervals_sync.fetch):
        try:
            events, ev_names = (fetch_events or intervals_sync.fetch_events)()
            data["events"] = events
            print(f"Planned: {len(events)} workouts/races in the next 3 weeks")
            if os.environ.get("SHOW_FIELD_NAMES") == "1":
                print("Event field names: " + " ".join(ev_names))
        except intervals_sync.IntervalsError as e:
            print(f"Planned workouts not fetched: {e}")

    # Heart-rate settings (max HR for the race predictor); optional
    if status["sources"]["intervals"]["ok"] and (fetch_athlete or live):
        try:
            data["athlete"] = (fetch_athlete or intervals_sync.fetch_athlete)()
            print("Athlete settings: " + (", ".join(sorted(data["athlete"])) or "none set"))
        except intervals_sync.IntervalsError as e:
            print(f"Athlete settings not fetched: {e}")

    # Shoes: which pairs there are; the kilometres are added up here
    if status["sources"]["intervals"]["ok"] and (fetch_shoes or live):
        try:
            data["shoes"] = (fetch_shoes or intervals_sync.fetch_shoes)()
        except intervals_sync.IntervalsError as e:
            print(f"Shoes not fetched: {e}")
    if data.get("shoes"):
        runs = [(k, float(a["km"])) for k, a in ((k, dict(zip(intervals_sync.FIELDS, r.split("|")))) for k, r in data["acts"].items()) if a.get("sport") == "R" and a.get("km")]
        data["shoes"] = shoes.with_km(data["shoes"], runs)

    # Streams for activities that do not have them yet (newest first, capped per run)
    missing = sorted((k for k in data["acts"] if k not in streams and data["ids"].get(k)), reverse=True)
    fetched = failed = 0
    for key in missing[:MAX_STREAMS_PER_RUN]:
        try:
            s = fetch_streams(data["ids"][key])
            streams[key] = s or {}  # {} = checked, nothing there; do not ask again
            fetched += 1
        except intervals_sync.IntervalsError:
            failed += 1
    if missing:
        print(f"Streams: fetched {fetched}, failed {failed}, still missing {max(0, len(missing) - fetched)}")

    # Steps, distance, floors and calories: the watch while worn, the iPhone in the holes
    data["mix"] = wear.mix(data["off"], data["apple_h"], data.get("mix"), data.get("seen"))
    keep = (readiness.local_now(now).date() - timedelta(days=KEEP_MINUTES)).isoformat()
    data["apple_h"] = {d: v for d, v in data["apple_h"].items() if d >= keep}
    data["seen"] = {d: v for d, v in data.get("seen", {}).items() if d >= keep}
    print(f"Watch wear known for {len(data['mix'])} days; iPhone with time of day for {len(data['apple_h'])} days")

    # Readiness for the last 60 days (as of 07:00 each day, so it only changes when its inputs do)
    local = readiness.local_now(now)
    today = local.date().isoformat()
    data["readiness"] = readiness.compute_range(data, today, 60)
    if data["readiness"]:
        last = max(data["readiness"])
        print(f"Readiness: {len(data['readiness'])} days, latest {last} ({data['readiness'][last]['band']})")
    loads = [end for end, _ in readiness.parse_acts(data)]
    data["load_since"] = min(loads).date().isoformat() if loads else None  # CTL/ATL are still building up after this
    data["feel_cmp"] = readiness.agreement(data["readiness"], today)

    # Race predictions, aerobic efficiency, heart-rate drift
    F = intervals_sync.FIELDS
    data["perf"] = {
        "predict": performance.predict(data, F, today),
        "eff": performance.efficiency(data, F, today),
        "drift": performance.drift(streams, performance.runs(data, F)),
    }
    pr = data["perf"]["predict"] or {}
    print(f"Performance: {pr.get('n', 0)} runs in the predictor window, prediction {'yes' if pr.get('vdot') else 'not yet'}; "
          f"efficiency {'yes' if data['perf']['eff'] else 'not yet'}; drift {len(data['perf']['drift'])} runs")

    data["signs"], data["rest"] = signs.unusual(data, today), signs.resting(data, today)
    print("Unusual nights: checked")

    plan_today(data, today, local.hour, status, post_workout or (intervals_sync.post_workout if live else None))

    data_changed = data != old_data
    streams_changed = set(streams) != old_streams_keys
    if data_changed or not (site / "data.enc.json").exists():
        _write_json(site / "data.enc.json", box.encrypt(data))
    if streams_changed or not (site / "streams.enc.json").exists():
        _write_json(site / "streams.enc.json", box.encrypt(streams))
    apple_days = sorted(data.get("apple", {}))
    if apple_days:  # filled by the iPhone shortcut (apple_ingest.py); fresh = within 2 days
        fresh = apple_days[-1] >= (now.date() - timedelta(days=2)).isoformat()
        status["sources"]["apple"] = {"ok": fresh, "last": apple_days[-1]}
    else:
        status["sources"]["apple"] = {"ok": None, "note": "not set up yet"}
    status["changed"] = data_changed or streams_changed
    _write_json(site / "status.json", status)
    print(f"Stored: {len(data['acts'])} activities, {len(data['well'])} wellness days, {len(data.get('garmin', {}))} Garmin days, "
          f"{sum(1 for v in streams.values() if v)} streams; changed={status['changed']}")
    return status


PLAN_MOVE = 15   # readiness points


def plan_today(data, today, hour, status, post_workout):
    """Fix today's suggested run once (after the night's data is in) and write it to the calendar.
    It is worked out again only if the readiness score moved a lot since (a morning check-in, late sleep data)."""
    plans = {d: p for d, p in (data.get("plan") or {}).items() if d >= (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=30)).strftime("%Y-%m-%d")}
    data["plan"] = plans
    r = data["readiness"].get(today)
    done = any(k[:10] == today for k in data["acts"])
    old = plans.get(today)
    if data.get("rest"):
        plans[today] = {"kind": "rest", "min": 0, "he": "מנוחה", "title": "Rest day", "text": "", "mode": True,
                        "why": "מצב מנוחה פעיל, אז לא נשלחות הצעות לאימון."}
        return
    if old and old.get("mode"):                                   # rest mode was switched off today
        del plans[today]
        old = None
    moved = old and r and not done and not old.get("own") and abs(r["score"] - old.get("score", -99)) >= PLAN_MOVE and hour <= 18
    if r and (moved or (not old and ("sleep" in r["factors"] or hour >= 10))):
        p = planner.suggest(data, intervals_sync.FIELDS, today, r)
        if p:
            plans[today] = {**p, "score": r["score"]}   # not posted yet: the same calendar entry is overwritten
            print("Suggested workout: " + ("updated, readiness changed" if old else "ready for today"))
    p = plans.get(today)
    if not p:
        return
    events = [e for e in data.get("events") or [] if e.get("start", "")[:10] == today]
    p["own"] = any(not e.get("ours") for e in events) or None
    if not p["own"]:
        p.pop("own")
    if (post_workout and status["sources"]["intervals"]["ok"] and os.environ.get("AUTO_WORKOUT", "").lower() != "off"
            and planner.should_post(p, events, done, hour)):
        try:
            p["event"] = post_workout(today, p)
            p["posted"] = True
            print("Suggested workout: written to the Intervals calendar")
        except intervals_sync.IntervalsError as e:
            print(f"Suggested workout not written: {e}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=0)
    args = p.parse_args()
    days = args.days or (45 if datetime.now(timezone.utc).hour == 1 else 10)
    status = run(days)
    if not status["sources"]["intervals"]["ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()

"""Step 1 smoke test: print the last N activities from Intervals.icu.

Usage:  py sync/intervals_latest.py [N]      (default 5)

Needs INTERVALS_API_KEY and INTERVALS_ATHLETE_ID (env vars or ~/.config/intervals/.env).
Standard library only.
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

BASE = "https://intervals.icu/api/v1"


def api_get(path, params, api_key, retries=3):
    query = "&".join(f"{k}={v}" for k, v in params.items())
    url = f"{BASE}{path}?{query}" if query else f"{BASE}{path}"
    auth = base64.b64encode(f"API_KEY:{api_key}".encode()).decode()
    # Intervals sits behind Cloudflare, which blocks the default "Python-urllib" User-Agent (error 1010).
    req = urllib.request.Request(
        url, headers={"Authorization": f"Basic {auth}", "User-Agent": "training-dashboard/1.0"}
    )
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise SystemExit(f"Intervals refused the key (HTTP {e.code}). Check the key and athlete id.")
            if e.code == 429 or e.code >= 500:
                if attempt < retries:
                    time.sleep(2 * attempt)
                    continue
            raise SystemExit(f"Intervals HTTP {e.code} on {path}")
        except urllib.error.URLError as e:
            if attempt < retries:
                time.sleep(2 * attempt)
                continue
            raise SystemExit(f"Network error: {e.reason}")


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    api_key = envload.get("INTERVALS_API_KEY")
    athlete = envload.get("INTERVALS_ATHLETE_ID")

    today = date.today()
    acts = api_get(
        f"/athlete/{athlete}/activities",
        {"oldest": (today - timedelta(days=90)).isoformat(), "newest": today.isoformat()},
        api_key,
    )
    acts.sort(key=lambda a: a.get("start_date_local") or "", reverse=True)

    if not acts:
        print("No activities in the last 90 days.")
        return

    sources = {}
    for a in acts:
        src = a.get("source") or "?"
        sources[src] = sources.get(src, 0) + 1

    if os.environ.get("GITHUB_ACTIONS"):
        # Public repo = public logs. Print only a summary, never names, HR or other health data.
        latest = acts[0]
        print("Connection to Intervals OK")
        print(f"Activities in last 90 days: {len(acts)}")
        print(f"Latest activity: {(latest.get('start_date_local') or '')[:10]} ({latest.get('type') or '?'})")
        print("Sources: " + ", ".join(f"{k}={v}" for k, v in sorted(sources.items())))
        if sources.get("STRAVA"):
            print("Warning: some activities came via STRAVA; the API returns those empty.")
        return

    print(f"{'date':16} {'type':12} {'min':>5} {'km':>6} {'load':>5} {'HR':>4}  {'source':10} name")
    for a in acts[:n]:
        start = (a.get("start_date_local") or "")[:16].replace("T", " ")
        mins = round((a.get("moving_time") or 0) / 60)
        km = (a.get("distance") or 0) / 1000
        load = a.get("icu_training_load") or ""
        hr = a.get("average_heartrate") or ""
        hr = round(hr) if hr else ""
        print(
            f"{start:16} {str(a.get('type') or '?'):12} {mins:>5} {km:>6.1f} {str(load):>5} {str(hr):>4}  "
            f"{str(a.get('source') or ''):10} {a.get('name') or ''}"
        )

    strava = [a for a in acts if a.get("source") == "STRAVA"]
    if strava:
        print(f"\nWarning: {len(strava)} activities came via STRAVA; the API returns those empty.")


if __name__ == "__main__":
    main()

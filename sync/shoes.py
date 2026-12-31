"""Kilometres on each pair of running shoes.

A pair is kept as gear of type Shoes in Intervals, with our settings as one line in its notes:
  #shoe {"from": "2026-12-01", "km0": 120, "max": 700, "add": ["2026-12-30 18:05"], "end": "2027-05-01"}
Every run belongs to the pair that lists it in "add"; otherwise to the newest pair already in use on that day.
The app (site/index.html, shoeOf) uses the same rule. "max" is a reminder the athlete picks, not a safety limit.
"""
import json
import re

DAY = re.compile(r"^\d{4}-\d\d-\d\d$")


def read(gear):
    """Gear records from Intervals -> [{id, name, from, km0, max, add, end}]. Other gear and other notes are ignored."""
    out = []
    for g in gear or []:
        line = next((x for x in str(g.get("notes") or "").splitlines() if x.startswith("#shoe ")), None)
        if g.get("type") != "Shoes" or not line:
            continue
        try:
            s = json.loads(line[6:])
            km0, top = float(s.get("km0") or 0), float(s.get("max") or 700)
        except (ValueError, TypeError, AttributeError):
            continue
        if not DAY.match(str(s.get("from"))):
            continue
        out.append({"id": str(g.get("id")), "name": str(g.get("name") or "")[:60], "from": s["from"], "km0": km0, "max": top,
                    "add": [str(k)[:16] for k in s.get("add") or []][-500:], **({"end": s["end"]} if DAY.match(str(s.get("end"))) else {})})
    return out


def pair_of(shoes, key):
    """The pair worn in the run that started at `key` ("YYYY-MM-DD HH:MM...")."""
    day = key[:10]
    chosen = next((s for s in shoes if key[:16] in s["add"]), None)
    if chosen:
        return chosen
    using = [s for s in shoes if s["from"] <= day and not (s.get("end") and s["end"] < day)]
    return max(using, key=lambda s: s["from"], default=None)


def with_km(shoes, runs):
    """runs: [(key, km)]. Returns the pairs with "km" (starting kilometres included) and "runs"."""
    out = [{**s, "km": s["km0"], "runs": 0} for s in shoes]
    for key, km in runs:
        s = pair_of(out, key)
        if s:
            s["km"], s["runs"] = round(s["km"] + km, 2), s["runs"] + 1
    return out

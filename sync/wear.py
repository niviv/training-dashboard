"""One daily number from two devices: the watch while it was on the wrist, the iPhone only while it was not.

The watch reports heart rate every 2 minutes as long as it is worn, so a hole in the heart rate means "not on
the wrist". Garmin's daily total already holds everything counted while it was worn; to that we add what the
iPhone counted inside the holes. Nothing is counted twice, and time with the watch never uses the iPhone.
"""
GAP_MIN = 20            # shorter holes are a loose strap or a quick wash, not a watch left on the table
FIELDS = ("steps", "km", "flights", "active_kcal")
DECIMALS = {"km": 2}


def gaps(minutes, end):
    """[[from, to]] minutes of the day with no heart rate, up to `end` (1440 for a day that is over)."""
    out, last = [], 0
    for m in sorted(minutes) + [end]:
        m = min(m, end)
        if m - last >= GAP_MIN:
            out.append([last, m])
        last = max(last, m)
    return out


def refresh(stored, new, garmin_before, garmin_now):
    """Keep "off the wrist" in step with the watch totals. When the watch synced late, a day's total grows; holes
    found before that are out of date, and adding the iPhone on top of them would count the same steps twice."""
    grew = {d for d, v in garmin_now.items() if v.get("steps") != garmin_before.get(d, {}).get("steps")}
    return {**{d: x for d, x in stored.items() if d not in grew}, **new}


def off_share(off, hour):
    """How much of this hour (0..1) the watch was off the wrist."""
    a, b = hour * 60, hour * 60 + 60
    return sum(max(0, min(b, y) - max(a, x)) for x, y in off) / 60


def is_off(off, minute):
    return any(a <= minute < b for a, b in off)


def from_phone(off, counted):
    """What the iPhone adds: {field: amount}. counted = {field: [[minute, number], ...]}: exact, or {field: [24 numbers]}:
    an hour the watch was worn part of the time gives its share."""
    out = {}
    for f in FIELDS:
        row = counted.get(f)
        if row:
            if isinstance(row[0], list):
                v = sum(x for t, x in row if is_off(off, t))
            else:
                v = sum((x or 0) * off_share(off, h) for h, x in enumerate(row[:24]))
            nd = DECIMALS.get(f, 0)
            out[f] = round(v, nd) if nd else round(v)
    return out


def mix(off_days, apple_h, before=None):
    """{day: {"off": [[from, to]], "add": {field: amount}}} for every day we know when the watch was worn.
    "add" is missing when the iPhone sent no times for that day. `before` = the stored answer, kept for old days
    whose minutes were already cleared."""
    out = {}
    for d, off in off_days.items():
        out[d] = {"off": off}
        if apple_h.get(d):
            out[d]["add"] = from_phone(off, apple_h[d])
        elif (before or {}).get(d, {}).get("off") == off:
            out[d] = before[d]
    return out

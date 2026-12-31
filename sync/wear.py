"""One daily number from two devices: the watch first, the iPhone only for what the watch missed.

The watch reports heart rate every 2 minutes as long as it is worn, so a hole in the heart rate means "not on
the wrist". But a watch in a bag still counts steps, and Garmin gives no steps by the hour, so a hole alone does
not mean the steps were missed. We therefore compare totals between two syncs of the watch: if the iPhone
counted more than the watch did over the same time, the watch missed the difference. Only that is added, and
never more than the iPhone counted inside the holes. When both counted the same steps, the watch's number stays.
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


def entries(off, row):
    """[(minute, number, share of it inside the holes)] from [[minute, number], ...] or [24 numbers by the hour]."""
    if row and isinstance(row[0], list):
        return [(t, x, 1.0 if any(a <= t < b for a, b in off) else 0.0) for t, x in row]
    return [(h * 60 + 30, x, off_share(off, h)) for h, x in enumerate((row or [])[:24]) if x]


def missed(off, row, seen):
    """(steps the watch missed, steps the iPhone counted inside the holes).
    seen = [[minute, the watch's total so far], ...]; the last one is the day's total."""
    rows, start, before, add, inside = entries(off, row), 0, 0, 0.0, 0.0
    seen = [x for x in seen if x[1] is not None] or [[1440, 0]]
    if seen[-1][0] < 1440:                              # after the last sync the watch has told us nothing
        seen = seen + [[1440, seen[-1][1]]]
    for i, (minute, total) in enumerate(seen):
        end = 1441 if i == len(seen) - 1 else minute
        part = [(x, s) for t, x, s in rows if start <= t < end]
        phone, holes = sum(x for x, _ in part), sum(x * s for x, s in part)
        more = phone - max(0, total - before)
        inside += holes
        if holes and more > max(50, 0.1 * phone):       # less than that is two devices counting slightly differently
            add += min(more, holes)
        start, before = end, total
    return round(add), round(inside)


def from_phone(off, counted, seen):
    """What the iPhone adds: {field: amount}. Distance, floors and calories follow the same share as the steps."""
    out, share = {}, 1.0
    if counted.get("steps"):
        out["steps"], inside = missed(off, counted["steps"], seen)
        share = out["steps"] / inside if inside else 0.0
    for f in FIELDS[1:]:
        if counted.get(f):
            v = share * sum(x * s for _, x, s in entries(off, counted[f]))
            nd = DECIMALS.get(f, 0)
            out[f] = round(v, nd) if nd else round(v)
    return out


def note(seen, days):
    """Remember the watch's running total at each sync: {day: [[minute, steps], ...]}."""
    out = {d: [list(x) for x in v] for d, v in seen.items()}
    for d, g in days.items():
        if g.get("steps") is None:
            continue
        asof = str(g.get("asof") or "")
        minute = int(asof[11:13]) * 60 + int(asof[14:16]) if asof[:10] == d and len(asof) >= 16 else 1440
        row = out.setdefault(d, [])
        while row and (row[-1][0] >= minute or row[-1][1] > g["steps"]):
            row.pop()
        row.append([minute, g["steps"]])
    return out


def mix(off_days, apple_h, before=None, seen=None):
    """{day: {"off": [[from, to]], "add": {field: amount}, "same": steps both devices counted in the holes}} for
    every day we know when the watch was worn. "add" is missing when the iPhone sent no times for that day.
    `before` = the stored answer, kept for old days whose minutes were already cleared."""
    out = {}
    for d, off in off_days.items():
        out[d] = {"off": off}
        if apple_h.get(d):
            out[d]["add"] = from_phone(off, apple_h[d], (seen or {}).get(d) or [])
            both = missed(off, apple_h[d].get("steps") or [], (seen or {}).get(d) or [])
            if both[1] - both[0] > 50:
                out[d]["same"] = both[1] - both[0]
        elif (before or {}).get(d, {}).get("off") == off:
            out[d] = before[d]
    return out

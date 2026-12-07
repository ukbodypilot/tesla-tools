"""Derived views over the poller's readings: trips, battery history, parked drain, awake time.

All read-only over tesla.db. Readings are sparse (the car is only read once it has stayed awake
~30 min, then every few minutes while driving), so trips start late; the reading taken before a
trip (where the car was parked) supplies the true start odometer, battery and place.
"""
from __future__ import annotations

import bisect
import datetime as dt
import pathlib
import sqlite3
import statistics

import charging

TRIP_GAP = 20 * 60          # driving readings further apart than this are separate trips
UNSEEN_MILES = 0.5          # odometer moved this much between readings no trip covers: a drive nobody saw
DRAIN_MIN_HOURS = 8         # shorter parked stretches say little: range wobbles by a mile or so
DRAIN_CHARGE_MILES = 3.0    # range up by more than this while "unplugged": charged between readings


def _con(db_path: pathlib.Path) -> sqlite3.Connection:
    c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    c.row_factory = sqlite3.Row
    return c


def _reads(db_path, since: float) -> list[dict]:
    with _con(db_path) as c:
        # One reading before the window too, so a trip that starts at the edge has its baseline.
        prev = c.execute("SELECT ts FROM reads WHERE ts < ? ORDER BY ts DESC LIMIT 1", (since,)).fetchone()
        start = prev["ts"] if prev else since
        return [dict(r) for r in c.execute(
            "SELECT ts, mode, battery_level, battery_range, charging_state, odometer, latitude, longitude, "
            "speed, shift_state, outside_temp, sentry_mode FROM reads WHERE ts >= ? ORDER BY ts", (start,))]


def track(db_path, since: float, until: float | None = None) -> list[list]:
    with _con(db_path) as c:
        rows = c.execute("SELECT ts, latitude, longitude, speed, mode FROM reads WHERE ts >= ? AND ts <= ? "
                         "AND latitude IS NOT NULL ORDER BY ts", (since, until or 9e12)).fetchall()
    return [[r["ts"], r["latitude"], r["longitude"], r["speed"], r["mode"]] for r in rows]


def trips(db_path, days: float, pack_kwh: float) -> list[dict]:
    since = dt.datetime.now().timestamp() - days * 86400
    rs = _reads(db_path, since)
    places = charging._places()
    out, i = [], 0
    covered = set()                  # k: the step from rs[k] to rs[k+1] belongs to a trip seen driving
    while i < len(rs):
        if rs[i]["mode"] != "driving":
            i += 1
            continue
        j = i
        while j + 1 < len(rs) and rs[j + 1]["mode"] == "driving" and rs[j + 1]["ts"] - rs[j]["ts"] <= TRIP_GAP:
            j += 1
        base = rs[i - 1] if i > 0 else None
        end = rs[j + 1] if j + 1 < len(rs) and rs[j + 1]["ts"] - rs[j]["ts"] <= TRIP_GAP * 2 else rs[j]
        drive = rs[i:j + 1]
        covered.update(range(max(i - 1, 0), j + 1 if end is not drive[-1] else j))
        first = drive[0]
        odo0 = (base or first)["odometer"]
        dist = (end["odometer"] - odo0) if end["odometer"] is not None and odo0 is not None else None
        seen = (end["odometer"] - first["odometer"]) if end["odometer"] and first["odometer"] else None
        b0 = (base or first)["battery_level"]
        used = (b0 - end["battery_level"]) if b0 is not None and end["battery_level"] is not None else None
        if base and base["charging_state"] not in (None, "Disconnected"):
            used = None                       # was plugged in before: the start % is not the trip's
        wh_mi = (used / 100 * pack_kwh * 1000 / dist) if used and dist and dist > 0.5 and used > 0 else None
        pts = [[r["latitude"], r["longitude"]] for r in ([base] if base else []) + drive + ([end] if end is not drive[-1] else [])
               if r and r["latitude"] is not None]
        start_ll = (base or first)
        out.append({
            "start": first["ts"], "end": end["ts"], "baseline_ts": base["ts"] if base else None,
            "from": charging._place(start_ll["latitude"], start_ll["longitude"], places),
            "to": charging._place(end["latitude"], end["longitude"], places),
            "from_ll": [start_ll["latitude"], start_ll["longitude"]],
            "to_ll": [end["latitude"], end["longitude"]],
            "miles": round(dist, 1) if dist is not None else None,
            "miles_seen": round(seen, 1) if seen is not None else None,
            "battery_start": b0, "battery_end": end["battery_level"],
            "pct_used": round(used, 1) if used is not None else None,
            "wh_per_mile": round(wh_mi) if wh_mi else None,
            "max_mph": max((r["speed"] or 0) for r in drive),
            "outside_temp": first["outside_temp"],
            "readings": len(drive), "points": pts, "unseen": False,
        })
        i = j + 1
    out += [_unseen(a, b, places) for k, (a, b) in enumerate(zip(rs, rs[1:]))
            if k not in covered and b["ts"] >= since
            and a["odometer"] is not None and b["odometer"] is not None
            and b["odometer"] - a["odometer"] >= UNSEEN_MILES]
    return sorted(out, key=lambda t: t["end"], reverse=True)


def _unseen(a: dict, b: dict, places) -> dict:
    """Driving known only from the odometer: some time between readings a and b, one drive or several.
    No route, speed or efficiency; the battery change also holds whatever parking drained."""
    plugged = any(r["charging_state"] not in (None, "Disconnected") for r in (a, b))
    used = None
    if not plugged and a["battery_level"] is not None and b["battery_level"] is not None \
            and a["battery_level"] >= b["battery_level"]:
        used = round(a["battery_level"] - b["battery_level"], 1)
    return {
        "start": a["ts"], "end": b["ts"], "baseline_ts": a["ts"],
        "from": charging._place(a["latitude"], a["longitude"], places),
        "to": charging._place(b["latitude"], b["longitude"], places),
        "from_ll": [a["latitude"], a["longitude"]], "to_ll": [b["latitude"], b["longitude"]],
        "miles": round(b["odometer"] - a["odometer"], 1), "miles_seen": 0.0,
        "battery_start": a["battery_level"], "battery_end": b["battery_level"], "pct_used": used,
        "wh_per_mile": None, "max_mph": None, "outside_temp": None, "readings": 0,
        "points": [[r["latitude"], r["longitude"]] for r in (a, b) if r["latitude"] is not None],
        "unseen": True,
    }


def _sentry_between(a: dict, b: dict, states: list) -> str:
    """"on", "off" or "mixed" for the time between two readings. Sentry keeps a car awake, so a
    reading that said Sentry followed by mostly sleep means it was switched off after the reading."""
    seen = [s["state"] == "online" for s in states[bisect.bisect_right(states, a["ts"], key=lambda s: s["ts"]):
                                                    bisect.bisect_left(states, b["ts"], key=lambda s: s["ts"])]]
    awake = sum(seen) / len(seen) if seen else None
    if a["sentry_mode"]:
        return "on" if awake is None or awake >= 0.8 else "off" if awake <= 0.2 else "mixed"
    return "mixed" if b["sentry_mode"] and awake is not None and awake >= 0.5 else "off"


def drain_stretches(rs: list[dict], states: list) -> list[dict]:
    """Battery lost while parked and unplugged. Back-to-back readings with the car unmoved are one
    stretch (split where Sentry changes), measured by rated range: battery % comes in whole numbers,
    which over a few hours turns into big steps."""
    fulls = [r["battery_range"] / r["battery_level"] * 100 for r in rs
             if r["battery_range"] and (r["battery_level"] or 0) >= 20]
    if not fulls:
        return []
    full = statistics.median(fulls)
    runs: list[list] = []                       # [first reading, last reading, sentry]
    for a, b in zip(rs, rs[1:]):
        if not (all(r["charging_state"] in (None, "Disconnected") and r["mode"] != "driving"
                    and r["odometer"] is not None and r["battery_range"] is not None for r in (a, b))
                and abs(b["odometer"] - a["odometer"]) < 0.2
                and b["battery_range"] - a["battery_range"] <= DRAIN_CHARGE_MILES):
            continue
        sentry = _sentry_between(a, b, states)
        if runs and runs[-1][1] is a and runs[-1][2] == sentry:
            runs[-1][1] = b
        else:
            runs.append([a, b, sentry])
    out = []
    for a, b, sentry in runs:
        hours = (b["ts"] - a["ts"]) / 3600
        if hours < DRAIN_MIN_HOURS:
            continue
        lost = max(0.0, a["battery_range"] - b["battery_range"])
        out.append({"from": a["ts"], "to": b["ts"], "hours": round(hours, 1), "sentry": sentry,
                    "miles_lost": round(lost, 1), "pct_lost": round(lost / full * 100, 1),
                    "miles_per_day": round(lost / hours * 24, 1),
                    "pct_per_day": round(lost / full * 100 / hours * 24, 2)})
    return out


def battery(db_path, days: float) -> dict:
    since = dt.datetime.now().timestamp() - days * 86400
    rs = [r for r in _reads(db_path, since) if r["battery_level"] is not None]
    series = [[r["ts"], r["battery_level"], r["battery_range"],
               round(r["battery_range"] / r["battery_level"] * 100, 1) if r["battery_range"] and r["battery_level"] else None]
              for r in rs if r["ts"] >= since]
    with _con(db_path) as c:
        every = c.execute("SELECT ts, state FROM states WHERE ts >= ? ORDER BY ts",
                          (rs[0]["ts"] if rs else since,)).fetchall()
    states = [s for s in every if s["ts"] >= since]
    drains = [d for d in drain_stretches(rs, every) if d["to"] >= since]
    medians = {k: round(statistics.median(v), 2) if v else None
               for k in ("on", "off") for v in [[d["pct_per_day"] for d in drains if d["sentry"] == k]]}
    medians_mi = {k: round(statistics.median(v), 1) if v else None
                  for k in ("on", "off") for v in [[d["miles_per_day"] for d in drains if d["sentry"] == k]]}
    awake: dict[str, list[int]] = {}
    for s in states:
        d = dt.date.fromtimestamp(s["ts"]).isoformat()
        awake.setdefault(d, [0, 0])
        awake[d][0] += s["state"] == "online"
        awake[d][1] += 1
    full = [s[3] for s in series if s[3]]
    return {
        "series": series,
        "drains": drains[-30:],
        "drain_median": medians,
        "drain_median_miles": medians_mi,
        "awake_by_day": [[d, round(v[0] / v[1] * 100)] for d, v in sorted(awake.items())],
        "range_at_100_latest": full[-1] if full else None,
        "range_at_100_first": full[0] if full else None,
    }


def activity(db_path, days: float) -> list[dict]:
    since = dt.datetime.now().timestamp() - days * 86400
    with _con(db_path) as c:
        ev = [{"ts": r["ts"], "kind": r["kind"], "text": r["message"]}
              for r in c.execute("SELECT * FROM events WHERE ts >= ?", (since,))]
        al = [{"ts": r["ts"], "kind": "alert", "text": f"{r['message']} — email {r['result']}"}
              for r in c.execute("SELECT * FROM alerts WHERE ts >= ?", (since,))]
        rows = c.execute("SELECT ts, mode, battery_level FROM reads WHERE ts >= ? ORDER BY ts", (since,)).fetchall()
    # Back-to-back readings in the same state become one line.
    rd, run = [], []

    def flush():
        if not run:
            return
        a, b = run[0], run[-1]
        pct = (f", {a['battery_level']:.0f}%" + (f" → {b['battery_level']:.0f}%" if len(run) > 1 and
               round(a["battery_level"]) != round(b["battery_level"]) else "")) if a["battery_level"] is not None else ""
        what = {"driving": "while driving", "charging": "while charging", "parked": "parked"}.get(a["mode"], a["mode"])
        rd.append({"ts": a["ts"], "kind": "read",
                   "text": (f"{len(run)} readings {what}" if len(run) > 1 else f"Read the car: {what}") + pct
                   + (f" (until {dt.datetime.fromtimestamp(b['ts']).strftime('%H:%M')})" if len(run) > 1 else "")})

    for r in rows:
        if run and (r["mode"] != run[-1]["mode"] or r["ts"] - run[-1]["ts"] > 3 * 3600):
            flush()
            run = []
        run.append(r)
    flush()
    return sorted(ev + al + rd, key=lambda e: e["ts"], reverse=True)[:500]

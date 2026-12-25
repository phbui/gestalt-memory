#!/usr/bin/env python3
"""Check a trip itinerary for landing, check-in and checkout gaps.

Usage: trip-check.py TRIP.json [--max-wait-h 3]

TRIP.json holds "flights" and "stays". Times are local ISO strings with a
zone name, so overnight and date-line flights compare correctly.

  flights: [{"id": "ZZ100", "dep": "2030-05-05T18:00", "dep_tz": "America/New_York",
             "arr": "2030-05-06T06:30", "arr_tz": "Europe/Paris"}]
  stays:   [{"name": "Hotel A", "tz": "Europe/Paris",
             "checkin": "2030-05-06T14:00", "checkout": "2030-05-12T11:00",
             "handled_by": "", "accepted": ""}]

A stay with "handled_by" set (for example "host") is still checked for
nights but is never reported as unbooked. A finding is waived only when the
stay's "accepted" field names the reason, so every waiver is written down.

Exit 0 when every finding is waived, 1 when any is open, 2 on bad input.
"""
import argparse
import json
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


def at(s, tz):
    return datetime.fromisoformat(s).replace(tzinfo=ZoneInfo(tz))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("trip")
    ap.add_argument("--max-wait-h", type=float, default=3.0)
    a = ap.parse_args()
    try:
        trip = json.load(open(a.trip))
        flights = sorted(({**f, "d": at(f["dep"], f["dep_tz"]), "a": at(f["arr"], f["arr_tz"])}
                          for f in trip["flights"]), key=lambda f: f["d"])
        stays = sorted(({**s, "i": at(s["checkin"], s["tz"]), "o": at(s["checkout"], s["tz"])}
                        for s in trip["stays"]), key=lambda s: s["i"])
    except (OSError, KeyError, ValueError) as e:
        print(f"BAD INPUT {e}")
        return 2
    limit = timedelta(hours=a.max_wait_h)
    findings = []

    def hours(td):
        return f"{td.total_seconds() / 3600:.1f}h"

    for f in flights:
        # The stay that covers the night after landing is the first one ending after arrival.
        s = next((s for s in stays if s["o"] > f["a"]), None)
        if s is None:
            continue
        if s["i"] > f["a"]:
            nxt = next((g for g in flights if g["d"] > f["a"]), None)
            if nxt and nxt["d"] <= s["i"]:
                continue  # a connection, not a landing into a hotel
            wait = s["i"] - f["a"]
            if wait > limit:
                findings.append((s, f"LANDING GAP {f['id']} lands {f['a']:%a %b %d %H:%M} local, "
                                    f"{s['name']} check-in {s['i']:%a %b %d %H:%M}: {hours(wait)} with no room"))
    for s in stays:
        nxt = next((f for f in flights if f["d"] >= s["o"]), None)
        if nxt:
            gap = nxt["d"] - s["o"]
            # Flag a long daytime gap only when the next leg leaves after the checkout day ends.
            if gap > timedelta(hours=6) and nxt["d"].date() > s["o"].date():
                findings.append((s, f"CHECKOUT GAP {s['name']} checkout {s['o']:%a %b %d %H:%M}, "
                                    f"{nxt['id']} departs {nxt['d']:%a %b %d %H:%M}: {hours(gap)} with no room"))
    for prev, cur in zip(stays, stays[1:]):
        night = prev["o"].date()
        while night < cur["i"].date():
            # Travelling counts as the night's bed: a flight in the air across midnight,
            # or a red-eye leaving that evening or before 06:00 the next morning.
            onboard = any((f["d"].date() <= night and f["a"].date() > night)
                          or (f["d"].date() == night and f["d"].hour >= 18)
                          or (f["d"].date() == night + timedelta(days=1) and f["d"].hour < 6)
                          for f in flights)
            if not onboard:
                findings.append((cur, f"NO BED the night of {night:%a %b %d}, between {prev['name']} and {cur['name']}"))
            night += timedelta(days=1)

    open_count = 0
    for s, msg in findings:
        if s.get("accepted"):
            print(f"WAIVED {msg} (accepted: {s['accepted']})")
        else:
            print(f"OPEN   {msg}")
            open_count += 1
    print(f"trip-check: {open_count} open, {len(findings) - open_count} waived")
    return 1 if open_count else 0


if __name__ == "__main__":
    sys.exit(main())

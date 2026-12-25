"""trip-check.py must flag a dawn landing before check-in and pass once the night before is booked."""
import json
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "tools" / "trip-check.py"

FLIGHTS = [
    {"id": "ZZ100", "dep": "2030-05-05T18:00", "dep_tz": "America/New_York",
     "arr": "2030-05-06T06:30", "arr_tz": "Europe/Paris"},
    {"id": "ZZ200", "dep": "2030-05-12T16:45", "dep_tz": "Europe/Paris",
     "arr": "2030-05-12T18:35", "arr_tz": "Europe/Rome"},
]


def run(tmp_path, checkin, accepted=""):
    trip = {"flights": FLIGHTS, "stays": [
        {"name": "Hotel A", "tz": "Europe/Paris", "checkin": checkin,
         "checkout": "2030-05-12T11:00", "handled_by": "", "accepted": accepted}]}
    p = tmp_path / "trip.json"
    p.write_text(json.dumps(trip))
    r = subprocess.run([sys.executable, str(TOOL), str(p)], capture_output=True, text=True)
    return r.returncode, r.stdout


def test_dawn_landing_before_checkin_is_open(tmp_path):
    code, out = run(tmp_path, "2030-05-06T14:00")
    assert code == 1
    assert "LANDING GAP ZZ100" in out and "7.5h" in out


def test_booking_the_night_before_clears_it(tmp_path):
    code, out = run(tmp_path, "2030-05-05T14:00")
    assert code == 0, out


def test_written_waiver_clears_it(tmp_path):
    code, out = run(tmp_path, "2030-05-06T14:00", accepted="early check-in confirmed by hotel")
    assert code == 0 and "WAIVED" in out

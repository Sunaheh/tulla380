#!/usr/bin/env python3
"""
Tulla380 live-data relay.

Runs in GitHub Actions every ~10 minutes (free, no API key). Browsers can't
call the community ADS-B APIs directly (they send no CORS headers), so this
script fetches server-side and writes data/live.json, which the static site
reads same-origin.

Sources (personal, non-commercial use):
  - adsb.lol   https://api.adsb.lol/v2/type/A388        (global A380 list, ODbL)
  - adsb.fi    https://opendata.adsb.fi/api/v3/lat/...  (point queries, credit in app)
  - adsbdb.com https://api.adsbdb.com/v0/callsign/...    (callsign -> route)

Why route lookup matters: Emirates A380s broadcast alphanumeric ATC
callsigns (EK406 flies as e.g. UAE1CR, changing daily), so matching by
"UAE406" never works. We take every A380 in range, ask adsbdb which route
its callsign is flying, and keep the ones to/from Melbourne.
"""

import json
import math
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

MEL_LAT, MEL_LON = -37.6733, 144.8433
MEL_TZ = ZoneInfo("Australia/Melbourne")
OUT_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "live.json")
UA = {"User-Agent": "Tulla380/1.0 (personal A380 tracker; github.com/Sunaheh/tulla380)"}

# Scheduled A380 movements at Melbourne (local times, verified Dec 2026).
# The app has its own copy for display; this copy is only for matching a
# live aircraft to the right flight when two share a route (EK406/EK408).
SCHEDULE = [
    {"id": "ek409", "flight": "EK409", "type": "DEP", "time": "06:15", "origin": "MEL", "dest": "DXB"},
    {"id": "ek406", "flight": "EK406", "type": "ARR", "time": "06:25", "origin": "DXB", "dest": "MEL"},
    {"id": "sq237", "flight": "SQ237", "type": "ARR", "time": "12:10", "origin": "SIN", "dest": "MEL"},
    {"id": "sq228", "flight": "SQ228", "type": "DEP", "time": "16:20", "origin": "MEL", "dest": "SIN"},
    {"id": "ek407", "flight": "EK407", "type": "DEP", "time": "22:30", "origin": "MEL", "dest": "DXB"},
    {"id": "ek408", "flight": "EK408", "type": "ARR", "time": "23:20", "origin": "DXB", "dest": "MEL"},
]

# adsb.fi point queries along the approach corridors (250 NM max each).
ADSBFI_POINTS = [
    ("MEL", MEL_LAT, MEL_LON),
    ("ADL", -34.9450, 138.5306),
    ("PER", -31.9403, 115.9672),
    ("SYD", -33.9461, 151.1772),
    ("CBR", -35.3069, 149.1950),
    ("ASP", -23.8067, 133.9020),
    ("DRW", -12.4147, 130.8767),
    ("BNE", -27.3842, 153.1175),
    ("SIN", 1.3644, 103.9915),
    ("DXB", 25.2532, 55.3657),
]


def fetch_json(url, timeout=30, retries=2):
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as e:  # noqa: BLE001 - retry transient network/TLS failures
            last_err = e
            if attempt < retries:
                time.sleep(3 * (attempt + 1))
    raise last_err


def distance_nm(lat1, lon1, lat2, lon2):
    p = math.radians
    a = (math.sin(p(lat2 - lat1) / 2) ** 2
         + math.cos(p(lat1)) * math.cos(p(lat2)) * math.sin(p(lon2 - lon1) / 2) ** 2)
    return 3440.065 * 2 * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1, lon1, lat2, lon2):
    p = math.radians
    y = math.sin(p(lon2 - lon1)) * math.cos(p(lat2))
    x = (math.cos(p(lat1)) * math.sin(p(lat2))
         - math.sin(p(lat1)) * math.cos(p(lat2)) * math.cos(p(lon2 - lon1)))
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def normalise(ac, source):
    """ADSBExchange-v2 aircraft record -> our shape, or None if unusable."""
    lat, lon = ac.get("lat"), ac.get("lon")
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return None
    alt = ac.get("alt_baro")
    on_ground = alt == "ground"
    return {
        "hex": str(ac.get("hex") or "").lower(),
        "callsign": str(ac.get("flight") or "").strip().upper(),
        "reg": str(ac.get("r") or "").strip().upper(),
        "type": str(ac.get("t") or "").strip().upper(),
        "lat": lat,
        "lon": lon,
        "alt_ft": 0 if on_ground else (int(alt) if isinstance(alt, (int, float)) else None),
        "gs_kt": round(ac["gs"]) if isinstance(ac.get("gs"), (int, float)) else None,
        "track": ac.get("track") if isinstance(ac.get("track"), (int, float)) else None,
        "on_ground": on_ground,
        "seen_pos_s": ac.get("seen_pos") if isinstance(ac.get("seen_pos"), (int, float)) else 9999,
        "source": source,
        "distance_nm": round(distance_nm(MEL_LAT, MEL_LON, lat, lon), 1),
        "bearing_from_mel": round(bearing_deg(MEL_LAT, MEL_LON, lat, lon)),
    }


def collect_aircraft(errors):
    """Merge A380s from adsb.lol (global type list) + adsb.fi (point queries)."""
    by_hex = {}

    def add(ac, source):
        n = normalise(ac, source)
        if not n or n["type"] not in ("A388", ""):
            return
        key = n["hex"] or f"{n['callsign']}-{n['reg']}"
        prev = by_hex.get(key)
        if prev is None or n["seen_pos_s"] < prev["seen_pos_s"]:
            by_hex[key] = n

    try:
        data = fetch_json("https://api.adsb.lol/v2/type/A388")
        for ac in data.get("ac") or []:
            add(ac, "adsb.lol")
    except Exception as e:  # noqa: BLE001 - relay must keep going
        errors.append(f"adsb.lol: {e}")

    for name, lat, lon in ADSBFI_POINTS:
        time.sleep(1.1)  # adsb.fi public limit: 1 req/s
        try:
            data = fetch_json(f"https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/250")
            for ac in data.get("ac") or []:
                if str(ac.get("t") or "").upper() == "A388":
                    add(ac, "adsb.fi")
        except Exception as e:  # noqa: BLE001
            errors.append(f"adsb.fi {name}: {e}")

    return list(by_hex.values())


def route_for(callsign, cache):
    if callsign in cache:
        return cache[callsign]
    route = None
    try:
        data = fetch_json(f"https://api.adsbdb.com/v0/callsign/{callsign}", timeout=12)
        fr = (data.get("response") or {}).get("flightroute") or {}
        origin = (fr.get("origin") or {}).get("iata_code")
        dest = (fr.get("destination") or {}).get("iata_code")
        if origin and dest:
            route = {"origin": origin, "dest": dest}
    except Exception:  # noqa: BLE001 - unknown callsign just means no match
        route = None
    cache[callsign] = route
    time.sleep(0.25)
    return route


def eta_seconds(ac):
    """Rough touchdown ETA for an inbound aircraft, from distance + groundspeed."""
    dist = ac["distance_nm"]
    gs = ac["gs_kt"] or 460
    if dist > 400:
        # Cruise: route is a bit longer than great-circle; descent/approach
        # adds time the raw distance/speed maths misses.
        return int(dist * 1.04 / max(gs, 380) * 3600 + 10 * 60)
    if dist > 120:
        return int(dist * 1.05 / max(gs * 0.92, 300) * 3600 + 6 * 60)
    # Final approach: decelerating to ~150 kt on final.
    eff = max(150, min(gs, 320) * 0.82)
    return max(120, int(dist / eff * 3600 + 90))


def scheduled_instances(now_mel):
    """Each scheduled flight's instance nearest to now (today or tomorrow)."""
    out = []
    for f in SCHEDULE:
        hh, mm = map(int, f["time"].split(":"))
        best = None
        for day_offset in (-1, 0, 1):
            day = (now_mel + timedelta(days=day_offset)).date()
            inst = datetime(day.year, day.month, day.day, hh, mm, tzinfo=MEL_TZ)
            if best is None or abs((inst - now_mel).total_seconds()) < abs((best - now_mel).total_seconds()):
                best = inst
        out.append({**f, "scheduled_at": best})
    return out


def match_flights(aircraft, now_utc, errors):
    now_mel = now_utc.astimezone(MEL_TZ)
    instances = scheduled_instances(now_mel)
    route_cache = {}
    matched = {}
    other_mel = []
    ground_at_mel = []

    for ac in aircraft:
        if ac["on_ground"] and ac["distance_nm"] < 15:
            ground_at_mel.append(ac)

        callsign = ac["callsign"]
        if not callsign or ac["distance_nm"] > 5200:
            continue
        # Only spend route lookups on plausible candidates.
        if not (callsign.startswith(("UAE", "SIA")) or ac["distance_nm"] < 1800):
            continue
        route = route_for(callsign, route_cache)
        if not route or "MEL" not in (route["origin"], route["dest"]):
            continue

        ac = {**ac, "route": route}
        if route["dest"] == "MEL" and not ac["on_ground"]:
            ac["eta_at"] = (now_utc + timedelta(seconds=eta_seconds(ac))).isoformat()
        # Pick the scheduled flight on this route whose time is closest to
        # the projected ETA (arrivals) or to now (departures).
        candidates = [f for f in instances
                      if f["origin"] == route["origin"] and f["dest"] == route["dest"]]
        if not candidates:
            other_mel.append(ac)
            continue
        ref = (datetime.fromisoformat(ac["eta_at"]) if ac.get("eta_at") else now_utc)
        best = min(candidates,
                   key=lambda f: abs((f["scheduled_at"] - ref.astimezone(MEL_TZ)).total_seconds()))
        # Reject matches that are wildly off-schedule (wrong day's flight).
        if abs((best["scheduled_at"] - ref.astimezone(MEL_TZ)).total_seconds()) > 7 * 3600:
            other_mel.append(ac)
            continue
        # An airborne departure matched to a slot hours in the future is
        # yesterday's flight still en route (e.g. last night's EK407 seen
        # over the Indian Ocean the next afternoon), not tonight's.
        if (best["type"] == "DEP" and not ac["on_ground"]
                and (best["scheduled_at"] - now_mel).total_seconds() > 90 * 60):
            other_mel.append(ac)
            continue
        ac["flight_id"] = best["id"]
        ac["scheduled_at"] = best["scheduled_at"].isoformat()
        if ac.get("eta_at"):
            # Delay vs scheduled *gate* arrival; touchdown ETA + ~10 min taxi.
            eta = datetime.fromisoformat(ac["eta_at"])
            ac["delay_min"] = round(((eta + timedelta(minutes=10))
                                      - best["scheduled_at"]).total_seconds() / 60)
        prev = matched.get(best["id"])
        if prev is None or ac["seen_pos_s"] < prev["seen_pos_s"]:
            matched[best["id"]] = ac

    return matched, other_mel, ground_at_mel


def carry_forward(matched, now_utc):
    """Keep last-known position/ETA through ADS-B coverage gaps (e.g. the
    Indian Ocean / outback), clearly marked stale, for up to 6 hours."""
    try:
        with open(OUT_PATH) as fh:
            prev = json.load(fh)
    except Exception:  # noqa: BLE001
        return matched
    for fid, old in (prev.get("flights") or {}).items():
        if fid in matched:
            continue
        try:
            last_seen = datetime.fromisoformat(old["last_seen_at"])
            eta = datetime.fromisoformat(old["eta_at"]) if old.get("eta_at") else None
        except Exception:  # noqa: BLE001
            continue
        age_h = (now_utc - last_seen).total_seconds() / 3600
        if age_h > 6:
            continue
        # Same wrong-day guard for carried-forward departures: never project
        # an airborne aircraft onto a departure slot still hours away.
        sched = old.get("scheduled_at")
        kind = next((f["type"] for f in SCHEDULE if f["id"] == fid), None)
        if kind == "DEP" and sched and not old.get("on_ground"):
            try:
                if (datetime.fromisoformat(sched) - now_utc).total_seconds() > 90 * 60:
                    continue
            except Exception:  # noqa: BLE001
                pass
        if eta and (now_utc - eta).total_seconds() > 45 * 60:
            continue  # should have landed by now; stop projecting
        old = {**old, "stale": True}
        matched[fid] = old
    return matched


def main():
    now_utc = datetime.now(timezone.utc)
    errors = []
    aircraft = collect_aircraft(errors)
    matched, other_mel, ground = match_flights(aircraft, now_utc, errors)

    for ac in matched.values():
        ac.setdefault("stale", False)
        ac["last_seen_at"] = (now_utc - timedelta(seconds=ac.get("seen_pos_s") or 0)).isoformat()
    matched = carry_forward(matched, now_utc)

    payload = {
        "generated_at": now_utc.isoformat(),
        "generated_at_mel": now_utc.astimezone(MEL_TZ).strftime("%Y-%m-%d %H:%M:%S %Z"),
        "flights": matched,
        "other_a380_mel": other_mel,
        "ground_at_mel": ground,
        "a380_seen_worldwide": len(aircraft),
        "errors": errors,
        "sources": ["adsb.lol (ODbL)", "adsb.fi", "adsbdb.com"],
    }
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w") as fh:
        json.dump(payload, fh, indent=1)
    print(f"{payload['generated_at_mel']}: {len(aircraft)} A380s seen, "
          f"matched {sorted(matched)}, ground at MEL {len(ground)}, errors {errors}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

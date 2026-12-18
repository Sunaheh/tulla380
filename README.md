# Tulla380

Live A380 tracker for Melbourne Airport (Tullamarine / YMML): the six daily
Emirates and Singapore Airlines A380 movements, with live position, ETA and
delay estimate, wind/runway prediction, and plane-spotting locations.

**Live site:** https://sunaheh.github.io/tulla380/

## How the live data works (free, no API key)

The original version only had a hardcoded schedule plus a manual delay
offset, and its ADS-B lookup could never work in a browser:

- The community ADS-B APIs send no CORS headers, so a static page cannot
  fetch them directly.
- Emirates A380s broadcast alphanumeric ATC callsigns (EK406 flies as e.g.
  `UAE1CR`, changing daily), so matching by `UAE406` never matches.
- It only looked within 250 NM of Melbourne, so inbound flights were
  invisible until ~35 minutes out, and aircraft on the ground were filtered
  out entirely.

Now a GitHub Actions job (`.github/workflows/live-data.yml`) runs
`scripts/update_live.py` about every 10 minutes. It:

1. Fetches every A380 worldwide from [adsb.lol](https://adsb.lol) (ODbL),
   plus A380s near MEL/ADL/PER/SYD/CBR/ASP/DRW/BNE from
   [adsb.fi](https://adsb.fi).
2. Asks [adsbdb.com](https://www.adsbdb.com) which route each candidate
   callsign is flying, and keeps the ones to/from Melbourne.
3. Matches each aircraft to its scheduled flight, estimates touchdown ETA
   from live distance and groundspeed, and writes `data/live.json`.
4. Carries the last known position/ETA forward (marked stale) through
   ADS-B coverage gaps over the Indian Ocean and the outback.

The static site reads `data/live.json` same-origin and re-checks every
minute. Weather and runway prediction use Open-Meteo.

## Honest limitations

- Data is up to ~10 minutes old (GitHub Actions schedule; sometimes longer).
- Community ADS-B coverage has gaps, especially over the ocean/outback and
  for parked aircraft with transponders off. A flight can drop out and
  reappear; last-seen data is labelled.
- ETAs are estimates from position/speed, not airline-published times.
  There is no gate, boarding, or cancellation info — that needs a paid
  flight-status API.
- The schedule (EK406/EK407/EK408/EK409, SQ228/SQ237) is the December 2026
  pattern and will drift with seasonal timetable changes. Flights can be
  edited in the app.
- GitHub disables scheduled workflows in public repos after ~60 days
  without repository activity; if live data stops, re-enable the workflow
  in the Actions tab.

## Files

- `index.html` — the whole app (single file, Tailwind CDN)
- `scripts/update_live.py` — live-data relay (stdlib only)
- `data/live.json` — latest relay output, committed by the workflow
- `manifest.webmanifest`, `service-worker.js`, `icons/` — installable PWA

Personal, non-commercial use. Confirm times with the airline/airport
before heading out to spot.

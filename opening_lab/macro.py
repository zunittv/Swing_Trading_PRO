
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import re

import requests
from bs4 import BeautifulSoup

NY = ZoneInfo("America/New_York")
BASE = Path(__file__).resolve().parent
CACHE = BASE / "data" / "macro_calendar.json"

HIGH_IMPACT_BLS = [
    "Employment Situation",
    "Consumer Price Index",
    "Producer Price Index",
    "Job Openings and Labor Turnover Survey",
    "Employment Cost Index",
]

FOMC_2026 = [
    ("2026-01-28", "FOMC decision"),
    ("2026-03-18", "FOMC decision"),
    ("2026-04-29", "FOMC decision"),
    ("2026-06-17", "FOMC decision"),
    ("2026-07-29", "FOMC decision"),
    ("2026-09-16", "FOMC decision"),
    ("2026-10-28", "FOMC decision"),
    ("2026-12-09", "FOMC decision"),
]


def _fresh(minutes=360):
    return CACHE.exists() and (datetime.now().timestamp() - CACHE.stat().st_mtime) < minutes * 60


def _save(v):
    CACHE.parent.mkdir(exist_ok=True)
    tmp = CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(v, indent=2), encoding="utf-8")
    tmp.replace(CACHE)


def get_macro_calendar(force: bool = False) -> dict:
    if not force and _fresh():
        try:
            return json.loads(CACHE.read_text(encoding="utf-8"))
        except Exception:
            pass

    now = datetime.now(NY)
    events = []
    errors = []

    try:
        url = f"https://www.bls.gov/schedule/{now.year}/home.htm"
        r = requests.get(url, timeout=6, headers={"User-Agent": "SwingScorePro/8.0"})
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for tr in soup.find_all("tr"):
            cells = [" ".join(td.stripped_strings) for td in tr.find_all(["td", "th"])]
            if len(cells) < 3:
                continue
            rowtext = " | ".join(cells)
            if not any(name.lower() in rowtext.lower() for name in HIGH_IMPACT_BLS):
                continue
            # BLS list views generally expose Date | Time | Release.
            date_text, time_text = cells[0], cells[1]
            release = " | ".join(cells[2:])
            try:
                dt = datetime.strptime(date_text.strip(), "%A, %B %d, %Y").replace(tzinfo=NY)
            except Exception:
                try:
                    dt = datetime.strptime(date_text.strip(), "%B %d, %Y").replace(tzinfo=NY)
                except Exception:
                    continue
            if dt.date() >= now.date():
                events.append({
                    "date": dt.date().isoformat(),
                    "time_et": time_text,
                    "event": release,
                    "source": "BLS",
                })
    except Exception as exc:
        errors.append(f"BLS calendar: {type(exc).__name__}")

    if now.year == 2026:
        for d, label in FOMC_2026:
            if d >= now.date().isoformat():
                events.append({"date": d, "time_et": "2:00 PM", "event": label, "source": "Federal Reserve"})

    events.sort(key=lambda x: x["date"])
    upcoming = events[:20]
    days_to_high_impact = None
    next_event = upcoming[0] if upcoming else None
    if next_event:
        days_to_high_impact = (datetime.fromisoformat(next_event["date"]).date() - now.date()).days

    out = {
        "timestamp": now.isoformat(timespec="seconds"),
        "events": upcoming,
        "next_event": next_event,
        "days_to_next_event": days_to_high_impact,
        "errors": errors,
    }
    _save(out)
    return out

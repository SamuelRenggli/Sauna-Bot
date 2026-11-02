"""
Sauna-Bot: bucht jeden Montag um 21:30 (Zürich) den 21:30-Slot
"Exklusiver Sauna-Slot à 1.25 h mit Sauna MAW" für den Montag eine Woche später.

Ablauf:
  1. wartet bis kurz vor 21:30
  2. fragt alle ~1.5 s die Acuity-Verfügbarkeit ab
  3. sobald 21:30 frei ist: Formular direkt öffnen, ausfüllen, "Termin bestätigen"

Umgebungsvariablen (siehe .github/workflows/sauna.yml):
  FIRST_NAME, LAST_NAME, EMAIL, PHONE   (GitHub Secrets, PHONE z. B. +41791234567)
  DRY_RUN=true   -> füllt alles aus, klickt aber NICHT auf "Termin bestätigen"
  NO_WAIT=true   -> nicht auf 21:30 warten (für Tests)
  TARGET_DATE    -> YYYY-MM-DD, Standard: heute + 7 Tage
  TARGET_TIME    -> Standard 21:30
"""

import datetime as dt
import os
import re
import sys
import time
from urllib.parse import quote
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

TZ = ZoneInfo("Europe/Zurich")

BASE = "https://app.acuityscheduling.com"
OWNER = "bfefdece"
APPT_TYPE = "18412631"   # Exklusiver Sauna-Slot à 1.25 h mit Sauna MAW
CALENDAR = "4681372"

TARGET_TIME = os.environ.get("TARGET_TIME") or "21:30"
RELEASE_TIME = os.environ.get("RELEASE_TIME") or "21:30"
DAYS_AHEAD = int(os.environ.get("DAYS_AHEAD") or "7")
TARGET_DATE = os.environ.get("TARGET_DATE") or ""
DRY_RUN = (os.environ.get("DRY_RUN") or "false").lower() == "true"
NO_WAIT = (os.environ.get("NO_WAIT") or "false").lower() == "true"
GIVE_UP_AFTER_MIN = int(os.environ.get("GIVE_UP_AFTER_MIN") or "15")

FIRST_NAME = os.environ.get("FIRST_NAME", "").strip()
LAST_NAME = os.environ.get("LAST_NAME", "").strip()
EMAIL = os.environ.get("EMAIL", "").strip()
PHONE = os.environ.get("PHONE", "").strip()

OUT = "out"
os.makedirs(OUT, exist_ok=True)


def log(msg):
    print(f"[{dt.datetime.now(TZ):%H:%M:%S}] {msg}", flush=True)


def shot(page, name):
    try:
        page.screenshot(path=f"{OUT}/{name}.png", full_page=True)
        with open(f"{OUT}/{name}.html", "w", encoding="utf-8") as f:
            f.write(page.content())
    except Exception as e:  # noqa: BLE001
        log(f"Screenshot fehlgeschlagen: {e}")


def calendar_url():
    return f"{BASE}/schedule/{OWNER}/appointment/{APPT_TYPE}/calendar/{CALENDAR}"


def find_slot(request, day: dt.date):
    """Gibt den Zeitstempel (z. B. 2026-11-09T21:30:00+0100) zurück, falls frei."""
    url = (f"{BASE}/api/scheduling/v1/availability/times?owner={OWNER}"
           f"&appointmentTypeId={APPT_TYPE}&calendarId={CALENDAR}"
           f"&startDate={day.isoformat()}&maxDays=1&timezone=Europe%2FZurich")
    r = request.get(url, timeout=15000)
    if not r.ok:
        raise RuntimeError(f"Verfügbarkeit: HTTP {r.status}")
    data = r.json() or {}
    for slot in data.get(day.isoformat(), []):
        t = slot.get("time", "")
        if t[11:16] == TARGET_TIME and slot.get("slotsAvailable", 1) > 0:
            return t
    return None


def book(page, slot_time: str, day: dt.date):
    page.goto(f"{calendar_url()}/datetime/{quote(slot_time, safe='')}", wait_until="domcontentloaded", timeout=30000)
    first = page.locator("[id='client.firstName']")
    first.wait_for(state="visible", timeout=20000)

    # Sicherheitscheck: zeigt das Formular den richtigen Termin?
    text = page.inner_text("body")
    if TARGET_TIME not in text or not re.search(rf"\b{day.day}\.\s*\w+|\w+\.?\s+{day.day}\b", text):
        shot(page, "falscher_termin")
        raise RuntimeError("Formular zeigt nicht den erwarteten Termin – Abbruch")

    first.fill(FIRST_NAME)
    page.locator("[id='client.lastName']").fill(LAST_NAME)
    tel = page.locator("[id='client.phone']")
    tel.click()
    tel.fill(PHONE)
    email = page.locator("[id='client.email']")
    email.click()
    email.fill(EMAIL)
    email.press("Tab")  # übernimmt die Adresse als "Chip"
    page.wait_for_timeout(400)
    shot(page, "formular_ausgefuellt")

    if DRY_RUN:
        log("TESTLAUF: alles ausgefüllt, NICHT bestätigt. Siehe Screenshot 'formular_ausgefuellt'.")
        return

    page.get_by_role("button", name=re.compile(r"termin bestätigen", re.I)).click()
    try:
        page.wait_for_function(
            "() => !location.href.includes('/datetime/') || /bestätigt|gebucht|vereinbart|danke/i.test(document.body.innerText)",
            timeout=30000,
        )
        page.wait_for_timeout(1500)
        shot(page, "bestaetigung")
        log(f"✅ Gebucht! Seite: {page.url}")
    except Exception:  # noqa: BLE001
        shot(page, "nach_bestaetigen")
        raise RuntimeError("Keine Bestätigung erkannt – bitte Screenshot 'nach_bestaetigen' prüfen "
                           "(evtl. Captcha oder Fehlermeldung)")


def main():
    missing = [n for n, v in [("FIRST_NAME", FIRST_NAME), ("LAST_NAME", LAST_NAME),
                              ("EMAIL", EMAIL), ("PHONE", PHONE)] if not v]
    if missing:
        log(f"Fehlende Secrets: {', '.join(missing)}")
        return 2

    now = dt.datetime.now(TZ)
    day = dt.date.fromisoformat(TARGET_DATE) if TARGET_DATE else now.date() + dt.timedelta(days=DAYS_AHEAD)

    if NO_WAIT:
        release = now
    else:
        rh, rm = map(int, RELEASE_TIME.split(":"))
        release = now.replace(hour=rh, minute=rm, second=0, microsecond=0)
        if now > release + dt.timedelta(minutes=GIVE_UP_AFTER_MIN):
            log("Zu spät gestartet – heute keine Buchung mehr.")
            return 1
    deadline = release + dt.timedelta(minutes=GIVE_UP_AFTER_MIN)
    log(f"Ziel: {day} um {TARGET_TIME} | Freischaltung {release:%H:%M} | Testlauf={DRY_RUN}")

    start = release - dt.timedelta(seconds=45)
    while dt.datetime.now(TZ) < start:
        time.sleep(min(30, max(0.5, (start - dt.datetime.now(TZ)).total_seconds())))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(locale="de-CH", timezone_id="Europe/Zurich",
                                  viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        page.goto(calendar_url(), wait_until="domcontentloaded", timeout=30000)  # Cookies/Session holen

        n = 0
        while True:
            n += 1
            try:
                slot = find_slot(ctx.request, day)
                if slot:
                    log(f"Slot frei: {slot} – buche …")
                    book(page, slot, day)
                    return 0
                if n % 10 == 1:
                    log(f"Abfrage {n}: {TARGET_TIME} am {day} noch nicht frei.")
            except Exception as e:  # noqa: BLE001
                log(f"Versuch {n} Fehler: {e}")
                shot(page, f"fehler_{n:03d}")
                if DRY_RUN:
                    return 1

            now = dt.datetime.now(TZ)
            if now > deadline:
                log("❌ Aufgegeben – Slot nicht bekommen.")
                return 1
            time.sleep(1.5 if now >= release - dt.timedelta(seconds=5) else 3)


if __name__ == "__main__":
    sys.exit(main())

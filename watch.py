"""
Sauna-Watcher: schaut, ob in den nächsten Tagen ein 21:30-Slot frei ist,
und meldet es via ntfy.sh (Push aufs Handy + Mail). Bereits gemeldete Slots stehen
in state.json (wird im Workflow per Cache zwischen Läufen behalten) -> keine Doppel-Meldungen.

Umgebungsvariablen:
  NTFY_TOPIC  -> geheimer Topic-Name, im ntfy-App abonnieren
  MAIL_TO     -> optional, Mail via ntfy (braucht NTFY_TOKEN eines ntfy.sh-Kontos)
  NTFY_TOKEN  -> optional, Access-Token für Mail-Versand
  TEST_MAIL=true -> nur Testmeldung senden
  TARGET_TIME (Standard 21:30), DAYS_AHEAD (Standard 7)
"""

import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Zurich")
URL = ("https://app.acuityscheduling.com/api/scheduling/v1/availability/times"
       "?owner=bfefdece&appointmentTypeId=18412631&calendarId=4681372"
       "&startDate={start}&maxDays={days}&timezone=Europe%2FZurich")
BOOK_URL = "https://app.acuityscheduling.com/schedule/bfefdece/appointment/18412631/calendar/4681372"
TARGET_TIME = os.environ.get("TARGET_TIME") or "21:30"
DAYS_AHEAD = int(os.environ.get("DAYS_AHEAD") or "7")
STATE = "state.json"


def free_slots():
    today = dt.datetime.now(TZ).date()
    url = URL.format(start=today.isoformat(), days=DAYS_AHEAD + 1)
    with urllib.request.urlopen(url, timeout=20) as r:
        data = json.load(r) or {}
    return sorted(s["time"] for day in data.values() for s in day
                  if s.get("time", "")[11:16] == TARGET_TIME and s.get("slotsAvailable", 1) > 0)


def send(slots):
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        raise SystemExit("Secret NTFY_TOPIC fehlt (Settings -> Secrets and variables -> Actions -> Secrets)")
    headers = {"Title": f"Sauna: {TARGET_TIME}-Slot frei", "Click": BOOK_URL, "Tags": "hotsprings"}
    body = ("Freie Slots:\n" + "\n".join(slots) + f"\n\nBuchen: {BOOK_URL}").encode()
    post = lambda t, h: urllib.request.urlopen(
        urllib.request.Request(f"https://ntfy.sh/{t}", data=body, headers=h), timeout=20).close()
    post(topic, headers)  # Push – muss klappen
    print("Push gesendet.")

    # Mail separat (eigenes Topic -> kein doppelter Push). ntfy.sh erlaubt Mail nur mit
    # Konto-Token (NTFY_TOKEN); ein Fehler hier blockiert den Push nicht.
    mail, token = os.environ.get("MAIL_TO", "").strip(), os.environ.get("NTFY_TOKEN", "").strip()
    if mail:
        h = {**headers, "Email": mail}
        if token:
            h["Authorization"] = f"Bearer {token}"
        try:
            post(f"{topic}-mail", h)
            print("Mail gesendet.")
        except urllib.error.HTTPError as e:
            print(f"WARNUNG: Mail nicht gesendet ({e.code}): {e.read().decode(errors='replace')}")


def main():
    if (os.environ.get("TEST_MAIL") or "").lower() == "true":
        send(["TEST – Benachrichtigung funktioniert"])
        print("Testmeldung gesendet.")
        return 0
    seen = set(json.load(open(STATE))) if os.path.exists(STATE) else set()
    slots = free_slots()
    new = [s for s in slots if s not in seen]
    print(f"Frei: {slots or '-'} | neu: {new or '-'}")
    if new:
        send(new)
        print("Meldung gesendet.")
    # Nur aktuell freie Slots merken: wird einer gebucht und später wieder frei, kommt erneut eine Mail.
    json.dump(slots, open(STATE, "w"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

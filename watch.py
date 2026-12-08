"""
Sauna-Watcher: schaut, ob in den nächsten Tagen ein 21:30-Slot frei ist,
und schickt dann eine Mail. Bereits gemeldete Slots stehen in state.json
(wird im Workflow per Cache zwischen Läufen behalten) -> keine Doppel-Mails.

Umgebungsvariablen:
  SMTP_HOST, SMTP_PORT (465 = SSL, sonst STARTTLS), SMTP_USER, SMTP_PASS, MAIL_TO
  TARGET_TIME (Standard 21:30), DAYS_AHEAD (Standard 7)
"""

import datetime as dt
import json
import os
import smtplib
import sys
import urllib.request
from email.message import EmailMessage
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
    msg = EmailMessage()
    msg["Subject"] = f"Sauna: {TARGET_TIME}-Slot frei ({', '.join(s[:10] for s in slots)})"
    msg["From"] = os.environ["SMTP_USER"]
    msg["To"] = os.environ["MAIL_TO"]
    msg.set_content("Freie Slots:\n" + "\n".join(slots) + f"\n\nBuchen: {BOOK_URL}\n")
    host, port = os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT") or "465")
    smtp = smtplib.SMTP_SSL(host, port) if port == 465 else smtplib.SMTP(host, port)
    with smtp:
        if port != 465:
            smtp.starttls()
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"])
        smtp.send_message(msg)


def main():
    if (os.environ.get("TEST_MAIL") or "").lower() == "true":
        send(["TEST – Mailversand funktioniert"])
        print("Test-Mail gesendet.")
        return 0
    seen = set(json.load(open(STATE))) if os.path.exists(STATE) else set()
    slots = free_slots()
    new = [s for s in slots if s not in seen]
    print(f"Frei: {slots or '-'} | neu: {new or '-'}")
    if new:
        send(new)
        print("Mail gesendet.")
    # Nur aktuell freie Slots merken: wird einer gebucht und später wieder frei, kommt erneut eine Mail.
    json.dump(slots, open(STATE, "w"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

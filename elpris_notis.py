#!/usr/bin/env python3
"""
Kollar elpriset för aktuell kvart och skickar en notis till Discord
via webhook om priset är under en gräns.

Miljövariabler:
    DISCORD_WEBHOOK_URL   (krävs)  webhook-URL från Discord
    MAX_ORE               (valfritt, default 150)  gräns i öre/kWh inkl. moms
    AREA                  (valfritt, default SE3)  elområde SE1-SE4
    VAT                   (valfritt, default 0.25) momssats
    DRY_RUN               (valfritt) sätt till 1 för att bara skriva ut

Avslutningskoder:
    0 = lyckat (oavsett om notis skickades)
    1 = fel vid hämtning eller skick
    2 = morgondagens/dagens priser inte publicerade än
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = "https://elprisetjustnu.se/api/v1/prices/{year}/{month:02d}-{day:02d}_{area}.json"


def env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        raise SystemExit(f"Miljövariabeln {name} måste vara ett tal, fick: {raw!r}")


def fetch(area: str, day: datetime, timeout: int = 20) -> list[dict]:
    url = API.format(year=day.year, month=day.month, day=day.day, area=area)
    req = urllib.request.Request(url, headers={"User-Agent": "elpris-notis/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    if not isinstance(data, list) or not data:
        raise ValueError("tomt svar från API:et")
    return data


def price_field(entry: dict) -> float:
    for key in ("SEK_per_kWh", "sek_per_kwh"):
        if key in entry:
            return float(entry[key])
    raise ValueError(f"hittar inget prisfält i posten: {entry}")


def current_quarter(entries: list[dict]) -> dict | None:
    """Returnerar posten vars tidsintervall innehåller nu."""
    now = datetime.now(timezone.utc)
    for e in entries:
        try:
            start = datetime.fromisoformat(e["time_start"])
            end = datetime.fromisoformat(e["time_end"])
        except (KeyError, ValueError):
            continue
        if start <= now < end:
            return e
    return None


def fmt_local(iso: str) -> str:
    dt = datetime.fromisoformat(iso)
    return dt.astimezone().strftime("%H:%M")


def send_discord(url: str, content: str) -> None:
    payload = json.dumps({"content": content}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "elpris-notis/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        if resp.status not in (200, 204):
            raise ValueError(f"Discord svarade HTTP {resp.status}")


def main() -> int:
    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook:
        print("FEL: DISCORD_WEBHOOK_URL är inte satt.", file=sys.stderr)
        return 1

    area = os.environ.get("AREA", "SE3").strip().upper()
    if area not in ("SE1", "SE2", "SE3", "SE4"):
        print(f"FEL: okänt elområde {area!r}. Använd SE1-SE4.", file=sys.stderr)
        return 1

    max_ore = env_float("MAX_ORE", 150.0)
    vat = env_float("VAT", 0.25)
    dry_run = os.environ.get("DRY_RUN", "").strip() == "1"

    # API:t adresseras med svensk kalenderdag; använd lokal tid.
    today = datetime.now(timezone.utc).astimezone()

    try:
        entries = fetch(area, today)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            print(
                f"Priserna för {today:%Y-%m-%d} i {area} finns inte än "
                "(morgondagens priser publiceras oftast runt kl. 13). "
                "Inget att göra, försöker igen nästa körning.",
                file=sys.stderr,
            )
            return 2
        print(f"FEL: HTTP {exc.code} vid hämtning.", file=sys.stderr)
        return 1
    except (urllib.error.URLError, ValueError, json.JSONDecodeError) as exc:
        print(f"FEL: kunde inte hämta eller tolka priserna: {exc}", file=sys.stderr)
        return 1

    entry = current_quarter(entries)
    if entry is None:
        print(
            "Hittar ingen kvart som täcker nuvarande tidpunkt. "
            "Dagens lista kan vara ofullständig ännu.",
            file=sys.stderr,
        )
        return 2

    ex_ore = price_field(entry) * 100
    inc_ore = ex_ore * (1 + vat)

    print(
        f"{area} {fmt_local(entry['time_start'])}-{fmt_local(entry['time_end'])}: "
        f"{inc_ore:.1f} öre/kWh inkl. {vat:.0%} moms (gräns {max_ore:.0f})"
    )

    if inc_ore >= max_ore:
        print("Över gränsen — ingen notis skickas.")
        return 0

    cheapest = min(entries, key=lambda e: price_field(e))
    cheapest_inc = price_field(cheapest) * (1 + vat) * 100
    message = (
        f"**Elpriset är nu {inc_ore:.1f} öre/kWh** inkl. moms "
        f"({area}, {fmt_local(entry['time_start'])}\u2013{fmt_local(entry['time_end'])})\n"
        f"Billigaste kvarten idag: {fmt_local(cheapest['time_start'])}"
        f"\u2013{fmt_local(cheapest['time_end'])} ({cheapest_inc:.1f} öre/kWh)"
    )

    if dry_run:
        print("DRY_RUN — skickar inte. Meddelandet hade varit:")
        print(message)
        return 0

    try:
        send_discord(webhook, message)
    except (urllib.error.URLError, ValueError) as exc:
        print(f"FEL: kunde inte skicka till Discord: {exc}", file=sys.stderr)
        return 1

    print("Notis skickad till Discord.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

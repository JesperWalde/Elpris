#!/usr/bin/env python3
"""
Kollar elpriset för aktuell kvart och skickar en notis till Discord när priset
ligger under en gräns. Fristående: inget tillstånd sparas mellan körningar.

Körs lämpligen en gång i timmen, så att meddelandet kommer ungefär en gång i
timmen medan priset är under gränsen.

Miljövariabler:
    DISCORD_WEBHOOK_URL   (krävs)  webhook-URL från Discord
    MAX_ORE               (valfritt, default 150)  gräns i öre/kWh inkl. moms
    AREA                  (valfritt, default SE3)  elområde SE1-SE4
    VAT                   (valfritt, default 0.25) momssats
    DRY_RUN               (valfritt) sätt till 1 för att bara skriva ut

Avslutningskoder:
    0 = lyckat (oavsett om notis skickades)
    1 = fel vid hämtning eller skick
    2 = priset för dagen är inte publicerat än (räknas INTE som fel i arbetsflödet)
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# OBS: filnamnet är MÅNAD-DAG med bindestreck, t.ex. 2026/12-23_SE3.json.
API = "https://elprisetjustnu.se/api/v1/prices/{year}/{month:02d}-{day:02d}_{area}.json"

# API:t adresseras med svensk kalenderdag, oavsett var skriptet körs.
# GitHub Actions kör i UTC, så vi måste räkna i svensk tid uttryckligen.
STOCKHOLM = ZoneInfo("Europe/Stockholm")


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
    req = urllib.request.Request(url, headers={"User-Agent": "elpris-notis/1.3"})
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
    """Returnerar posten vars tidsintervall innehåller nu (UTC-jämförelse)."""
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
    return dt.astimezone(STOCKHOLM).strftime("%H:%M")


def streak_below(entries: list[dict], vat: float, max_ore: float) -> tuple[dict, dict] | None:
    """
    Räknar antalet kvartar i följd, från nu och framåt, som ligger under gränsen.
    Returnerar (första kvarten i följden, sista kvarten i följden), eller None
    om den innevarande kvarten ligger över gränsen.
    """
    now = datetime.now(timezone.utc)

    def start_of(e: dict) -> datetime | None:
        try:
            return datetime.fromisoformat(e["time_start"])
        except (KeyError, ValueError):
            return None

    ordered = [e for e in sorted(entries, key=lambda e: start_of(e) or now) if start_of(e)]

    current_idx = None
    for i, e in enumerate(ordered):
        s = start_of(e)
        try:
            end = datetime.fromisoformat(e["time_end"])
        except (KeyError, ValueError):
            continue
        if s <= now < end:
            current_idx = i
            break

    if current_idx is None:
        return None

    try:
        if price_field(ordered[current_idx]) * (1 + vat) * 100 >= max_ore:
            return None
    except ValueError:
        return None

    last_idx = current_idx
    for j in range(current_idx + 1, len(ordered)):
        try:
            if price_field(ordered[j]) * (1 + vat) * 100 >= max_ore:
                break
        except ValueError:
            break
        last_idx = j

    return ordered[current_idx], ordered[last_idx]


def send_discord(url: str, content: str) -> None:
    payload = json.dumps({"content": content}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "elpris-notis/1.3",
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

    now_local = datetime.now(STOCKHOLM)
    today = now_local.date()

    # Vid midnatt kan dagens fil vara tom eller saknas medan den publiceras.
    # Prova dagens svenska datum, och fall tillbaka på gårdagen om ingen kvart matchar.
    candidates = [today, today - timedelta(days=1)]

    entries = None
    entry = None
    used_day = None

    for day in candidates:
        try:
            got = fetch(area, datetime(day.year, day.month, day.day))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            print(f"FEL: HTTP {exc.code} vid hämtning.", file=sys.stderr)
            return 1
        except (urllib.error.URLError, ValueError, json.JSONDecodeError) as exc:
            print(f"FEL: kunde inte hämta eller tolka priserna: {exc}", file=sys.stderr)
            return 1

        found = current_quarter(got)
        if found is not None:
            entries, entry, used_day = got, found, day
            break

    if entry is None:
        print(
            f"Hittar ingen kvart som täcker nu ({now_local:%Y-%m-%d %H:%M} svensk tid) "
            f"i {area}. Priserna för dagen är troligen inte publicerade än.",
            file=sys.stderr,
        )
        return 2

    inc_ore = price_field(entry) * (1 + vat) * 100

    print(
        f"{area} {used_day} {fmt_local(entry['time_start'])}-{fmt_local(entry['time_end'])}: "
        f"{inc_ore:.1f} öre/kWh inkl. {vat:.0%} moms (gräns {max_ore:.0f})"
    )

    if inc_ore >= max_ore:
        print("Priset är över gränsen — ingen notis.")
        return 0

    cheapest = min(entries, key=lambda e: price_field(e))
    cheapest_inc = price_field(cheapest) * (1 + vat) * 100

    # Rubrik: priset just nu och tidsfönstret.
    # Inleds med en avskiljare och en tom rad, så att meddelandet skiljer sig
    # från det föregående i kanalen.
    message = "\u2015" * 16 + "\n\n"
    message += f"**{inc_ore:.0f} öre/kWh** · {fmt_local(entry['time_start'])}\u2013{fmt_local(entry['time_end'])}"

    # Rad 2: hur länge det håller sig billigt.
    streak = streak_below(entries, vat, max_ore)
    if streak is not None:
        first, last = streak
        antal = int(
            (datetime.fromisoformat(last["time_end"])
             - datetime.fromisoformat(first["time_start"])).total_seconds() // 900
        )
        message += (
            f"\n**{antal * 15} min** under {max_ore:.0f} öre"
            f" (till {fmt_local(last['time_end'])})"
        )
    else:
        message += f"\nPriset är inte under {max_ore:.0f} öre just nu."

    # Rad 3: dagens billigaste kvart, som referens.
    message += (
        f"\nDagens lägsta: **{cheapest_inc:.0f} öre** "
        f"kl. {fmt_local(cheapest['time_start'])}"
    )

    # Avskiljare så att meddelandena skiljer sig åt i kanalen.
    # Ändra antalet tecken här om du vill ha en kortare eller längre linje.
    message += "\n" + ("\u2015" * 16)

    if dry_run:
        print("DRY_RUN — skickar inte. Meddelandet hade varit:")
        print(message)
        return 0

    try:
        send_discord(webhook, message)
    except urllib.error.HTTPError as exc:
        print(f"FEL: Discord svarade HTTP {exc.code}. Är webhook-URL:en fortfarande giltig?", file=sys.stderr)
        return 1
    except (urllib.error.URLError, ValueError) as exc:
        print(f"FEL: kunde inte skicka till Discord: {exc}", file=sys.stderr)
        return 1

    print("Notis skickad till Discord.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

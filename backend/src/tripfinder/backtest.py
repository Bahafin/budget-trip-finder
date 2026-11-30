"""Back-test of the fallbacks against the 50 hand-checked trips (docs/gate-a/sheet.csv).

Gate A compared our estimates with real prices on Google Flights and Booking.com. This asks the same question of
the two models that price places with no cached fares and no hotel research (fallback.py), without ever scoring a
trip with data from its own place: the flight model and the hotel model are refitted with that place left out.

Inputs are all in the repo: the Toronto snapshot (cached fares, distances, price levels), the check sheet and the
hotel research seed. The pass mark is Gate A's: a median whole-trip error of 20% or less.
"""

from __future__ import annotations

import csv
import json
import math
import statistics
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from .config import ROOT
from .engine import FLIGHT_LIFT, DestinationData, Fare
from .fallback import fit_flight_model, fit_hotel_model, route_points
from .money import Money

SNAPSHOT = ROOT / "site" / "data" / "toronto.json"
SHEET = ROOT / "docs" / "gate-a" / "sheet.csv"
RESEARCH = ROOT / "data" / "seed" / "hotel_research.csv"
PASS_MARK = 0.20  # median absolute whole-trip error (Gate A)
DAILY_RANGE = (0.75, 1.3)  # engine.daily_component


@dataclass
class Scenario:
    name: str
    errors: list[float]
    inside: int

    @property
    def n(self) -> int:
        return len(self.errors)

    @property
    def median_abs(self) -> float:
        return statistics.median(abs(e) for e in self.errors)

    @property
    def signed(self) -> float:
        return statistics.median(self.errors)

    @property
    def p90(self) -> float:
        return sorted(abs(e) for e in self.errors)[min(self.n - 1, int(0.9 * self.n))]


def _destinations(snap: dict) -> dict[str, DestinationData]:
    out = {}
    for d in snap["destinations"]:
        if d.get("found") or d.get("rough"):
            continue
        fares = [Fare(d["code"], date.fromisoformat(f["depart"]), date.fromisoformat(f["ret"]), Money.of(f["price"]),
                      date.fromisoformat(f["foundOn"])) for f in d["fares"]]
        out[d["code"]] = DestinationData(d["code"], d["name"], d["country"], fares, {},
                                         Decimal(str(d["priceLevel"])) if d.get("priceLevel") is not None else None, km=float(d.get("km") or 0))
    return out


def _research_points(path: Path, levels: dict[str, float]) -> list[tuple[str, str, float, float, float, float]]:
    """(place, tier, price level, low, typical, high) per researched place and tier."""
    return [(r["code"], r["tier"], levels[r["code"]], float(r["nightly_low"]), float(r["nightly_typical"]), float(r["nightly_high"]))
            for r in csv.DictReader(path.open(encoding="utf8")) if r["code"] in levels]


def _total(trip: tuple[int, int, int, float], flight: tuple[float, float, float], hotel: tuple[float, float, float]) -> tuple[float, float, float]:
    """Low, expected and high whole-trip price from per-person flights, per-night room prices and the daily estimate."""
    travellers, nights, rooms, daily = trip
    lo, ex, hi = (f * travellers + h * nights * rooms for f, h in zip(flight, hotel, strict=True))
    return lo + daily * DAILY_RANGE[0], ex + daily, hi + daily * DAILY_RANGE[1]


def run(snapshot: Path = SNAPSHOT, sheet: Path = SHEET, research: Path = RESEARCH) -> list[Scenario]:
    snap = json.loads(snapshot.read_text(encoding="utf8"))
    dests = _destinations(snap)
    months = {f.month for d in dests.values() for f in d.fares}
    levels = {c: float(d.price_level) for c, d in dests.items() if d.price_level}
    points = _research_points(research, levels)
    answers = {(p, t): (lo, ty, hi) for p, t, _, lo, ty, hi in points}
    lift = float(FLIGHT_LIFT[True][0])
    trips = [r for r in csv.DictReader(sheet.open(encoding="utf8")) if r["real_flight_pp"] and r["real_hotel_night"]]

    names = {
        "current": "As shipped before: hotel samples and cached flights",
        "research": "No hotel samples: research answer per place and tier (else the hotel model), cached flights",
        "model_hotel": "Hotel model only, cached flights",
        "rough": "Rough place: flight model and hotel model, nothing cached (international trips)",
        "rough_current": "  the same international trips under the system as shipped",
    }
    errs: dict[str, list[float]] = {k: [] for k in names}
    inside = dict.fromkeys(names, 0)

    for r in trips:
        code, tier = r["destination"], r["tier"]
        if code not in dests or code not in levels:
            continue
        travellers = int(r["adults"]) + int(r["children"])
        nights, rooms, daily = int(r["nights"]), int(r["rooms"]), float(r["daily_total"])
        real = float(r["real_flight_pp"]) * travellers + float(r["real_hotel_night"]) * nights * rooms + daily

        trip = (travellers, nights, rooms, daily)

        def score(key: str, t: tuple[float, float, float], real: float = real) -> None:
            errs[key].append(t[1] / real - 1)
            inside[key] += t[0] <= real <= t[2]

        cached = tuple(float(r[f"flight_pp_{k}"]) for k in ("low", "expected", "high"))
        hotel_model = fit_hotel_model((p, t, lv, ty) for p, t, lv, _, ty, _ in points if p != code)
        modelled = None
        if hotel_model and tier in hotel_model.alpha:
            price = math.exp(hotel_model.alpha[tier] + hotel_model.gamma * math.log(max(levels[code], 0.05)))
            modelled = (price * hotel_model.low, price, price * hotel_model.high)
        researched = answers.get((code, tier))

        score("current", (float(r["total_low"]), float(r["total_expected"]), float(r["total_high"])))
        if modelled:
            score("model_hotel", _total(trip, cached, modelled))
        if researched or modelled:
            score("research", _total(trip, cached, researched or modelled))
        if dests[code].country_code != "CA" and modelled:
            m = fit_flight_model(route_points([d for c, d in dests.items() if c != code], "CA"), months)
            if m:
                base = m.a * dests[code].km**m.b
                score("rough", _total(trip, (base * m.low, base * lift, base * m.high * lift), modelled))
                score("rough_current", (float(r["total_low"]), float(r["total_expected"]), float(r["total_high"])))
    return [Scenario(names[k], errs[k], inside[k]) for k in names if errs[k]]


def report(scenarios: list[Scenario]) -> str:
    lines = [
        "# Fallback back-test on the 50 hand-checked trips",
        "",
        ("Error is our expected whole-trip price minus the real price (Google Flights and Booking.com, checked 2026-11-26), "
         "as a share of the real price. Daily spending is our estimate on both sides. The flight and hotel models are refitted "
         "for each trip **with that trip's place left out**. Pass mark: a median absolute error of "
         f"{PASS_MARK:.0%} or less (Gate A)."),
        "",
        "| Scenario | Trips | Median size of error | Median signed | 9 in 10 within | Real total inside our range | Pass |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in scenarios:
        mark = "" if s.name.startswith("  ") else ("yes" if s.median_abs <= PASS_MARK else "no")
        lines.append(f"| {s.name.strip()} | {s.n} | {s.median_abs:.0%} | {s.signed:+.0%} | {s.p90:.0%} | {s.inside} of {s.n} | {mark} |")
    lines += [
        "",
        ("Caveats: 50 trips; the research answers came from a run that was tuned on these same trips, so the research row "
         "flatters it a little; the real prices are single first-page medians on one day. Rerun with "
         "`python -m tripfinder backtest` after any change to a model."),
    ]
    return "\n".join(lines) + "\n"

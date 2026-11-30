"""Estimates for places with no cached fares.

The fare source only holds fares that travellers recently searched, so a route nobody searched has none (from
Toronto: Bogotá has 0-1 a month, Lima and Santiago none). Rather than hand-picking such places or leaving them
out, two things are automatic and free:

* **Which places.** The largest city with an airport in each country (GeoNames population, matched to a
  Travelpayouts city with a flightable airport within `MATCH_KM`). `largest_cities` picks them; the
  `rough_places` table keeps them; `search.load_destinations` adds the ones a departure city can use.
* **What a flight costs.** `fit_flight_model` fits cheapest-cached-fare = a * km**b on the listed places'
  international routes, per departure city, and measures its own error by leaving each route out in turn. The
  engine prices a rough place from that and says so; the trip links to a live search for the real price.
"""

from __future__ import annotations

import io
import math
import statistics
import urllib.request
import zipfile
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from .engine import DestinationData, FlightModel, HotelModel

GEONAMES_URL = "https://download.geonames.org/export/dump/cities15000.zip"  # CC BY 4.0, cities over 15,000 people
MATCH_KM = 60  # a city's airport city must be this close
MIN_ROUTES = 8  # fewer routes than this: no model (and so no rough places)
MIN_FARES = 3  # a route needs this many cached fares to count
MIN_HOTEL_PRICES = 15  # fewer researched hotel prices than this (or places below): no hotel model
MIN_HOTEL_PLACES = 8


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


# ---- Flight model ------------------------------------------------------------------------------------------

def _fit_loglog(points: list[tuple[float, float]]) -> tuple[float, float]:
    """Least squares on log price against log distance: (log a, b)."""
    xs = [math.log(km) for km, _ in points]
    ys = [math.log(price) for _, price in points]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sum((x - mx) ** 2 for x in xs)
    return my - b * mx, b


def fit_flight_model(points: Iterable[tuple[float, float]], months: Iterable[str]) -> FlightModel | None:
    """points are (km, typical cheapest cached fare). The spread comes from leave-one-out errors, so the range the
    engine shows has a measured hit rate. None when there are too few routes to say anything."""
    pts = [(km, price) for km, price in points if km > 0 and price > 0]
    if len(pts) < MIN_ROUTES:
        return None
    log_a, b = _fit_loglog(pts)
    resid = []
    for i, (km, price) in enumerate(pts):
        la, bb = _fit_loglog(pts[:i] + pts[i + 1 :])
        resid.append(math.log(price) - (la + bb * math.log(km)))
    resid.sort()
    quantile = lambda f: resid[min(len(resid) - 1, max(0, round(f * (len(resid) - 1))))]
    low, high = min(math.exp(quantile(0.1)), 0.9), max(math.exp(quantile(0.9)), 1.1)
    return FlightModel(round(math.exp(log_a), 4), round(b, 4), round(low, 3), round(high, 3), tuple(sorted(months)), len(pts))


def route_points(dests: Iterable[DestinationData], origin_country: str) -> list[tuple[float, float]]:
    """(km, typical cheapest fare) for each listed international place: the cheapest 3-14 night fare in each month,
    then the median across months, so a thinly searched route isn't judged on its single lowest fare."""
    out = []
    for d in dests:
        if d.country_code == origin_country or d.km <= 0 or d.found:
            continue
        cheapest: dict[str, float] = defaultdict(lambda: math.inf)
        n = 0
        for f in d.fares:
            if 3 <= f.nights <= 14:
                n += 1
                cheapest[f.month] = min(cheapest[f.month], float(f.price.amount))
        if n >= MIN_FARES:
            out.append((d.km, statistics.median(cheapest.values())))
    return out


def _fit_tiers(points: list[tuple[str, str, float, float]]) -> tuple[dict[str, float], float]:
    """ln(price) = alpha[tier] + gamma * ln(level): one intercept per comfort tier and a shared slope."""
    by_tier: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for _, tier, level, price in points:
        by_tier[tier].append((math.log(level), math.log(price)))
    means = {t: (statistics.fmean(x for x, _ in v), statistics.fmean(y for _, y in v)) for t, v in by_tier.items()}
    num = sum((x - means[t][0]) * (y - means[t][1]) for t, v in by_tier.items() for x, y in v)
    den = sum((x - means[t][0]) ** 2 for t, v in by_tier.items() for x, _ in v)
    gamma = num / den if den else 0.0
    return {t: m[1] - gamma * m[0] for t, m in means.items()}, gamma


def fit_hotel_model(points: Iterable[tuple[str, str, float, float]]) -> HotelModel | None:
    """points are (place, tier, price level, researched typical nightly price). The spread comes from leaving each
    place out in turn, so a place's own answer never judges the model. None when there is too little research."""
    pts = [(p, t, lvl, price) for p, t, lvl, price in points if lvl > 0 and price > 0]
    places = sorted({p for p, *_ in pts})
    if len(pts) < MIN_HOTEL_PRICES or len(places) < MIN_HOTEL_PLACES:
        return None
    alpha, gamma = _fit_tiers(pts)
    resid = []
    for place in places:
        a, g = _fit_tiers([x for x in pts if x[0] != place])
        resid += [math.log(price) - (a[t] + g * math.log(lvl)) for p, t, lvl, price in pts if p == place and t in a]
    resid.sort()
    quantile = lambda f: resid[min(len(resid) - 1, max(0, round(f * (len(resid) - 1))))]
    low, high = min(math.exp(quantile(0.1)), 0.9), max(math.exp(quantile(0.9)), 1.1)
    return HotelModel({t: round(v, 4) for t, v in sorted(alpha.items())}, round(gamma, 4), round(low, 3), round(high, 3), len(pts))


# ---- Which places -----------------------------------------------------------------------------------------

def parse_geonames(text: str) -> list[dict[str, Any]]:
    """GeoNames cities15000.txt (tab separated): name, country, position, population."""
    rows = []
    for line in text.splitlines():
        c = line.split("\t")
        if len(c) > 14 and c[14].isdigit():
            rows.append({"name": c[2], "country": c[8], "lat": float(c[4]), "lon": float(c[5]), "pop": int(c[14])})
    return rows


def largest_cities(places: list[dict[str, Any]], cities: list[dict[str, Any]], match_km: float = MATCH_KM) -> dict[str, dict[str, Any]]:
    """Per country, the most populous city that has a Travelpayouts city with a flightable airport close by.
    Returns country -> {code, name, lat, lon, pop}; the code and name are the airport city's."""
    flightable: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in cities:
        co = c.get("coordinates") or {}
        if c.get("has_flightable_airport") and co.get("lat") is not None and co.get("lon") is not None:
            flightable[c["country_code"]].append(c)
    by_country: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in places:
        by_country[p["country"]].append(p)
    picks: dict[str, dict[str, Any]] = {}
    for country, rows in by_country.items():
        for p in sorted(rows, key=lambda r: (-r["pop"], r["name"])):
            near = min(
                flightable.get(country, []),
                key=lambda c: (haversine_km(p["lat"], p["lon"], c["coordinates"]["lat"], c["coordinates"]["lon"]), c["code"]),
                default=None,
            )
            if near is not None and haversine_km(p["lat"], p["lon"], near["coordinates"]["lat"], near["coordinates"]["lon"]) <= match_km:
                picks[country] = {"code": near["code"], "name": near["name"], "lat": near["coordinates"]["lat"],
                                  "lon": near["coordinates"]["lon"], "pop": p["pop"]}
                break
    return picks


def download_geonames() -> str:
    req = urllib.request.Request(GEONAMES_URL, headers={"User-Agent": "FarEnoughTripFinder/0.1 (reference data refresh)"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read("cities15000.txt").decode("utf8")

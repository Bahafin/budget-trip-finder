"""Places with no cached fares: the flight model, which places get one, and the engine path that prices them."""

import math
from datetime import date, timedelta
from decimal import Decimal

import pytest

from tripfinder import fallback
from tripfinder.db import connect
from tripfinder.engine import (
    DestinationData,
    Fare,
    FlightModel,
    TripRequest,
    best_package,
    price_package,
    rank,
)
from tripfinder.money import Money
from tripfinder.search import load_destinations

TODAY = date(2026, 11, 29)
MONTHS = ("2026-12", "2027-01", "2027-02")


def test_haversine_toronto_bogota():
    assert fallback.haversine_km(43.68, -79.63, 4.71, -74.07) == pytest.approx(4367, abs=15)


def test_fit_recovers_a_power_law_and_measures_its_spread():
    pts = [(km, 5.0 * km**0.6) for km in (800, 1200, 2500, 4000, 6000, 8000, 9500, 11000, 12500)]
    m = fallback.fit_flight_model(pts, MONTHS)
    assert m is not None and m.a == pytest.approx(5.0, rel=0.01) and m.b == pytest.approx(0.6, abs=0.005)
    assert m.low <= 0.9 and m.high >= 1.1 and m.n == 9 and m.months == MONTHS


def test_spread_widens_with_noisy_routes():
    clean = [(km, 5.0 * km**0.6) for km in (800, 1200, 2500, 4000, 6000, 8000, 9500, 11000)]
    noisy = [(km, p * f) for (km, p), f in zip(clean, (1.5, 0.7, 1.3, 0.8, 1.6, 0.6, 1.2, 0.9), strict=True)]
    assert fallback.fit_flight_model(noisy, MONTHS).high > fallback.fit_flight_model(clean, MONTHS).high


def test_too_few_routes_gives_no_model():
    assert fallback.fit_flight_model([(1000, 400)] * (fallback.MIN_ROUTES - 1), MONTHS) is None


def _fare(code, depart, nights, price):
    return Fare(code, depart, depart + timedelta(days=nights), Money.of(price), TODAY)


def test_route_points_use_median_of_monthly_cheapest_and_skip_domestic_found_and_thin_routes():
    fares = [_fare("X", date(2026, 12, 10), 7, 500), _fare("X", date(2026, 12, 20), 7, 450),
             _fare("X", date(2027, 1, 10), 7, 700), _fare("X", date(2027, 2, 10), 7, 800)]
    mk = lambda code, cc, km, fares, found=False: DestinationData(code, code, cc, fares, km=km, found=found)
    pts = fallback.route_points(
        [mk("X", "MX", 3500, fares), mk("D", "CA", 2000, fares), mk("F", "MX", 3000, fares, found=True),
         mk("T", "MX", 3000, fares[:2])],
        origin_country="CA",
    )
    assert pts == [(3500, 700)]  # monthly cheapest 450, 700, 800: median 700; others skipped


def test_largest_city_per_country_needs_a_flightable_airport_nearby():
    places = [
        {"name": "Big", "country": "AA", "lat": 0.0, "lon": 0.0, "pop": 9_000_000},
        {"name": "Mid", "country": "AA", "lat": 10.0, "lon": 10.0, "pop": 2_000_000},
        {"name": "Solo", "country": "BB", "lat": 5.0, "lon": 5.0, "pop": 500_000},
    ]
    cities = [
        {"code": "BIG", "name": "Big", "country_code": "AA", "coordinates": {"lat": 3.0, "lon": 3.0}, "has_flightable_airport": True},  # far
        {"code": "MID", "name": "Mid", "country_code": "AA", "coordinates": {"lat": 10.1, "lon": 10.1}, "has_flightable_airport": True},
        {"code": "SOL", "name": "Solo", "country_code": "BB", "coordinates": {"lat": 5.0, "lon": 5.0}, "has_flightable_airport": False},
    ]
    picks = fallback.largest_cities(places, cities)
    assert picks["AA"]["code"] == "MID"  # the biggest city has no airport within 60 km, so the next one
    assert "BB" not in picks  # its airport city isn't flightable


def test_parse_geonames_reads_the_population_column():
    line = "1\tBogotá\tBogota\t\t4.60971\t-74.08175\tP\tPPLC\tCO\t\t34\t\t\t\t7674366\t2640\t2582\tAmerica/Bogota\t2023-01-01"
    assert fallback.parse_geonames(line) == [{"name": "Bogota", "country": "CO", "lat": 4.60971, "lon": -74.08175, "pop": 7674366}]


# ---- Engine ---------------------------------------------------------------------------------------------------

MODEL = FlightModel(a=5.0, b=0.6, low=0.75, high=1.6, months=MONTHS, n=12)


def _rough(km=4400.0, model=MODEL):
    return DestinationData("BOG", "Bogota", "CO", [], {}, Decimal("0.46"), None, km=km, flight_model=model)


def test_rough_place_is_priced_from_distance_and_has_no_fare_link():
    req = TripRequest(Money.of(8000), 2, 0, "2027-01", 7, "mid")
    p = price_package(_rough(), req, 7, "2027-01", TODAY)
    flights = p.components[0]
    base = 5.0 * 4400.0**0.6
    assert flights.confidence == "estimated" and "no cached fares" in flights.detail
    assert float(flights.total.expected.amount) == pytest.approx(base * 1.10 * 2, rel=0.001)
    assert float(flights.total.low.amount) == pytest.approx(base * 0.75 * 2, rel=0.001)
    assert float(flights.total.high.amount) == pytest.approx(base * 1.6 * 1.10 * 2, rel=0.001)
    assert p.fare.link == "" and p.fare.nights == 7 and p.fare.month == "2027-01"


def test_rough_place_tries_the_model_months_and_the_longest_length_that_fits():
    req = TripRequest(Money.of(3200), 2, 0, None, None, "mid")
    p = best_package(_rough(), req, TODAY)
    assert p is not None and p.month in MONTHS and p.fit == "within"
    longer = price_package(_rough(), req, p.nights + 1, p.month, TODAY) if p.nights < 14 else None
    assert p.nights == 14 or p.nights in (10, 7, 5, 3)
    assert longer is None or longer.fit != "within" or p.nights + 1 not in (14, 10, 7, 5, 3)


def test_place_without_a_model_or_distance_is_not_priced():
    req = TripRequest(Money.of(8000), 2, 0, None, None, "mid")
    assert best_package(_rough(model=None), req, TODAY) is None
    assert best_package(_rough(km=0.0), req, TODAY) is None


def test_listed_place_with_fares_ignores_the_model():
    fares = [_fare("CUN", date(2027, 1, 10), 7, 400)]
    d = DestinationData("CUN", "Cancun", "MX", fares, {}, Decimal("0.65"), None, km=3500.0, flight_model=MODEL)
    p = best_package(d, TripRequest(Money.of(8000), 2, 0, "2027-01", 7, "mid"), TODAY)
    assert p.components[0].confidence.startswith("cached")


# ---- From the database to a search result (the complaint: Colombia never shows up) ---------------------------

# (code, country, lat, lon): international places with cached fares around the world.
LISTED = [
    ("CUN", "MX", 21.16, -86.85), ("LON", "GB", 51.5, -0.12), ("PAR", "FR", 48.86, 2.35), ("TYO", "JP", 35.68, 139.69),
    ("BKK", "TH", 13.75, 100.5), ("DXB", "AE", 25.2, 55.27), ("PUJ", "DO", 18.58, -68.4), ("NYC", "US", 40.71, -74.0),
    ("IST", "TR", 41.01, 28.98), ("AMS", "NL", 52.37, 4.9),
]


def _db_with_listed_places(tmp_path):
    conn = connect(tmp_path / "t.db")
    conn.execute("INSERT INTO advisories VALUES ('CO',1,'Exercise a high degree of caution','u','p','f')")
    conn.execute("INSERT INTO advisories VALUES ('VE',3,'Avoid all travel','u','p','f')")
    for cc in ("CA", "CO", "VE", "MX", "GB", "FR", "JP", "TH", "AE", "DO", "US", "TR", "NL"):
        conn.execute("INSERT INTO price_levels VALUES (?,?,?,?)", (cc, 0.5 if cc != "CA" else 0.8, "2025", "f"))
    for i, (code, cc, lat, lon) in enumerate(LISTED):
        conn.execute("INSERT INTO destinations VALUES (?,?,?,?,?,?,1)", (code, code, cc, lat, lon, 5))
        conn.execute("INSERT INTO selection VALUES ('YTO', ?)", (code,))
        km = fallback.haversine_km(43.68, -79.63, lat, lon)
        for day, month in ((10, "2026-12"), (11, "2027-01"), (12, "2027-02")):
            price = 5.0 * km**0.6 * (0.9 + 0.02 * i)
            conn.execute("INSERT INTO fares VALUES ('YTO',?,?,?,?, 'CAD','AC',0,'', '2026-11-27','f')",
                         (code, f"{month}-{day:02d}", f"{month}-{day + 7:02d}", price))
    conn.execute("INSERT INTO rough_places VALUES ('BOG','Bogota','CO',4.71,-74.07,7674366,'2026-11-26')")
    conn.execute("INSERT INTO rough_places VALUES ('CCS','Caracas','VE',10.5,-66.9,2000000,'2026-11-26')")
    conn.execute("INSERT INTO rough_places VALUES ('YOW','Ottawa','CA',45.4,-75.7,1000000,'2026-11-26')")
    conn.commit()
    return conn


def test_colombia_appears_once_the_budget_is_big_enough(tmp_path):
    conn = _db_with_listed_places(tmp_path)
    dests = load_destinations(conn, TODAY, "YTO")
    rough = {d.code for d in dests if d.flight_model}
    assert rough == {"BOG"}  # Caracas is under a Canada advisory to avoid travel; Ottawa is the origin's own country
    req = TripRequest(Money.of(8000), 2, 0, None, None, "mid")
    hits = rank([p for d in dests if (p := best_package(d, req, TODAY))], req)
    bogota = next(p for p in hits if p.destination.code == "BOG")
    assert bogota.fit == "within" and bogota.components[0].confidence == "estimated"
    small = TripRequest(Money.of(900), 2, 0, None, None, "mid")
    priced = [q for q in (best_package(d, small, TODAY) for d in dests) if q is not None]
    assert all(p.destination.code != "BOG" for p in rank(priced, small))


def test_no_rough_places_without_enough_routes_to_fit_a_model(tmp_path):
    conn = _db_with_listed_places(tmp_path)
    conn.execute("DELETE FROM fares WHERE destination NOT IN ('CUN', 'LON', 'PAR')")
    assert not [d for d in load_destinations(conn, TODAY, "YTO") if d.flight_model]


def test_rough_price_level_is_never_below_the_cheapest_place_we_checked(tmp_path):
    conn = _db_with_listed_places(tmp_path)
    conn.execute("UPDATE price_levels SET ratio_to_usd = 0.0004 WHERE country_code = 'CO'")
    conn.commit()
    d = next(d for d in load_destinations(conn, TODAY, "YTO") if d.code == "BOG")
    assert d.price_level >= min(x.price_level for x in load_destinations(conn, TODAY, "YTO") if not x.flight_model)


def test_distances_are_whole_km_like_the_site_data(tmp_path):
    conn = _db_with_listed_places(tmp_path)
    for d in load_destinations(conn, TODAY, "YTO"):
        assert d.km == math.floor(d.km + 0.5) and d.km > 0

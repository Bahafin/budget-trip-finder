"""Pure pricing engine: package = flights + lodging + daily spend, each as a low/expected/high range.

Nothing here does I/O. Inputs are plain dataclasses that the data layer fills from the database.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal

from .money import Money, PriceRange

TIERS = ("budget", "mid", "upscale")

# Per-person daily spend in Canada (food, local transport, incidentals), CAD.
# Assumption for the POC, scaled abroad by the World Bank price level. Label: estimated.
DAILY_BASE_CAD = {"budget": 80, "mid": 140, "upscale": 240}
CHILD_DAILY_SHARE = Decimal("0.7")

# Fallback nightly room rate in Canada when no hotel sample exists, scaled the same way. Label: estimated.
NIGHTLY_BASE_CAD = {"budget": 130, "mid": 210, "upscale": 380}

MIN_NIGHTS = 3  # without a requested length, shorter fares are ignored: results should look like holidays
NIGHTS_SEARCH = range(14, MIN_NIGHTS - 1, -1)  # when the user gives no length: try 14 nights down to 3
NIGHTS_TOLERANCE = 2  # a cached fare counts as "this length" if within +/- 2 nights

# Flight range around the cheapest cached fare for the trip's dates: low, and (expected, high) lifts.
# Second key is False when no fare is near the requested length and nearby dates stand in.
FLIGHT_LOW_FACTOR = Decimal("0.95")
FLIGHT_LIFT = {True: (Decimal("1.10"), Decimal("1.35")), False: (Decimal("1.20"), Decimal("1.60"))}

# Trips without a flight (train, bus or car to nearby places; research #7). Rough, hand-entered inputs from
# data/seed/ground.csv, so the transport line is always labelled "estimated" until there is a fare feed.
GROUND_NIGHTS = range(7, 1, -1)  # without a requested length: a week down to a weekend (2 nights)
GROUND_LEAD_DAYS = 7  # earliest departure: a week from today, on a Friday
CAR_COST_PER_KM = Decimal("0.14")  # fuel only: about 8.5 L/100 km at about $1.60/L
CAR_SEATS = 5
CHILD_FARE_SHARE = Decimal("0.5")  # rail and bus child fares are roughly half
PUBLIC_RANGE = (Decimal("0.8"), Decimal("1.2"), Decimal("1.8"))  # around a typical advance one-way fare
CAR_RANGE = (Decimal("0.85"), Decimal(1), Decimal("1.3"))

# Rough places: a city with no cached fares at all, priced from a distance model fitted on the cached fares of the
# listed places (fallback.py). Without a fixed length the longest of these that fits is used.
MODEL_NIGHTS = (14, 10, 7, 5, 3)


@dataclass(frozen=True)
class TripRequest:
    budget: Money
    adults: int
    children: int = 0
    month: str | None = None  # "YYYY-MM"; None = any month with data
    nights: int | None = None  # None = longest trip that fits the budget
    tier: str = "mid"
    sort: str = "cheapest"  # cheapest | most_nights

    def __post_init__(self) -> None:
        if self.adults < 1:
            raise ValueError("at least one adult")
        if self.children < 0:
            raise ValueError("children cannot be negative")
        if self.tier not in TIERS:
            raise ValueError(f"tier must be one of {TIERS}")
        if self.nights is not None and not 1 <= self.nights <= 30:
            raise ValueError("nights must be 1-30")

    @property
    def travellers(self) -> int:
        return self.adults + self.children


@dataclass(frozen=True)
class Fare:
    """One cached round-trip fare, per person."""

    destination: str
    depart: date
    ret: date
    price: Money
    found_on: date  # when a user search last saw this price
    airline: str = ""
    transfers: int = 0
    link: str = ""
    # Hotel price for these dates relative to the dates our hotel sample used (city price index); 1 = no data.
    season: Decimal = Decimal(1)
    mode: str = "flight"  # flight | train | bus | ferry | car (ground trips carry no fare price)

    @property
    def nights(self) -> int:
        return (self.ret - self.depart).days

    @property
    def month(self) -> str:
        return self.depart.strftime("%Y-%m")


@dataclass(frozen=True)
class LodgingBand:
    """Nightly price per room for one destination, month and tier."""

    nightly: PriceRange
    sample_size: int
    as_of: date
    source: str = "liteapi"


@dataclass(frozen=True)
class FlightModel:
    """Cheapest cached fare for a trip, per person, as a * km**b, fitted per departure city. `low` and `high` are the
    measured spread of the error (10th and 90th percentile of leave-one-out residuals) as multipliers on that price."""

    a: float
    b: float
    low: float
    high: float
    months: tuple[str, ...]  # the months fares are cached for; a rough place is priced in these
    n: int  # routes the fit used


@dataclass(frozen=True)
class HotelModel:
    """Nightly room price for a place with no hotel research: exp(alpha[tier] + gamma * ln(price level)), fitted on the
    researched places (fallback.fit_hotel_model). `low` and `high` are the measured spread of the error (10th and 90th
    percentile of leave-one-place-out residuals) as multipliers on that price."""

    alpha: dict[str, float]
    gamma: float
    low: float
    high: float
    n: int  # researched prices the fit used


HOTEL_LEVEL_FLOOR = Decimal("0.05")  # a price level of 0 must not reach the logarithm


@dataclass(frozen=True)
class Ground:
    """Getting there without flying, one way: a public option (mode + fare per adult), a car option (km > 0), or both."""

    mode: str = ""  # train | bus | ferry; "" = no public option
    fare: Money | None = None  # typical advance one-way fare per adult
    hours: float = 0
    km: int = 0  # driving distance one way; 0 = no car option
    drive_hours: float = 0
    car_extra: Money | None = None  # per car, one way: ferry vehicle fare, tolls
    car_per_person: Money | None = None  # per person, one way, when driving: ferry passenger fare
    parking: Money | None = None  # per car per night
    link: str = ""  # where to check the public option (not an affiliate link)
    partner: str = ""


@dataclass
class DestinationData:
    code: str
    name: str
    country_code: str
    fares: list[Fare]
    bands: dict[tuple[str, str], LodgingBand] = field(default_factory=dict)  # (month, tier) -> band
    price_level: Decimal | None = None  # destination price level / Canada price level
    ground: Ground | None = None  # set when the place can be reached without flying
    found: bool = False  # a "new find" from the anywhere sweep: not on the list, hotel and daily costs are rough
    km: float = 0.0  # great-circle distance from the departure city
    flight_model: FlightModel | None = None  # set for a rough place: no cached fares, flights priced from distance
    hotel_model: HotelModel | None = None  # prices the room where there is no hotel research for the place and tier


@dataclass(frozen=True)
class Component:
    name: str
    total: PriceRange
    confidence: str
    detail: str


@dataclass
class Package:
    destination: DestinationData
    nights: int
    month: str
    fare: Fare | None
    components: list[Component]
    total: PriceRange
    fit: str  # within | stretch | over

    def per_person(self, travellers: int) -> PriceRange:
        return self.total * (Decimal(1) / Decimal(travellers))


SEASON_MIN, SEASON_MAX = Decimal("0.6"), Decimal("2.0")
# Share of the city index's swing applied to our tier bands. The index averages all hotels, including
# luxury ones that swing harder. Calibrated 2026-11-26 on two Booking.com checks (Cancun New Year,
# Edmonton Christmas): 0.5 gave -5% / +12% against -34% / -2% with none and +24% / +27% with all of it.
# Recheck in Gate A.
SEASON_WEIGHT = 0.5


def season_factor(index: dict[date, float], sample_start: date, sample_nights: int, start: date, nights: int) -> Decimal:
    """How much pricier (or cheaper) hotels are on the trip's nights than on the nights our hotel sample used,
    from a city's daily price index. 1 when either window has less than half its days covered."""
    trip = [index[d] for d in (start + timedelta(days=i) for i in range(nights)) if d in index]
    base = [index[d] for d in (sample_start + timedelta(days=i) for i in range(sample_nights)) if d in index]
    if len(trip) * 2 < nights or len(base) * 2 < sample_nights or not trip or not base:
        return Decimal(1)
    raw = (sum(trip) / len(trip)) / (sum(base) / len(base))
    ratio = Decimal(str(round(1 + (raw - 1) * SEASON_WEIGHT, 2)))
    return min(max(ratio, SEASON_MIN), SEASON_MAX)


def rooms_needed(adults: int, children: int) -> int:
    """Two adults per room, rounded up; a room takes at most four people including children."""
    return max(math.ceil(adults / 2), math.ceil((adults + children) / 4), 1)


def _ordered(low: Money, expected: Money, high: Money) -> PriceRange:
    lo, ex, hi = sorted([low, expected, high], key=lambda m: m.amount)
    return PriceRange(lo, ex, hi)


def flight_component(fares: list[Fare], req: TripRequest, nights: int, month: str, today: date) -> tuple[Component, Fare] | None:
    in_month = [f for f in fares if f.month == month]
    if not in_month:
        return None
    shortest = 1 if req.nights is not None else MIN_NIGHTS
    matching = [f for f in in_month if abs(f.nights - nights) <= NIGHTS_TOLERANCE and f.nights >= shortest]
    exact = bool(matching)
    pool = sorted(matching or in_month, key=lambda f: (f.price.amount, f.depart, f.ret))  # deterministic ties
    prices = [f.price for f in pool]
    best = pool[0]
    # The estimate is anchored on the fare for the trip's own dates (validation 2026-11-24: a median across
    # other dates overshot by up to 38%). Cached fares are the cheapest seen and up to a week old, so the
    # expected price sits a little above them; other dates in the month only widen the top of the range.
    lift_expected, lift_high = FLIGHT_LIFT[exact]
    expected = best.price * lift_expected
    high = max([best.price * lift_high, *prices[:5]], key=lambda m: m.amount)
    per_person = _ordered(best.price * FLIGHT_LOW_FACTOR, expected, high)
    age = max(0, (today - best.found_on).days)  # data stamped in UTC can be "tomorrow" locally
    confidence = f"cached ({age}d)" if exact else "estimated"
    detail = (
        f"{len(pool)} cached fares, cheapest {best.price} pp on {best.depart:%b %d}, {best.nights} nights"
        + ("" if exact else f" (no fare near {nights} nights; used nearest dates)")
    )
    if not exact:
        # No fare of this length: the price is an estimate from other dates, so the trip keeps the requested
        # length (return = depart + nights) and drops the cached link, which would open different dates.
        best = replace(best, ret=best.depart + timedelta(days=nights), link="")
    return Component("flights", per_person * req.travellers, confidence, detail), best


def modeled_flight(dest: DestinationData, req: TripRequest, nights: int, month: str, today: date) -> tuple[Component, Fare] | None:
    """Flights for a place with no cached fares: the model's price for its distance, with the error range measured
    when the model was fitted. The fare carries no link, so the finder offers a live search for the trip's dates."""
    m = dest.flight_model
    if m is None or dest.km <= 0 or (depart := ground_depart(month, today)) is None:
        return None
    base = Money.of(Decimal(repr(m.a * dest.km**m.b)))
    lift = FLIGHT_LIFT[True][0]
    per_person = _ordered(base * Decimal(repr(m.low)), base * lift, base * Decimal(repr(m.high)) * lift)
    fare = Fare(dest.code, depart, depart + timedelta(days=nights), base, today)
    detail = f"no cached fares: estimated from the distance ({round(dest.km):,} km), about {base * lift} per person; check the live price"
    return Component("flights", per_person * req.travellers, "estimated", detail), fare


def _band_label(band: LodgingBand, age: int) -> tuple[str, str]:
    """Confidence label and source line for a hotel band (site/engine.js bandLabel must match)."""
    if band.source == "liteapi":
        return f"sampled ({age}d)", f"from {band.sample_size} hotel prices"
    if band.source == "blend":
        return f"sampled+researched ({age}d)", f"average of {band.sample_size} hotel prices and public price research"
    if band.source == "research":
        return f"researched ({age}d)", "from public price research"
    return "estimated", f"from {band.sample_size} hotel prices"


def lodging_component(
    dest: DestinationData, req: TripRequest, nights: int, month: str, today: date, season: Decimal = Decimal(1)
) -> Component:
    rooms = rooms_needed(req.adults, req.children)
    band = dest.bands.get((month, req.tier)) or _nearest_band(dest, month, req.tier)
    if band is not None:
        age = max(0, (today - band.as_of).days)
        label, detail = _band_label(band, age)
        detail = f"{rooms} room(s) x {nights} nights, {req.tier} tier, {detail}"
        if season != 1:
            detail += f", dates priced x{season:.2f} vs sample dates"
        return Component("lodging", band.nightly * (rooms * nights) * season, label, detail)
    level = dest.price_level if dest.price_level is not None else Decimal(1)
    m = dest.hotel_model
    if m is not None and req.tier in m.alpha:
        price = math.exp(m.alpha[req.tier] + m.gamma * math.log(float(max(level, HOTEL_LEVEL_FLOOR))))
        base = Money.of(Decimal(repr(price)))
        nightly = PriceRange(base * Decimal(repr(m.low)), base, base * Decimal(repr(m.high)))
        return Component("lodging", nightly * (rooms * nights), "estimated",
                         f"{rooms} room(s), no hotel research for this place; estimated from the country's price level and {m.n} researched prices")
    base = Money.of(NIGHTLY_BASE_CAD[req.tier]) * level
    nightly = PriceRange(base * Decimal("0.7"), base, base * Decimal("1.5"))
    return Component("lodging", nightly * (rooms * nights), "estimated", f"{rooms} room(s), no hotel sample; scaled Canadian average")


def _nearest_band(dest: DestinationData, month: str, tier: str) -> LodgingBand | None:
    same_tier = sorted(m for (m, t) in dest.bands if t == tier)
    if not same_tier:
        return None
    nearest = min(same_tier, key=lambda m: abs(_month_index(m) - _month_index(month)))
    return dest.bands[(nearest, tier)]


def _month_index(month: str) -> int:
    y, m = month.split("-")
    return int(y) * 12 + int(m)


def daily_component(dest: DestinationData, req: TripRequest, nights: int) -> Component:
    level = dest.price_level if dest.price_level is not None else Decimal(1)
    per_adult_day = Money.of(DAILY_BASE_CAD[req.tier]) * level
    people = Decimal(req.adults) + Decimal(req.children) * CHILD_DAILY_SHARE
    days = nights + 1
    expected = per_adult_day * (people * days)
    rng = PriceRange(expected * Decimal("0.75"), expected, expected * Decimal("1.3"))
    src = f"price level {level:.2f} x Canada" if dest.price_level is not None else "no price level; Canadian average"
    return Component("daily", rng, "estimated", f"{per_adult_day} per adult per day, {days} days ({src})")


def ground_depart(month: str, today: date) -> date | None:
    """The first Friday on or after the later of the month's first day and a week from today; None if that
    falls outside the month."""
    start = max(date.fromisoformat(f"{month}-01"), today + timedelta(days=GROUND_LEAD_DAYS))
    d = start + timedelta(days=(4 - start.weekday()) % 7)
    return d if d.strftime("%Y-%m") == month else None


def ground_months(dest: DestinationData, today: date) -> list[str]:
    """Months a ground trip can be priced in: those with a hotel sample, else the next six."""
    first = today.strftime("%Y-%m")
    months = sorted({m for (m, _) in dest.bands if m >= first})
    if months:
        return months
    y, m = today.year, today.month
    return [f"{y + (m - 1 + i) // 12}-{(m - 1 + i) % 12 + 1:02d}" for i in range(6)]


def ground_component(g: Ground, req: TripRequest, nights: int, depart: date) -> tuple[Component, Fare] | None:
    """The cheaper of the public option and driving, round trip, for the whole group."""
    options: list[tuple[str, PriceRange, str]] = []
    if g.mode and g.fare is not None:
        riders = Decimal(req.adults) + Decimal(req.children) * CHILD_FARE_SHARE
        base = g.fare * (riders * 2)
        lo, ex, hi = PUBLIC_RANGE
        options.append((g.mode, PriceRange(base * lo, base * ex, base * hi),
                        f"{g.mode} from {g.fare} one way per adult (typical advance fare, about {g.hours:g}h), round trip"))
    if g.km > 0:
        cars = math.ceil(req.travellers / CAR_SEATS)
        zero = Money.of(0)
        per_car = CAR_COST_PER_KM * (g.km * 2) + (g.car_extra or zero).amount * 2 + (g.parking or zero).amount * nights
        base = Money.of(per_car * cars) + (g.car_per_person or zero) * (req.travellers * 2)
        lo, ex, hi = CAR_RANGE
        ferry = ", ferry" if g.car_extra else ""
        options.append(("car", PriceRange(base * lo, base * ex, base * hi),
                        f"driving {g.km * 2} km round trip (about {g.drive_hours:g}h each way): fuel{ferry} and parking, {cars} car(s)"))
    if not options:
        return None
    mode, rng, detail = min(options, key=lambda o: (o[1].expected.amount, o[0]))
    fare = Fare("", depart, depart + timedelta(days=nights), Money.of(0), depart, mode=mode)
    return Component("ground", rng, "estimated", detail), fare


def price_package(dest: DestinationData, req: TripRequest, nights: int, month: str, today: date) -> Package | None:
    """The trip priced by plane and, for places in reach, by ground; the cheaper one."""
    options = []
    if req.nights is not None or nights >= MIN_NIGHTS:  # flights never price weekend lengths on their own
        flight = flight_component(dest.fares, req, nights, month, today)
        if flight is not None:
            flights, fare = flight
            n = fare.nights if abs(fare.nights - nights) <= NIGHTS_TOLERANCE else nights  # the stay the fare allows
            options.append(_package(dest, req, n, month, today, flights, fare))
    if not options and dest.flight_model is not None and (req.nights is not None or nights >= MIN_NIGHTS):
        modeled = modeled_flight(dest, req, nights, month, today)
        if modeled is not None:
            options.append(_package(dest, req, nights, month, today, *modeled))
    if dest.ground is not None and (depart := ground_depart(month, today)) is not None:
        ground = ground_component(dest.ground, req, nights, depart)
        if ground is not None:
            options.append(_package(dest, req, nights, month, today, *ground))
    if not options:
        return None  # no way to get there priced
    return min(options, key=lambda p: p.total.expected.amount)


def _package(dest: DestinationData, req: TripRequest, nights: int, month: str, today: date, transport: Component, fare: Fare) -> Package:
    comps = [transport, lodging_component(dest, req, nights, month, today, fare.season), daily_component(dest, req, nights)]
    total = PriceRange.zero(req.budget.currency)
    for c in comps:
        total = total + c.total
    if total.expected <= req.budget:
        fit = "within"
    elif total.low <= req.budget:
        fit = "stretch"
    else:
        fit = "over"
    return Package(dest, nights, month, fare, comps, total, fit)


def best_package(dest: DestinationData, req: TripRequest, today: date) -> Package | None:
    """Cheapest month (or the requested one) and, without a fixed length, the longest trip that fits."""
    found = {f.month for f in dest.fares}
    if dest.flight_model is not None:
        found |= set(dest.flight_model.months)
    if dest.ground is not None:
        found |= set(ground_months(dest, today))
    months = [req.month] if req.month else sorted(found)
    candidates: list[Package] = []
    for month in months:
        if req.nights is not None:
            pkg = price_package(dest, req, req.nights, month, today)
        else:
            # Only lengths a cached fare actually offers, longest first; stop at the first that fits.
            found_lengths = {f.nights for f in dest.fares if f.month == month and f.nights in NIGHTS_SEARCH}
            if dest.flight_model is not None and not found_lengths:
                found_lengths |= set(MODEL_NIGHTS)
            if dest.ground is not None:
                found_lengths |= set(GROUND_NIGHTS)
            lengths = sorted(found_lengths, reverse=True)
            pkg = None
            for n in lengths:
                p = price_package(dest, req, n, month, today)
                if p is None:
                    break
                pkg = p
                if p.fit == "within":
                    break
        if pkg is not None:
            candidates.append(pkg)
    if not candidates:
        return None
    order = {"within": 0, "stretch": 1, "over": 2}
    return min(candidates, key=lambda p: (order[p.fit], -p.nights if req.nights is None else 0, p.total.expected.amount))


def rank(packages: list[Package], req: TripRequest, include_stretch: bool = True) -> list[Package]:
    keep = [p for p in packages if p.fit == "within" or (include_stretch and p.fit == "stretch")]
    if req.sort == "most_nights":
        key = lambda p: (p.fit != "within", -p.nights, p.total.expected.amount)
    else:
        key = lambda p: (p.fit != "within", p.total.expected.amount)
    return sorted(keep, key=key)

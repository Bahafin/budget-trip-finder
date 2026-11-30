"""Refresh jobs. Plain functions so a cron, GitHub Actions or Prefect can call them unchanged."""

from __future__ import annotations

import csv
import sqlite3
from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

from . import providers as p
from .config import Settings
from .meter import ApiError, Meter


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def upcoming_months(n: int, today: date | None = None) -> list[str]:
    """The next n calendar months, starting with next month."""
    d = (today or date.today()).replace(day=1)
    months = []
    for _ in range(n):
        d = (d + timedelta(days=32)).replace(day=1)
        months.append(d.strftime("%Y-%m"))
    return months


def refresh_reference(conn: sqlite3.Connection, s: Settings) -> dict[str, int]:
    """Price levels (World Bank) and travel advisories (Global Affairs Canada). Monthly is plenty."""
    meter = Meter(conn, "reference")
    levels = p.fetch_price_levels(meter)
    conn.executemany(
        "INSERT OR REPLACE INTO price_levels VALUES (?,?,?,?)",
        [(c, ratio, year, _now()) for c, (ratio, year) in levels.items()],
    )
    advisories = p.fetch_advisories(meter)
    conn.executemany(
        "INSERT OR REPLACE INTO advisories VALUES (?,?,?,?,?,?)",
        [(a.country_code, a.level, a.text, a.url, a.published, _now()) for a in advisories],
    )
    airlines = p.fetch_airlines(meter)
    conn.executemany("INSERT OR REPLACE INTO airlines VALUES (?,?)", list(airlines.items()))
    conn.commit()
    return {"price_levels": len(levels), "advisories": len(advisories), "airlines": len(airlines)}


def origins(s: Settings) -> list[dict[str, str]]:
    """Departure cities (data/seed/origins.csv): code, name, slug. Without the file, just the settings origin."""
    path = s.seed_dir / "origins.csv"
    if not path.exists():
        return [{"code": s.origin, "name": "Toronto", "slug": "toronto"}]
    return [{"code": r["code"].strip(), "name": r["name"].strip(), "slug": r["slug"].strip()}
            for r in csv.DictReader(path.open(encoding="utf8")) if r["code"].strip()]


def refresh_rough(conn: sqlite3.Connection, s: Settings) -> dict[str, int]:
    """The largest city with an airport in each country, for places we have no cached fares for (fallback.py).
    Free: the Travelpayouts cities list and GeoNames' public population file. Run monthly."""
    from . import fallback

    meter = Meter(conn, "rough")
    cities = p.fetch_cities(meter)
    picks = fallback.largest_cities(fallback.parse_geonames(fallback.download_geonames()), cities)
    if len(picks) < 100:
        raise RuntimeError(f"only {len(picks)} countries matched; keeping the last list")
    now = _now()
    conn.execute("DELETE FROM rough_places")
    conn.executemany(
        "INSERT INTO rough_places VALUES (?,?,?,?,?,?,?)",
        [(v["code"], v["name"], cc, v["lat"], v["lon"], v["pop"], now) for cc, v in sorted(picks.items())],
    )
    conn.commit()
    return {"places": len(picks)}


def pinned_pairs(s: Settings) -> dict[str, list[str]]:
    """The destination list per departure city, kept in the repo (data/seed/destinations.csv), so every machine
    shows the same places and a change to a list is a reviewed commit. Without the file, selection ranks."""
    path = s.seed_dir / "destinations.csv"
    if not path.exists():
        return {}
    out: dict[str, list[str]] = {}
    for r in csv.DictReader(path.open(encoding="utf8")):
        if r["code"].strip():
            out.setdefault((r.get("origin") or s.origin).strip(), []).append(r["code"].strip())
    return out


def pinned_list(s: Settings) -> list[str]:
    """Every pinned destination, across departure cities."""
    return sorted({c for codes in pinned_pairs(s).values() for c in codes})


def list_key(s: Settings) -> str:
    """What the current selection was made from; a change makes selection due."""
    pairs = pinned_pairs(s)
    pinned = ";".join(f"{o}={','.join(sorted(pairs[o]))}" for o in sorted(pairs))
    return "pinned:" + pinned + "|extra:" + ",".join(sorted(always_include(s)))


def always_include(s: Settings) -> list[str]:
    """Destinations picked by hand on top of the top-N by fare count (data/seed/always_include.csv)."""
    path = s.seed_dir / "always_include.csv"
    if not path.exists():
        return []
    return [r["code"].strip() for r in csv.DictReader(path.open(encoding="utf8")) if r["code"].strip()]


def add_extras(conn: sqlite3.Connection, s: Settings) -> list[str]:
    """Add the hand-picked destinations to the current selection without re-ranking the rest, so adding one
    place doesn't reshuffle the list (and the pages, themes and photos built around it)."""
    meter = Meter(conn, "extras")
    cities = {c["code"]: c for c in p.fetch_cities(meter)}
    blocked = {r["country_code"] for r in conn.execute("SELECT country_code FROM advisories WHERE level >= 2")}
    added = []
    for code in always_include(s):
        c = cities.get(code)
        if not c or not c.get("coordinates") or c["country_code"] in blocked:
            continue
        row = conn.execute("SELECT fares_seen FROM destinations WHERE code = ?", (code,)).fetchone()
        conn.execute(
            "INSERT OR REPLACE INTO destinations VALUES (?,?,?,?,?,?,1)",
            (code, c["name"], c["country_code"], c["coordinates"]["lat"], c["coordinates"]["lon"], row[0] if row else 0),
        )
        added.append(code)
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('always_include', ?)", (",".join(sorted(always_include(s))),))
    conn.commit()
    return added


KEEP_MIN_FARES = 5  # a selected place stays while our own per-place fare refresh still finds this many fares


def choose_destinations(counts: Counter[str], eligible: set[str], current: list[str], extras: list[str], n: int,
                        stored: dict[str, int] | None = None, keep_min: int = KEEP_MIN_FARES) -> list[str]:
    """Sticky selection. Places already on the list stay while they still have enough fares in our own table
    (`stored`, from the daily per-place refresh; the bulk counts in `counts` are small and noisy day to day,
    and each place carries pages, themes, a photo and Gate A trips). Only the gaps are filled from the bulk
    fare-count ranking. Hand-picked places are added on top."""
    have = stored if stored is not None else counts
    keep = [c for c in current if c not in extras and c in eligible and have.get(c, 0) >= keep_min][:n]
    for code, _ in counts.most_common():
        if len(keep) >= n:
            break
        if code in eligible and code not in keep and code not in extras:
            keep.append(code)
    return keep + [c for c in extras if c in eligible and counts[c] > 0 and c not in keep]


def select_destinations(conn: sqlite3.Connection, s: Settings) -> list[str]:
    """Pick the destinations: keep the current ones that still have fares, fill gaps with the places that have
    the most cached fares from the origin, and add the hand-picked ones in always_include.csv (all only if they
    aren't under an advisory)."""
    meter = Meter(conn, "select")
    counts: Counter[str] = Counter()
    for month in upcoming_months(s.months_ahead):
        counts.update(f.destination for f in p.fetch_fares(meter, s, month))
    cities = {c["code"]: c for c in p.fetch_cities(meter)}
    # Never recommend countries where Canada advises avoiding non-essential (2) or all (3) travel.
    blocked = {r["country_code"] for r in conn.execute("SELECT country_code FROM advisories WHERE level >= 2")}
    if not blocked:
        raise RuntimeError("no advisories loaded: run `refresh reference` before `select`")
    eligible = {
        code for code in counts
        if (c := cities.get(code)) and c.get("coordinates") and code != s.origin and c["country_code"] not in blocked
    }
    pairs = pinned_pairs(s)
    if pairs:
        pinned = pinned_list(s)
        eligible |= {c for c in pinned if (x := cities.get(c)) and x.get("coordinates") and x["country_code"] not in blocked}
        extras = [c for c in always_include(s) if c in eligible and c not in pinned]
        per_origin = {o: [c for c in codes if c in eligible and c != o] for o, codes in pairs.items()}
        per_origin.setdefault(s.origin, [])
        per_origin[s.origin] += [c for c in extras if c not in per_origin[s.origin]]
        chosen = sorted({c for codes in per_origin.values() for c in codes})
        _store_selection(conn, s, cities, eligible, counts, chosen)
        conn.execute("DELETE FROM selection")
        conn.executemany("INSERT OR IGNORE INTO selection VALUES (?, ?)",
                         [(o, c) for o, codes in per_origin.items() for c in codes])
        conn.commit()
        for o in per_origin:  # suggestions: busy routes from each departure city that aren't on its list
            oc: Counter[str] = Counter()
            for month in upcoming_months(s.months_ahead):
                oc.update(f.destination for f in p.fetch_fares(meter, replace(s, origin=o), month))
            suggest = [c for c, _ in oc.most_common(40) if (x := cities.get(c)) and x.get("coordinates")
                       and x["country_code"] not in blocked and c not in per_origin[o] and c != o][:5]
            if suggest:
                print(f"busy routes from {o} not on its list (add to data/seed/destinations.csv):", ", ".join(suggest))
        return chosen
    current = [r[0] for r in conn.execute("SELECT code FROM destinations WHERE selected = 1 ORDER BY fares_seen DESC")]
    stored = dict(conn.execute("SELECT destination, COUNT(*) FROM fares WHERE depart >= ? GROUP BY destination", (date.today().isoformat(),)).fetchall())
    eligible |= {c for c in current if (x := cities.get(c)) and x.get("coordinates") and x["country_code"] not in blocked}
    chosen = choose_destinations(counts, eligible, current, always_include(s), s.destinations, stored)
    _store_selection(conn, s, cities, eligible, counts, chosen)
    return chosen


def _store_selection(conn, s: Settings, cities, eligible: set[str], counts: Counter[str], chosen: list[str]) -> None:
    conn.execute("UPDATE destinations SET selected = 0")
    for code in eligible:
        c = cities[code]
        conn.execute(
            "INSERT OR REPLACE INTO destinations VALUES (?,?,?,?,?,?,?)",
            (code, c["name"], c["country_code"], c["coordinates"]["lat"], c["coordinates"]["lon"], counts[code], int(code in chosen)),
        )
    # Remember which lists this selection used, so a changed list triggers a new selection.
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('lists', ?)", (list_key(s),))
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('always_include', ?)", (",".join(sorted(always_include(s))),))
    conn.commit()


def _selected(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM destinations WHERE selected = 1 ORDER BY fares_seen DESC").fetchall()


def refresh_flights(conn: sqlite3.Connection, s: Settings) -> dict[str, int]:
    """Per destination and month: cached round-trip fares. Free; run daily."""
    meter = Meter(conn, "flights")
    today = date.today()
    conn.execute("DELETE FROM fares WHERE depart < ?", (today.isoformat(),))
    rows = 0
    for origin, code in conn.execute("SELECT origin, code FROM selection ORDER BY origin, code").fetchall():
        so = replace(s, origin=origin)
        for month in upcoming_months(s.months_ahead):
            try:
                fares = p.fetch_fares(meter, so, month, destination=code)
            except ApiError as e:
                if "not flightable" in str(e):  # a place reached only by ground (Niagara Falls): no airport
                    break
                raise
            conn.executemany(
                "INSERT OR REPLACE INTO fares VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (origin, f.destination, f.depart.isoformat(), f.ret.isoformat(), f.price, s.currency, f.airline,
                     f.transfers, f.link, f.found_on.isoformat(), _now())
                    for f in fares
                ],
            )
            rows += len(fares)
    conn.commit()
    return {"fares": rows, "history_rows": save_fare_history(conn, today)}


FOUND_PER_ORIGIN = 25  # cheapest new finds kept per departure city
FOUND_KEEP_DAYS = 7  # a find not seen in the sweep for this long drops off the site


def pick_found(fares: list[p.RawFare], listed: set[str], eligible: set[str], n: int = FOUND_PER_ORIGIN) -> dict[str, float]:
    """The n cheapest destinations in an anywhere sweep that are not on the list: code -> cheapest round trip."""
    cheapest: dict[str, float] = {}
    for f in fares:
        if f.destination in eligible and f.destination not in listed:
            cheapest[f.destination] = min(f.price, cheapest.get(f.destination, f.price))
    return dict(sorted(cheapest.items(), key=lambda kv: kv[1])[:n])


def refresh_discover(conn: sqlite3.Connection, s: Settings) -> dict[str, int]:
    """The daily anywhere sweep: one bulk fare query per departure city and month (trips inside the month), so cheap
    places that are not in data/seed/destinations.csv still show up, as labelled "new finds". Their fares are real
    cached fares; hotels and daily costs fall back to the country-level estimates. Free; about 12-18 calls a day."""
    meter = Meter(conn, "discover")
    today = date.today()
    cities = {c["code"]: c for c in p.fetch_cities(meter)}
    blocked = {r["country_code"] for r in conn.execute("SELECT country_code FROM advisories WHERE level >= 2")}
    if not blocked:
        raise RuntimeError("no advisories loaded: run `refresh reference` first")
    skip_csv = s.seed_dir / "found_skip.csv"  # places the sweep should never offer (regional airports and the like)
    skip = {r["code"] for r in csv.DictReader(skip_csv.open(encoding="utf8"))} if skip_csv.exists() else set()
    eligible = {code for code, c in cities.items()
                if c.get("coordinates") and c.get("country_code") not in blocked and code not in skip}
    kept = 0
    for o in origins(s):
        so = replace(s, origin=o["code"])
        listed = {r[0] for r in conn.execute("SELECT code FROM selection WHERE origin = ?", (o["code"],))} | {o["code"]}
        fares = [f for month in upcoming_months(s.months_ahead) for f in p.fetch_fares(meter, so, month)]
        found = pick_found(fares, listed, eligible)
        conn.executemany(
            "INSERT OR REPLACE INTO fares VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(o["code"], f.destination, f.depart.isoformat(), f.ret.isoformat(), f.price, s.currency, f.airline,
              f.transfers, f.link, f.found_on.isoformat(), _now()) for f in fares if f.destination in found],
        )
        for code, price in found.items():
            conn.execute(
                "INSERT INTO found_places VALUES (?,?,?,?,?,?,?) ON CONFLICT(origin, code) DO UPDATE SET "
                "last_seen = excluded.last_seen, min_price = excluded.min_price",
                (o["code"], code, cities[code]["name"], cities[code]["country_code"], today.isoformat(), today.isoformat(), price),
            )
        kept += len(found)
    cutoff = (today - timedelta(days=FOUND_KEEP_DAYS)).isoformat()
    conn.execute("DELETE FROM found_places WHERE last_seen < ?", (cutoff,))
    conn.executemany("DELETE FROM found_places WHERE code = ?", [(c,) for c in skip])
    # A place that has since joined a departure city's list is no longer a "new find" there.
    conn.execute("DELETE FROM found_places WHERE EXISTS "
                 "(SELECT 1 FROM selection s WHERE s.origin = found_places.origin AND s.code = found_places.code)")
    conn.commit()
    return {"found": kept}


def save_fare_history(conn: sqlite3.Connection, today: date) -> int:
    """Keep what today's cache shows: cheapest fare per departure city, destination, month and trip length.
    The fares table only holds the current cache, and this history can't be rebuilt later (PLAN 1.9)."""
    nights = "CAST(julianday(ret) - julianday(depart) AS INTEGER)"
    conn.execute(
        f"INSERT OR REPLACE INTO fare_history SELECT ?, origin, destination, substr(depart, 1, 7), {nights}, "
        f"MIN(price), COUNT(*), currency FROM fares WHERE depart >= ? "
        f"GROUP BY origin, destination, substr(depart, 1, 7), {nights}, currency",
        (today.isoformat(), today.isoformat()),
    )
    conn.commit()
    return conn.execute("SELECT COUNT(*) FROM fare_history WHERE day = ?", (today.isoformat(),)).fetchone()[0]


def seed_hotel_research(conn: sqlite3.Connection, s: Settings) -> dict[str, int]:
    """Load the hotel price research kept in the repo (data/seed/hotel_research.csv: one answer per place and
    comfort tier from public booking-site averages, source links only) into research_bands. Rows already there stay."""
    path = s.seed_dir / "hotel_research.csv"
    if not path.exists():
        return {"seeded": 0}
    seeded = 0
    for r in csv.DictReader(path.open(encoding="utf8")):
        method = (f"Median of {r['answers']} answer(s) from the hotel price research of 2026-11-26 and 27 "
                  "(public booking-site star-level averages; sources linked).")
        cur = conn.execute(
            "INSERT OR IGNORE INTO research_bands VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r["code"], r["tier"], r["month"], float(r["nightly_low"]), float(r["nightly_typical"]), float(r["nightly_high"]),
             r["confidence"], r["sources"], method, "9e478b28", "mistralai/mistral-large-4-1t-a52b", r["asked_on"], 0),
        )
        seeded += cur.rowcount
    conn.commit()
    return {"seeded": seeded}


def rebuild_bands(conn: sqlite3.Connection) -> int:
    """Hotel bands (nightly price per room by place, month and tier) from the stored research answers. There is one
    answer per place and tier and it serves every month: without hotel samples there is no month-to-month shape.
    Places and tiers with no answer are priced by the hotel model (engine.py HotelModel)."""
    conn.execute("DELETE FROM lodging_bands WHERE source IN ('liteapi', 'blend', 'research')")
    rows = [(r["destination"], r["month"], r["tier"], r["nightly_low"], r["nightly_typical"], r["nightly_high"], "CAD", 0,
             "research", r["asked_on"]) for r in research_bands(conn).values()]
    conn.executemany("INSERT OR REPLACE INTO lodging_bands VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    return len(rows)


def research_bands(conn: sqlite3.Connection) -> dict[tuple[str, str], sqlite3.Row]:
    """Usable research answers by (destination, tier)."""
    return {(r["destination"], r["tier"]): r
            for r in conn.execute("SELECT * FROM research_bands WHERE nightly_typical IS NOT NULL")}


# --- Scheduled entry point -------------------------------------------------------------------

# How old each dataset may get before `refresh auto` refreshes it.
MAX_AGE = {
    "reference": timedelta(days=25),  # World Bank, travel advisories
    "select": timedelta(days=30),  # destination list
    "rough": timedelta(days=25),  # largest city with an airport per country (places with no cached fares)
    "flights": timedelta(hours=20),  # daily
    "discover": timedelta(hours=20),  # daily anywhere sweep (new finds)
}


def last_success(conn: sqlite3.Connection, job: str) -> datetime | None:
    row = conn.execute("SELECT MAX(at) FROM api_calls WHERE job = ? AND status BETWEEN 200 AND 399", (job,)).fetchone()
    return datetime.fromisoformat(row[0]) if row and row[0] else None


def due_steps(conn: sqlite3.Connection, now: datetime | None = None, extras: list[str] | tuple[str, ...] = (),
              pinned: list[str] | tuple[str, ...] = ()) -> dict[str, str]:
    """Which refresh steps are due and why. Empty tables always count as due, so a fresh database rebuilds itself."""
    now = now or datetime.now(UTC)
    count = lambda sql: conn.execute(sql).fetchone()[0]
    empty = {
        "reference": any(count(f"SELECT COUNT(*) FROM {t}") == 0 for t in ("advisories", "price_levels", "airlines")),
        "select": count("SELECT COUNT(*) FROM destinations WHERE selected = 1") == 0,
        "rough": count("SELECT COUNT(*) FROM rough_places") == 0,
        "flights": count("SELECT COUNT(*) FROM fares") == 0,
        "discover": count("SELECT COUNT(*) FROM found_places") == 0,
    }
    due: dict[str, str] = {}
    for step, max_age in MAX_AGE.items():
        last = last_success(conn, step)
        if empty[step]:
            due[step] = "no data yet"
        elif last is None or now - last > max_age:
            due[step] = f"last refreshed {last:%Y-%m-%d %H:%M} UTC" if last else "never refreshed"
    if pinned:
        key = conn.execute("SELECT value FROM meta WHERE key = 'lists'").fetchone()
        want = pinned if isinstance(pinned, str) else "pinned:" + ",".join(sorted(pinned)) + "|extra:" + ",".join(sorted(extras))
        if key is None or key[0] != want:
            due.setdefault("select", "destination list in the repo changed")
    row = conn.execute("SELECT value FROM meta WHERE key = 'always_include'").fetchone()
    if extras and (row is None or row[0] != ",".join(sorted(extras))):
        due.setdefault("extras", "hand-picked destination list changed")
    if "select" in due or "extras" in due:
        due.setdefault("flights", "destination list changed")  # new destinations need fares too
    return due


def refresh_auto(conn: sqlite3.Connection, s: Settings, force: tuple[str, ...] = ()) -> dict[str, str]:
    """Run whatever is due, in dependency order. One failing step does not stop the others."""
    due = due_steps(conn, extras=always_include(s), pinned=list_key(s) if pinned_pairs(s) else ())
    for step in force:
        due.setdefault(step, "forced")
    steps = {
        "reference": refresh_reference,
        "select": select_destinations,
        "rough": refresh_rough,
        "extras": add_extras,
        "flights": refresh_flights,
        "discover": refresh_discover,
    }
    outcome: dict[str, str] = {}
    for step, fn in steps.items():
        if step not in due:
            outcome[step] = "skipped (fresh)"
            continue
        try:
            result = fn(conn, s)
            outcome[step] = f"ran ({due[step]}): {result if not isinstance(result, list) else f'{len(result)} destinations'}"
        except Exception as e:  # noqa: BLE001 - report and carry on; the export uses whatever data exists
            outcome[step] = f"FAILED ({due[step]}): {type(e).__name__}: {str(e)[:200]}"
    # Bands are derived from stored hotel prices, so rebuilding is free; doing it every run means a change to
    # the band rules reaches the site on the next run instead of waiting for the weekly hotel refresh.
    outcome["hotel research"] = f"seeded: {seed_hotel_research(conn, s)}"
    outcome["bands"] = f"rebuilt: {rebuild_bands(conn)}"
    return outcome

from datetime import UTC, datetime, timedelta

from tripfinder.db import connect
from tripfinder.jobs import due_steps

ALL = {"reference", "select", "rough", "flights", "discover"}
NOW = datetime(2026, 11, 26, 12, tzinfo=UTC)


def _db(tmp_path):
    return connect(tmp_path / "t.db")


def _log(conn, job, at):
    conn.execute("INSERT INTO api_calls (job, run, provider, endpoint, status, ms, bytes, at) VALUES (?,?,?,?,?,?,?,?)",
                 (job, job, "x", "/", 200, 1, 1, at.isoformat()))


def _fill(conn):
    conn.execute("INSERT INTO advisories VALUES ('MX',1,'t','u','p','f')")
    conn.execute("INSERT INTO price_levels VALUES ('MX',0.6,'2025','f')")
    conn.execute("INSERT INTO airlines VALUES ('AC','Air Canada')")
    conn.execute("INSERT INTO destinations VALUES ('CUN','Cancun','MX',21.1,-86.8,10,1)")
    conn.execute("INSERT INTO rough_places VALUES ('BOG','Bogota','CO',4.7,-74.07,7674366,'2026-11-26')")
    conn.execute("INSERT INTO fares VALUES ('YTO','CUN','2027-01-10','2027-01-17',300,'CAD','AC',0,'','2026-11-20','f')")
    conn.execute("INSERT INTO lodging_bands VALUES ('CUN','2027-01','mid',100,150,200,'CAD',0,'research','2026-11-20')")
    conn.execute("INSERT INTO found_places VALUES ('YTO','AUA','Aruba','AW','2026-11-26','2026-11-26',401)")
    conn.execute("INSERT INTO research_bands VALUES ('CUN','mid','2027-01',120,160,210,'medium','[]','m','s','x','2026-11-26',5)")


def test_empty_database_runs_everything(tmp_path):
    assert set(due_steps(_db(tmp_path))) == ALL


def test_fresh_data_skips_everything(tmp_path):
    conn = _db(tmp_path)
    _fill(conn)
    for job in ALL:
        _log(conn, job, NOW - timedelta(hours=2))
    assert due_steps(conn, NOW) == {}


def test_flights_are_daily_and_the_rest_wait(tmp_path):
    conn = _db(tmp_path)
    _fill(conn)
    for job in ("reference", "select", "rough"):
        _log(conn, job, NOW - timedelta(days=3))
    _log(conn, "flights", NOW - timedelta(hours=23))
    _log(conn, "discover", NOW - timedelta(hours=2))
    assert set(due_steps(conn, NOW)) == {"flights"}
    conn.execute("DELETE FROM api_calls WHERE job = 'flights'")
    _log(conn, "flights", NOW - timedelta(hours=21))
    assert set(due_steps(conn, NOW)) == {"flights"}  # a day's cache is stale after 20 hours


def test_new_destination_list_refreshes_the_fares_that_depend_on_it(tmp_path):
    conn = _db(tmp_path)
    _fill(conn)
    for job in ("reference", "rough", "flights", "discover"):
        _log(conn, job, NOW - timedelta(hours=2))
    _log(conn, "select", NOW - timedelta(days=40))
    assert set(due_steps(conn, NOW)) == {"select", "flights"}


def _research(conn, rows):
    conn.executemany("INSERT OR REPLACE INTO research_bands VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     [(c, t, "2027-01", lo, ty, hi, "medium", "[]", "m", "s", "x", "2026-11-26", 0) for c, t, lo, ty, hi in rows])


def test_bands_come_from_research_and_serve_every_month(tmp_path):
    from tripfinder.jobs import rebuild_bands

    conn = connect(tmp_path / "t.db")
    conn.execute("INSERT INTO lodging_bands VALUES ('ORL','2027-01','mid',1,2,3,'CAD',30,'liteapi','2026-11-20')")  # an old LiteAPI band
    _research(conn, [("ORL", "mid", 120, 170, 240), ("ORL", "budget", 80, 110, 150)])
    assert rebuild_bands(conn) == 2
    rows = conn.execute("SELECT tier, nightly_mid, source, sample_size FROM lodging_bands ORDER BY tier").fetchall()
    assert [(r["tier"], r["nightly_mid"], r["source"], r["sample_size"]) for r in rows] == [("budget", 110, "research", 0), ("mid", 170, "research", 0)]


def test_unusable_research_answers_make_no_band(tmp_path):
    from tripfinder.jobs import rebuild_bands

    conn = connect(tmp_path / "t.db")
    conn.execute("INSERT INTO research_bands VALUES ('ORL','mid','2027-01',NULL,NULL,NULL,'low','[]','m','s','x','2026-11-26',0)")
    assert rebuild_bands(conn) == 0


def test_seed_loads_the_repo_research_once_and_keeps_newer_rows(tmp_path):
    from tripfinder.config import load_settings
    from tripfinder.jobs import seed_hotel_research

    conn = connect(tmp_path / "t.db")
    s = load_settings()
    first = seed_hotel_research(conn, s)["seeded"]
    assert first >= 30
    conn.execute("UPDATE research_bands SET nightly_typical = 999 WHERE destination = 'CUN' AND tier = 'mid'")
    assert seed_hotel_research(conn, s)["seeded"] == 0  # already there: nothing is overwritten
    assert conn.execute("SELECT nightly_typical FROM research_bands WHERE destination = 'CUN' AND tier = 'mid'").fetchone()[0] == 999


def test_changed_hand_picked_list_makes_selection_due(tmp_path):
    conn = _db(tmp_path)
    _fill(conn)
    for job in ALL:
        _log(conn, job, NOW - timedelta(hours=2))
    assert due_steps(conn, NOW) == {}
    due = due_steps(conn, NOW, extras=["MEX"])
    assert due["extras"] == "hand-picked destination list changed" and "select" not in due and "flights" in due
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('always_include', 'MEX')")
    assert due_steps(conn, NOW, extras=["MEX"]) == {}


def test_selection_is_sticky():
    from collections import Counter

    from tripfinder.jobs import choose_destinations

    counts = Counter({"A": 100, "B": 90, "C": 80, "D": 12, "E": 4, "X": 3})
    eligible = set(counts)
    # Fresh start: top 3 by fare count.
    assert choose_destinations(counts, eligible, [], [], 3) == ["A", "B", "C"]
    # D was already chosen and still has >= 10 fares: it stays even though C now ranks higher.
    assert choose_destinations(counts, eligible, ["D", "A", "B"], [], 3) == ["D", "A", "B"]
    # E has dropped under 5 fares, so its slot is refilled from the ranking.
    assert choose_destinations(counts, eligible, ["E", "A", "B"], [], 3) == ["A", "B", "C"]
    # Keeping uses our own stored fares when given: D has 1 bulk fare today but 7 stored, so it stays.
    low = Counter({"A": 100, "B": 90, "C": 80, "D": 1})
    assert choose_destinations(low, set(low), ["D", "A", "B"], [], 3, stored={"D": 7, "A": 50, "B": 40}) == ["D", "A", "B"]
    # A place now under an advisory (not eligible) is dropped; hand-picked places are added on top.
    assert choose_destinations(counts, eligible - {"A"}, ["A", "B", "C"], ["X"], 3) == ["B", "C", "D", "X"]


def test_changed_list_in_repo_makes_selection_due(tmp_path):
    conn = _db(tmp_path)
    _fill(conn)
    for job in ALL:
        _log(conn, job, NOW - timedelta(hours=2))
    due = due_steps(conn, NOW, pinned=["CUN", "MEX"])
    assert due["select"] == "destination list in the repo changed" and "flights" in due
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('lists', 'pinned:CUN,MEX|extra:')")
    assert due_steps(conn, NOW, pinned=["MEX", "CUN"]) == {}


def test_old_database_gets_departure_city(tmp_path):
    import sqlite3

    from tripfinder.db import connect

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE destinations (code TEXT PRIMARY KEY, name TEXT NOT NULL, country_code TEXT NOT NULL, lat REAL, lon REAL,
            fares_seen INTEGER NOT NULL DEFAULT 0, selected INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE fares (destination TEXT NOT NULL, depart TEXT NOT NULL, ret TEXT NOT NULL, price REAL NOT NULL,
            currency TEXT NOT NULL, airline TEXT, transfers INTEGER, link TEXT, found_on TEXT NOT NULL, fetched_at TEXT NOT NULL,
            PRIMARY KEY (destination, depart, ret, airline));
        INSERT INTO destinations VALUES ('CUN','Cancun','MX',0,0,10,1);
        INSERT INTO fares VALUES ('CUN','2027-01-10','2027-01-17',300,'CAD','AC',0,'','2026-11-20','f');
    """)
    old.commit()
    old.close()
    conn = connect(path)
    assert [tuple(r) for r in conn.execute("SELECT origin, destination FROM fares")] == [("YTO", "CUN")]
    assert [tuple(r) for r in conn.execute("SELECT origin, code FROM selection")] == [("YTO", "CUN")]


def test_destination_lists_per_city(tmp_path):
    from pathlib import Path

    from tripfinder.config import Settings
    from tripfinder.jobs import list_key, origins, pinned_list, pinned_pairs

    (tmp_path / "destinations.csv").write_text("origin,code,name,country\nYTO,CUN,Cancun,MX\nYVR,TYO,Tokyo,JP\nYVR,CUN,Cancun,MX\n", encoding="utf8")
    (tmp_path / "origins.csv").write_text("code,name,slug,note\nYTO,Toronto,toronto,\nYVR,Vancouver,vancouver,\n", encoding="utf8")
    s = Settings("t", "m", Path("x.db"), tmp_path)
    assert pinned_pairs(s) == {"YTO": ["CUN"], "YVR": ["TYO", "CUN"]}
    assert pinned_list(s) == ["CUN", "TYO"]
    assert [o["slug"] for o in origins(s)] == ["toronto", "vancouver"]
    assert list_key(s).startswith("pinned:YTO=CUN;YVR=CUN,TYO")


def test_fare_history_keeps_cheapest_per_city_month_and_length(tmp_path):
    from datetime import date

    from tripfinder.jobs import save_fare_history

    conn = _db(tmp_path)
    conn.executemany("INSERT INTO fares VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
        ("YTO", "CUN", "2027-01-10", "2027-01-17", 300, "CAD", "AC", 0, "", "2026-11-20", "f"),
        ("YTO", "CUN", "2027-01-12", "2027-01-19", 280, "CAD", "WS", 0, "", "2026-11-20", "f"),
        ("YVR", "CUN", "2027-01-10", "2027-01-17", 400, "CAD", "AC", 0, "", "2026-11-20", "f"),
        ("YTO", "CUN", "2026-11-01", "2026-11-08", 100, "CAD", "AC", 0, "", "2026-10-20", "f"),  # already departed
    ])
    assert save_fare_history(conn, date(2026, 11, 26)) == 2
    rows = {(r["origin"], r["nights"]): (r["min_price"], r["fares"]) for r in conn.execute("SELECT * FROM fare_history")}
    assert rows == {("YTO", 7): (280, 2), ("YVR", 7): (400, 1)}


def test_flight_refresh_skips_places_without_an_airport(tmp_path, monkeypatch):
    from tripfinder import jobs
    from tripfinder.config import load_settings
    from tripfinder.meter import ApiError

    conn = _db(tmp_path)
    conn.execute("INSERT INTO selection VALUES ('YTO','XLV'), ('YTO','YOW')")
    asked = []

    def fake_fetch(meter, s, month, destination=None):
        asked.append(destination)
        if destination == "XLV":  # Niagara Falls: reached by train or car only
            raise ApiError("aviasales", 400, '{"error":"bad request: airport XLV: not flightable"}')
        return []

    monkeypatch.setattr(jobs.p, "fetch_fares", fake_fetch)
    out = jobs.refresh_flights(conn, load_settings())
    assert out["fares"] == 0
    assert asked.count("XLV") == 1 and "YOW" in asked  # one try for the place without an airport, the rest go on


def test_pick_found_keeps_the_cheapest_unlisted_places():
    from datetime import date

    from tripfinder.jobs import pick_found
    from tripfinder.providers import RawFare

    d = date(2027, 2, 1)
    fare = lambda code, price: RawFare(code, d, d, price, "AC", 0, "", d)
    fares = [fare("CUN", 300), fare("AUA", 450), fare("AUA", 401), fare("BCN", 493), fare("BGW", 200), fare("MIA", 510)]
    got = pick_found(fares, listed={"CUN", "YTO"}, eligible={"CUN", "AUA", "BCN", "MIA"}, n=2)
    assert got == {"AUA": 401, "BCN": 493}  # CUN is listed, BGW not eligible (advisory), MIA past the cap


def test_new_finds_load_after_the_list_and_drop_when_stale(tmp_path):
    from datetime import date

    from tripfinder.search import load_destinations

    conn = _db(tmp_path)
    _fill(conn)
    conn.execute("INSERT INTO selection VALUES ('YTO','CUN')")
    conn.execute("INSERT INTO fares VALUES ('YTO','AUA','2027-01-10','2027-01-15',401,'CAD','WS',0,'','2026-11-25','f')")
    conn.execute("INSERT INTO found_places VALUES ('YTO','NAS','Nassau','BS','2026-11-01','2026-11-10',430)")  # stale
    ds = load_destinations(conn, date(2026, 11, 26), "YTO")
    assert [(d.code, d.found) for d in ds] == [("CUN", False), ("AUA", True)]
    assert ds[1].name == "Aruba" and ds[1].bands == {}  # no hotel sample: the engine uses the country estimate

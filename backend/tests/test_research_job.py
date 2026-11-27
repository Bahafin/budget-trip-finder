from datetime import date

from tripfinder import jobs
from tripfinder import research as r
from tripfinder.config import load_settings
from tripfinder.db import connect
from tripfinder.engine import LodgingBand, PriceRange, _band_label
from tripfinder.money import Money


def _row(conn, dest, tier, month, lo, ty, hi, asked="2026-11-20"):
    conn.execute("INSERT OR REPLACE INTO research_bands VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (dest, tier, month, lo, ty, hi, "medium", '[{"title":"t","url":"https://x"}]', "m", "s", "x", asked, 6))


def test_blend_averages_sample_and_research_and_follows_the_sample_shape(tmp_path):
    conn = connect(tmp_path / "t.db")
    _row(conn, "CUN", "mid", "2027-01", 150, 200, 260)
    _row(conn, "AUA", "mid", "2027-01", 180, 240, 300)  # no sample: research alone
    _row(conn, "LIS", "mid", "2027-01", None, None, None)  # unusable answer: ignored
    sampled = {
        ("CUN", "2027-01", "mid"): (100, 150, 200, 30, "CAD", "2026-11-25"),
        ("CUN", "2027-02", "mid"): (120, 180, 240, 28, "CAD", "2026-11-25"),  # the sample says February is 20% dearer
        ("CUN", "2027-01", "budget"): (60, 80, 100, 20, "CAD", "2026-11-25"),  # no research for this tier
    }
    rows = {(d, m, t): row for d, m, t, *row in jobs.blend_research(sampled, jobs.research_bands(conn))}
    assert rows[("CUN", "2027-01", "mid")] == [125.0, 175.0, 230.0, "CAD", 30, "blend", "2026-11-20"]
    assert rows[("CUN", "2027-02", "mid")][:3] == [150.0, 210.0, 276.0]  # research x 1.2, then averaged
    assert rows[("CUN", "2027-01", "budget")][5] == "liteapi"
    assert rows[("AUA", "2027-01", "mid")] == [180, 240, 300, "CAD", 0, "research", "2026-11-20"]
    assert not any(d == "LIS" for d, _, _ in rows)


def test_queue_asks_missing_mid_tier_first_then_stale_and_steady_new_finds(tmp_path):
    conn = connect(tmp_path / "t.db")
    conn.execute("INSERT INTO destinations VALUES ('CUN','Cancun','MX',0,0,20,1)")
    conn.execute("INSERT INTO destinations VALUES ('LIS','Lisbon','PT',0,0,10,1)")
    conn.execute("INSERT INTO found_places VALUES ('YTO','AUA','Aruba','AW','2026-11-20','2026-11-26',401)")  # steady
    conn.execute("INSERT INTO found_places VALUES ('YTO','NAS','Nassau','BS','2026-11-26','2026-11-26',390)")  # new today
    _row(conn, "CUN", "mid", "2027-01", 150, 200, 260, asked="2026-11-20")  # fresh
    _row(conn, "LIS", "budget", "2026-12", 80, 100, 120, asked="2026-09-01")  # stale
    q = jobs.research_queue(conn, date(2026, 11, 27))
    assert q[:2] == [("LIS", "Lisbon", "PT", "mid"), ("AUA", "Aruba", "AW", "mid")]
    assert ("CUN", "Cancun", "MX", "mid") not in q
    assert not any(c == "NAS" for c, *_ in q)
    assert q[-1] == ("LIS", "Lisbon", "PT", "budget")  # stale answers come after every missing one


def test_research_job_never_spends_past_the_plan(tmp_path, monkeypatch):
    conn = connect(tmp_path / "t.db")
    conn.execute("INSERT INTO destinations VALUES ('CUN','Cancun','MX',0,0,20,1)")
    s = load_settings()
    monkeypatch.setattr(r, "keys", lambda: {"nvidia": "n", "tavily": "t"})
    asked = []
    monkeypatch.setattr(r, "cached", lambda *a, **k: asked.append(a) or {"no_data": True, "method": "x"})
    monkeypatch.setattr(r, "plan_searches_left", lambda k=None: jobs.RESEARCH_MAX_SEARCHES - 1)
    assert jobs.refresh_research(conn, s)["asked"] == 0 and not asked
    monkeypatch.setattr(r, "plan_searches_left", lambda k=None: None)
    assert "skipped" in jobs.refresh_research(conn, s) and not asked
    monkeypatch.setattr(r, "plan_searches_left", lambda k=None: 1000)
    assert jobs.refresh_research(conn, s)["asked"] == 3  # one place, three tiers (fewer than the daily limit)
    assert conn.execute("SELECT COUNT(*) FROM research_bands WHERE nightly_typical IS NULL").fetchone()[0] == 3
    monkeypatch.setattr(r, "keys", lambda: {"nvidia": "", "tavily": ""})
    assert "skipped" in jobs.refresh_research(conn, s)


def test_band_labels():
    rng = PriceRange(Money.of(1), Money.of(2), Money.of(3))
    assert _band_label(LodgingBand(rng, 12, date(2026, 11, 1), "liteapi"), 3) == ("sampled (3d)", "from 12 hotel prices")
    assert _band_label(LodgingBand(rng, 12, date(2026, 11, 1), "blend"), 3)[0] == "sampled+researched (3d)"
    assert _band_label(LodgingBand(rng, 0, date(2026, 11, 1), "research"), 3) == ("researched (3d)", "from public price research")

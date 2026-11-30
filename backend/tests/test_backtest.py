"""The fallbacks must keep passing Gate A's bar on the 50 hand-checked trips (see backtest.py)."""

from tripfinder import backtest


def test_fallbacks_pass_the_gate_a_bar_without_scoring_a_trip_on_its_own_place():
    scenarios = backtest.run()
    shipped = [s for s in scenarios if not s.name.startswith("  ")]
    assert len(shipped) == 4 and all(s.n >= 40 for s in shipped)
    for s in shipped:
        assert s.median_abs <= backtest.PASS_MARK, f"{s.name}: {s.median_abs:.0%}"


def test_report_lists_every_scenario_and_the_pass_mark():
    text = backtest.report(backtest.run())
    assert "20% or less" in text and text.count("| yes |") == 4

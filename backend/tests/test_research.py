"""The hotel research agent's offline parts: answer parsing, rule checks, page cleanup (no network)."""
from tripfinder.research import check, page_text, parse_answer, skill_text

GOOD = {"no_data": False, "nightly_cad": {"low": 150, "typical": 200, "high": 280},
        "sources": [{"url": "https://example.org/a", "quote": "the average 4-star room was US$145 in January"}]}


def test_parse_answer_takes_the_json_out_of_surrounding_text():
    a = parse_answer('<think>hmm</think>Here you go:\n```json\n{"no_data": true, "method": "nothing found"}\n```')
    assert a == {"no_data": True, "method": "nothing found"}
    assert parse_answer("no json here")["no_data"] is True


def test_check_accepts_a_sourced_answer_and_flags_rule_breaks():
    assert check(GOOD) == []
    assert "no sources" in check({**GOOD, "sources": []})
    assert any("order" in p or "hold" in p for p in check({**GOOD, "nightly_cad": {"low": 300, "typical": 200, "high": 280}}))
    assert "no source quotes a number" in check({**GOOD, "sources": [{"url": "https://x.org", "quote": "pricey"}]})
    tax_only = {"url": "https://x.org/tax", "quote": "a lodging tax applies"}
    assert check({**GOOD, "sources": [*GOOD["sources"], tax_only]}) == []  # a source backing an adjustment may have no number
    assert check({"no_data": True}) == []


def test_page_text_drops_scripts_and_tags():
    t = page_text("<html><script>var x=1</script><h1>Hotels</h1><p>Average &amp; more: $150</p></html>")
    assert "var x" not in t and "Average & more: $150" in t


def test_skill_loads_without_front_matter():
    s = skill_text()
    assert s.startswith("# Hotel price research") and "Never" not in s.split("\n")[0]

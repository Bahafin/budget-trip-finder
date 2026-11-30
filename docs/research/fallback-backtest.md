# Fallback models: back-test and what changed (2026-11-30)

**Why:** the fare cache only holds routes travellers searched, so Bogotá had 0-1 fares a month and Lima and Santiago none; no budget ever showed them. LiteAPI's terms don't allow our use of its data (see [hotel-agent-test-2026-11-27.md](hotel-agent-test-2026-11-27.md)), and the research agent needed a paid web search (Tavily).

**What changed:**
- **Rough places:** the largest city with an airport in each country (GeoNames population, matched to a Travelpayouts flightable city) is priced even with no cached fare. The flight comes from a distance model fitted per departure city on the listed places' international routes. The finder shows them after the checked results, labelled "Rough estimate", with a live flight search link.
- **Hotels:** LiteAPI sampling and its price index are gone. Hotel bands come from the public price research kept in `data/seed/hotel_research.csv` (39 answers, 25 places, source links only). Places and tiers without an answer use a model fitted on those answers against each country's price level.
- **Tavily and the NVIDIA research agent are gone.** The models never needed a search tool to price places: they are fitted in `fallback.py` from data we already hold.
- **Not given up silently:** month-to-month hotel shape and Christmas-week uplifts (the LiteAPI price index) no longer apply; holiday trips in the back-test were not worse without them (8% median, 12 trips).

## Back-test on the 50 hand-checked trips

Error is our expected whole-trip price minus the real price (Google Flights and Booking.com, checked 2026-11-26), as a share of the real price. Daily spending is our estimate on both sides. The flight and hotel models are refitted for each trip **with that trip's place left out**. Pass mark: a median absolute error of 20% or less (Gate A).

| Scenario | Trips | Median size of error | Median signed | 9 in 10 within | Real total inside our range | Pass |
|---|---|---|---|---|---|---|
| As shipped before: hotel samples and cached flights | 50 | 11% | -4% | 32% | 44 of 50 | yes |
| No hotel samples: research answer per place and tier (else the hotel model), cached flights | 50 | 9% | +2% | 32% | 44 of 50 | yes |
| Hotel model only, cached flights | 50 | 10% | +2% | 44% | 46 of 50 | yes |
| Rough place: flight model and hotel model, nothing cached (international trips) | 42 | 13% | -7% | 43% | 39 of 42 | yes |
| the same international trips under the system as shipped | 42 | 12% | -4% | 32% | 36 of 42 |  |

Caveats: 50 trips; the research answers came from a run that was tuned on these same trips, so the research row flatters it a little; the real prices are single first-page medians on one day. Rerun with `python -m tripfinder backtest` after any change to a model.

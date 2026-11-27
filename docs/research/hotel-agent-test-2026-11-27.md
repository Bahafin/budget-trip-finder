# Hotel prices from a research agent: 50-trip test, 2026-11-27

**Why:** LiteAPI's terms (connect.nuitee.com/terms, 12 Sep 2025) license its data only for showing rates and taking bookings through LiteAPI. They exclude derived work, benchmarking and databases, so our current use (hotel ranges built from its rates, users sent to Expedia) doesn't fit. Owner's decision 2026-11-27: keep LiteAPI for now (the site is hidden from search) and test an AI research agent as the replacement.

**Setup:**
- Skill `.claude/skills/hotel-price-research/SKILL.md`. Runner `python -m tripfinder.research gate-a`.
- Model: Mistral Large 4 (`mistralai/mistral-large-4-1t-a52b`) on NVIDIA NIM's free endpoint. Kimi K3.1 Pro was too slow there: about 19 s for a one-word reply, and it didn't finish one question in 10 minutes.
- Tools: Tavily web search, plus page reading that respects robots.txt.
- Each of the 50 hand-checked trips (`docs/gate-a/sheet.csv`, real prices from Booking.com on 2026-11-26) was asked as city + month + comfort level, for one room for two, per night in CAD.
- "Ours" is the current hotel figure, built from LiteAPI sandbox samples.

## Result (per room per night, absolute error vs the real price)

| | Median error | 90th percentile | Within 25% | Real price inside the given range |
|---|---|---|---|---|
| Ours (LiteAPI sandbox bands) | 24% | 52% | 25 / 50 | - |
| **Agent** | **26%** | **112%** | **24 / 50** | 34 / 50 |
| Average of the two | **17%** | 65% | **31 / 50** | - |

- **Answers:** 50 of 50 usable after two fixes: a longer answer limit with a "JSON only" retry, and accepting tax-only sources. Every answer quotes 2-4 sources with links; 49 of 50 rated themselves "medium" confidence.
- **Bias:** the agent runs high (median signed error +14%). Dividing by 1.14 only brings it to 25%.
- **By comfort level, agent:** budget 22%, upscale 34%, mid 36%.
- **Its worst misses:**
  - Dubai 5-star: $800 vs $275 real.
  - Orlando 5-star: +237% and +309%. Ours missed Orlando badly too.
  - Fort Lauderdale 4-star: +126%.
  - Bangkok 4-star: +112%.

  These come from sources that average in luxury resorts or market-wide ADR reports. Where it did well: Liberia, Dallas, Hong Kong, Amsterdam, Paris, London, Vancouver, all within about 5%.
- **Independent errors:** the agent and LiteAPI are wrong on different trips, which is why their average (17%) beats both.

## What it means

- **Alone, the agent is about as accurate as the LiteAPI sandbox.** It's a workable replacement on accuracy, with two gains: every number has a public, quotable source and a date, and there's no licence problem. Its long tail of big overestimates is worse.
- **Next improvements to try** (re-test on these same 50 before trusting them):
  1. Tell the skill to prefer room-only medians over market ADR and luxury-weighted averages, and to sanity-check against two individual hotels.
  2. Ask twice and take the lower of two close answers, or the median of three.
  3. A second model as a cross-check.
- **Cost and time:** $0 on the free NIM tier plus Tavily's free allowance. About 3-6 minutes per question, 4 at a time: about 1-2 hours for the 49 questions. The site needs about 40 places × 3 months × 3 levels ≈ 360 questions a month, so it would run as a background monthly job, not on page views.
- **Caveat:** the real prices are single Booking.com first-page medians on one day, so some "misses" are the checking method itself (e.g. New York in December).

## Round 2: tightened skill (same 50 trips, one answer per question)

What changed in the skill (version `9e478b28`):
- **The target is spelled out:** "typical" means the middle of a booking site's first page for that star rating, taxes included, on an ordinary week. That's exactly how our real prices were checked.
- **Booking and price-comparison sites' star-level averages** (KAYAK, momondo, HotelsCombined and similar) now set the typical figure. Market reports (STR, CoStar, Knight Frank), luxury guides and Disney resort tables are cross-checks only.
- **Season and taxes are adjusted once:** no peak uplift on a figure that is already for that month, and no taxes on a figure that already includes them.
- **A final check:** if the answer is more than 1.4 times a booking-site average, or under 0.7 times it, the agent must move toward the average or say why.

The runner now caches answers per skill version and can ask each question several times and take the median (`--runs N`).

| Hotel per night, error vs real | Median | 90th pct | Within 25% | Bias |
|---|---|---|---|---|
| Ours (LiteAPI sandbox bands) | 24% | 46% | 25 / 50 | -8% |
| Agent, round 1 | 26% | 96% | 24 / 50 | +14% |
| **Agent, round 2** | **19%** | **58%** | **30 / 49** | **+3%** |
| **Average of round 2 and ours** | **14%** | **38%** | **36 / 49** | -3% |

(The 90th percentiles are computed slightly differently from the round 1 table above; both rounds are scored the same way here.)

- **Better than LiteAPI sandbox on its own now** (19% vs 24%), and almost unbiased. The real price fell inside its range on 32 of 49.
- **By comfort level:** budget 11%, upscale 17%, mid 24%.
- **Fixed or much better:**
  - Bangkok 4-star: $120 vs $92 real (was $195).
  - Bangkok 5-star: $290 vs $293 real (was $480).
  - Fort Lauderdale 4-star: +52% (was +126%).
  - Dubai 5-star: +115% (was +191%).
- **Still wrong:**
  - **Orlando 5-star**, twice: about 3 times the real price. Its sources are Disney-heavy; the Booking.com search found cheaper non-Disney 5-stars.
  - **Kingston and Cancun 4-star:** about twice the real price.
  - **New misses on the low side:** Punta Cana 4-star (-49%) and Frankfurt 5-star (-49%).
- **Caution: tuned on the test.** The skill was tightened by looking at these same 50 trips, so 19% flatters it a little. Before relying on it, check it on fresh trips (Gate A 2.4b with new dates would do).
- **Speed:** NIM's free tier was slow today, at about 10 minutes per question with 8 at a time. A monthly run of about 360 questions would take most of a day in the background, which is still fine.
- **Median of three: paused.** The extra runs were stopped part way on 2026-11-27 (see "Search cost" below); the answers so far are cached, so it can resume.

## Search cost (found 2026-11-27)

The agent used a median of **19 web searches per answer**. The Tavily account's plan allows 1,500 searches a month. By the time the run was stopped, it had used 4,283: 2,783 of them were billed pay-as-you-go, about $22 at Tavily's usual $0.008 a search.

So the version that feeds the site (`refresh research`, below) is built around the allowance:
- **8 searches per question**, then the agent must answer from the pages it has. Page reads are free. This cap is untested: the 19% above used about 19 searches.
- **4 questions a day, at most.** Before each run it reads Tavily's own usage counter and asks only what fits in what's left of the plan, so it never goes into pay-as-you-go.

## On the site (built 2026-11-27)

- **What is asked:** `refresh research` (part of the daily `refresh auto`) asks about one month per place and comfort level, the middle month of the window. Mid tier comes first for every place, then budget, then 5-star. Listed places come before new finds that have shown up in the sweep for 3 or more days. An answer is asked again after 45 days, or when its month has passed.
- **How it is used:** where there is a LiteAPI sample, the band is the average of the sample and the agent (14% in the test). Other months follow the sample's own month-to-month shape. A place with no sample, such as a new find, uses the agent alone instead of the country-level guess.
- **What the site says:** "Sampled and researched rates" or "Researched hotel rates", with the agent's sources linked under "How we estimated this". A new find with a researched hotel says so in its note.
- **Checked on a database copy** loaded with the 39 usable answers from this test: 106 bands blended and 3 researched-only. The browser engine matches Python (8/8). For example, Chicago 5-star in December went from $580 to $884 (real price $846).
- **Pace:** 45 listed places × 3 comfort levels is 135 questions. At 4 a day, the first pass takes about 5 weeks, and it pauses for the rest of a month once the plan allowance is used up.


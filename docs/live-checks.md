# Live price checks (LiteAPI)

Written 2026-12-01. Status: **built, switched off.** Nothing calls LiteAPI until the owner turns it on (see "Turning it on").

## Why

The daily cache and the distance model give a price for every place, but they are estimates. A live check shows the price right now for one trip, so a visitor can see what is real. A live check never changes the ranking; it only adds a line to a card the visitor has opened.

## What LiteAPI charges

Source: [LiteAPI pricing page](https://docs.nuitee.com/reference/api-pricing-usage-costs), read 2026-12-01. The page can change.

| Item | Rule |
|---|---|
| Hotel searches | Free within a 5,000:1 search-to-book ratio. Past that, usage "may be billed"; no price is given |
| Flight searches | EUR 0.005 each beyond 1,500 searches per booking in the billing period |
| Flight booking fee | 1% of the trip value, minimum EUR 2, maximum EUR 10 per booking |
| Places lookups | $0.01 a request. **We never call them**: hotel lists come from the free hotel content endpoint |
| Price index | $0.05 a request (the tool text said $0.02). **We never call it** |
| Billing | Monthly. No starter allowance |

Not on the page, and still open: how the ratio is measured, whether cheapest-rate calls count as searches, the margin we earn per booking, and the caching rules (the terms of service).

## How a check works

1. **Trigger.** Only when a visitor presses "Check live price" on a card. Never on page load, never for crawlers, never to rank results.
2. **Cache.** The Pages Function `/api/live` first looks for the same check (same place, dates, party and tier) saved in the last few minutes. A hit costs no search. Saved results live for 15 minutes (hotels) or 10 minutes (flights), under the 13 minutes a flight offer stayed valid in testing.
3. **Budget.** If there is no hit, the budget governor decides. Monthly allowance = bookings that month x ratio x 0.5 (hotels 5,000, flights 1,500), plus a small trial allowance for the days before the first booking. A hard cap of 400 searches a day applies on top. When the budget is spent the card keeps its estimate and says there is no live price right now.
4. **Search.**
   - Hotels: one batched cheapest-rate call for up to 25 hotels of the chosen star level in the city (hotel list from LiteAPI content, 4 stars for mid-range, 5 for upscale, 3 or fewer for budget). We show the lowest, median and upper-quartile nightly price, and nothing if fewer than 3 hotels are priced.
   - Flights: one round-trip search for the card's own dates. We show the cheapest offer for the whole party.
5. **Labels.** The card line reads "Live at 3:42 p.m." with the time. Nothing is kept longer than the cache time. The estimate and ranking above it do not change.

## Rules that stop it costing money

- A search is counted before it goes out, so failed calls count.
- One page of hotel results is one search because the hotels are batched. Flights are one search per route, so they are never run for a whole list.
- The cache key has no visitor information. Many visitors checking the same trip share one search.
- Same-site requests only; inputs are validated (airport codes, dates within 11 months, 1 to 8 adults, 1 to 30 nights).
- The key lives in a Cloudflare secret and never reaches the browser.

## Turning it on

All steps are the owner's (Cloudflare account and the LiteAPI relationship):

1. Cloudflare Pages project `farenough` > Settings > Bindings: add a **KV namespace** bound as `LIVE_KV` (free plan: 1,000 writes a day, which the 400-search cap respects).
2. Settings > Variables: secret `LITEAPI_KEY`; variables `LIVE_ENABLED=1`, `LIVE_TRIAL_HOTEL`, `LIVE_TRIAL_FLIGHT` (small numbers, for the days before the first booking; leave at 0 until LiteAPI has answered the questions below), `LIVE_BOOKINGS_HOTEL`, `LIVE_BOOKINGS_FLIGHT` (bookings this month; the owner updates them until a booking feed is built).
3. Use a **production key** (`prod_`). A sandbox key (`sand_`) is what we tested with, and its prices may be samples.
4. In `site/index.html` set `LIVE_CHECKS = true`.

## Questions for LiteAPI (before turning it on)

1. What is the price of hotel searches past 5,000:1, and do cheapest-rate calls count as searches?
2. Is the ratio measured per calendar month or over the account's life? Is there a starter allowance before the first booking?
3. May we keep a rate for up to its offer expiry (about 15 minutes), and does a cached result count once or per visitor?
4. What margin do we earn per hotel booking and per flight booking? The flight booking fee of up to EUR 10 has to come out of it.

## What this does not do yet

- **Ranking.** Results are still ranked by expected price. The idea of ranking estimated places by the high end of their range, so an estimate cannot beat a verified trip on optimism, is not built. It changes the Python engine, `site/engine.js` and the golden test together, so it is its own piece of work.
- **Verified labels on every card.** Only the card the visitor opens gets a live line.
- **Booking feed.** The booking counts are variables the owner updates by hand.
- **Playwright and similar scraping.** Not used. Expedia, Booking.com and Skyscanner terms bar automated access, and nothing in this design needs it.

## Tests

`node --test functions/tests/live.test.mjs` covers the budget rules, input checks, cache keys, rooms, hotel choice and both summaries. The Function itself needs a Cloudflare environment. See the smoke test result in the "Checked so far" note below.

## Checked so far

Smoke test 2026-12-01: the Function was run locally (with stand-ins for the cache and KV) against LiteAPI's **sandbox**, for Toronto to Cancun, Jan 12-17 2027, two adults, mid-range.

- Hotels: 24 four-star hotels priced; nightly low $84, median $231, upper quartile $324 (CAD). Our own mid-range estimate for Cancun in January is $465 a night, so the two disagree by about half. The sandbox may serve sample prices, so do not read this as an error in either until a production key shows the same gap.
- Flights: cheapest offer $941 for two ($470 each).
- A repeat hotel check came back from the cache and used no search; the counters in KV went up by one per real search.
- With no environment set, the Function answers `{"status":"off"}`.

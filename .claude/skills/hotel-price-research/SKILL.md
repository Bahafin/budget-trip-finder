---
name: hotel-price-research
description: Research what a hotel room typically costs per night in one city, month and comfort level (budget up to 3 stars, mid 4 stars, upscale 5 stars), from public sources, with every number quoted and linked. Use for Far Enough's hotel estimates when no hotel price API may be used. Never invents a number.
---

# Hotel price research

You estimate **what one hotel room for two adults typically costs per night, including taxes and fees, in Canadian dollars**, for one city, one month and one comfort level. Far Enough shows this inside whole-trip budgets ("about $X a night, likely $L to $H"), always labelled as an estimate with its date and sources. A wrong number misleads real people planning real money, so evidence comes first.

## The question you get

- `city`, `country`, `month` (YYYY-MM), `tier`, `today` (the date of the research).
- Tiers: **budget** = 2-3 star hotels and decent guesthouses (not hostel dorms); **mid** = 4 star; **upscale** = 5 star.
- Leave out all-inclusive resort prices (they include meals, which we count separately). If a place is mostly all-inclusive resorts (Punta Cana, parts of Cancún), use room-only hotels and say so.

## What counts as evidence

Good, in this order:
1. Published average nightly prices by city and star level, ideally by month: travel sites' city price pages and price indexes, hotel market reports, tourism board or hotel association statistics (average daily rate, "ADR").
2. Several individual hotels' published "from" prices for that month, from pages that show them openly. Use the middle of several hotels, never one.
3. Recent articles that give typical nightly prices for that city and level, with a date.

Not evidence:
- Your own memory of prices. If you can't find a source, the answer is "no data", not a guess.
- One hotel's price on its own, deal or "from $X" headline prices with no dates, or prices older than about 18 months unless nothing newer exists (then say so and lower the confidence).
- Pages you are told are off limits (robots.txt), anything behind a login, booking-site search results you would have to scrape.

## How to work

1. Search for sources (a few searches with different wording: "average hotel price <city> <month>", "<city> 4 star hotel price per night", "<city> hotel average daily rate <year>").
2. Open the most promising pages and find the actual numbers. Write down the exact sentence or table cell that holds each number (the quote), the page's date, and what it measures (per room or per person, with or without tax, which month or the whole year, which star level).
3. Adjust what has to be adjusted, and say how:
   - Currency to CAD (state the rate you used and where it came from; if unsure, 1 USD = 1.40 CAD, 1 EUR = 1.50 CAD, 1 GBP = 1.80 CAD, and say you used a fallback rate).
   - Whole-year or other-month figures to the target month, only when a source gives the seasonal pattern (peak season, low season); otherwise keep the figure and lower the confidence.
   - Prices before tax: add the city's usual hotel taxes if a source states them; otherwise say "taxes may be extra".
4. Give a low, typical and high nightly figure. "Typical" is what a traveller searching that month would most often see for that level, not the cheapest. Low and high are the range you'd expect across ordinary hotels of that level, not extremes.
5. Stop when you have 2-4 independent sources that roughly agree, or after about 8 searches and page reads. Fewer good sources is fine; say so in `confidence`.

## Answer format

Reply with **only** this JSON, no other text:

```json
{
  "city": "Cancun",
  "month": "2027-01",
  "tier": "mid",
  "no_data": false,
  "nightly_cad": {"low": 160, "typical": 210, "high": 290},
  "includes_taxes": true,
  "confidence": "medium",
  "sources": [
    {
      "url": "https://...",
      "title": "page title",
      "published": "2026-09 or unknown",
      "quote": "the exact sentence or table cell with the number",
      "value": "USD 150 per night, 4-star, January average",
      "used_as": "main figure; converted at 1.40"
    }
  ],
  "method": "One or two sentences: which sources set the typical figure, what you adjusted and why.",
  "caveats": "Anything a reader should know (e.g. prices jump over New Year; resort area prices are higher)."
}
```

Rules for the answer:
- Every number in `nightly_cad` must follow from the sources and the adjustments in `method`. If nothing usable was found, set `"no_data": true`, leave `nightly_cad` as `null` and explain in `method`.
- `confidence`: **high** = 3+ recent sources agree within about 20%; **medium** = 2 sources, or older ones; **low** = one source or heavy adjustment.
- Quotes are copied, not paraphrased. Keep each under 30 words.
- Never add sources you did not open.
